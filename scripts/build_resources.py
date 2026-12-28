#!/usr/bin/env python3
"""Assembles the Orbverse ad blocker's scriptlet and redirect resources.

Output (in --out):
  resources.json  the payload: a JSON array in adblock-rust's `Resource`
                  format (name, aliases, kind, content (base64),
                  dependencies, permission). The browser loads it with
                  `serde_json::from_str::<Vec<Resource>>`.
  manifest.json   what went in: upstream repos, tags, commits, licences,
                  resource counts, sha256 of resources.json.

Signing is a separate step (sign_bundle.py) so this script never sees a key.

Sources, in order of precedence (a later source never replaces an earlier
name unless it is the Orbverse fixes slot, which wins over everything):
  1. uBlock Origin (GPLv3): scriptlets from src/js/resources/*.js and
     redirect resources from src/js/redirect-resources.js +
     src/web_accessible_resources/, at the tag and commit pinned in
     upstreams.json.
  2. Brave adblock-resources (MPL-2.0): resources/ + metadata.json at the
     pinned commit, minus names starting with an excluded prefix
     (Brave-browser-specific helpers) and minus names uBO already has.
  3. Orbverse fixes (orbverse/metadata.json + orbverse/resources/): our own
     fast lane. Same metadata format as Brave's. Overrides by name.

Standard library only. Needs `git` and `node` (>= 18) on PATH.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DUMP_SCRIPT = REPO_ROOT / "scripts" / "dump_ubo_resources.mjs"

# The browser refuses downloads above this size (kMaxListBytes in
# components/orbverse_adblock/core/list_checks.h); keep headroom for the
# signature header.
MAX_PAYLOAD_BYTES = 10 * 1024 * 1024 - 4096

# Permission bit for uBO's `requiresTrust` scriptlets (`trusted-*`). The
# browser gives trusted lists the mask 0xff and every other list 0, so any
# non-zero bit works; 1 matches what Brave uses for the same scriptlets.
TRUSTED_PERMISSION = 1

FN_MIME = "fn/javascript"
JS_MIME = "application/javascript"

# MimeType::from_extension in adblock-rust (src/resources/mod.rs).
EXTENSION_MIME = {
    "css": "text/css",
    "gif": "image/gif",
    "html": "text/html",
    "js": JS_MIME,
    "json": "application/json",
    "mp3": "audio/mp3",
    "mp4": "video/mp4",
    "png": "image/png",
    "txt": "text/plain",
    "xml": "text/xml",
}
UNKNOWN_MIME = "application/octet-stream"
TEXT_MIMES = {JS_MIME, "text/html", "text/plain"}
VALID_MIMES = set(EXTENSION_MIME.values()) | {FN_MIME, UNKNOWN_MIME}

FUNCTION_NAME_RE = re.compile(r"^function\s+([^\(\)\{\}\s]+)\s*\(")


class BuildError(Exception):
    pass


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def mime_from_name(name: str) -> str:
    _, dot, ext = name.rpartition(".")
    return EXTENSION_MIME.get(ext, UNKNOWN_MIME) if dot else UNKNOWN_MIME


def run(cmd: list[str], cwd: Path | None = None) -> str:
    result = subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout


# --- fetching -----------------------------------------------------------------


def fetch_pinned(repo: str, ref: str, commit: str, dest: Path) -> Path:
    """Shallow-fetches `commit` of `repo` into dest and checks it is `ref`."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    run(["git", "init", "-q"], cwd=dest)
    run(["git", "remote", "add", "origin", repo], cwd=dest)
    run(["git", "fetch", "-q", "--depth", "1", "origin", commit], cwd=dest)
    run(["git", "-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD"], cwd=dest)
    head = run(["git", "rev-parse", "HEAD"], cwd=dest).strip()
    if head != commit:
        raise BuildError(f"{repo}: fetched {head}, expected {commit}")
    if ref:
        lines = run(["git", "ls-remote", "origin", ref, ref + "^{}"], cwd=dest).split("\n")
        remote = {line.split("\t")[1]: line.split("\t")[0] for line in lines if "\t" in line}
        peeled = remote.get(ref + "^{}") or next(iter(remote.values()), None)
        if peeled is None:
            raise BuildError(f"{repo}: ref {ref} not found")
        if peeled != commit and not ref.startswith("refs/heads/"):
            # Tags must not move. Branch pins only record where we started.
            raise BuildError(f"{repo}: {ref} is {peeled}, pinned commit is {commit}")
    return dest


# --- uBlock Origin ----------------------------------------------------------


def dump_ubo(ubo_dir: Path, node: str) -> dict:
    """Runs the Node helper over a copy of uBO's src/js (ES modules)."""
    with tempfile.TemporaryDirectory(prefix="ubo-stage-") as tmp:
        stage = Path(tmp)
        shutil.copytree(ubo_dir / "src" / "js", stage / "js")
        (stage / "package.json").write_text('{"type": "module"}\n')
        out = run(
            [
                node,
                str(DUMP_SCRIPT),
                str(stage / "js" / "resources"),
                str(stage / "js" / "redirect-resources.js"),
            ]
        )
    return json.loads(out)


def ubo_resources(ubo_dir: Path, node: str) -> list[dict]:
    dump = dump_ubo(ubo_dir, node)
    resources: list[dict] = []
    for s in dump["scriptlets"]:
        name = s["name"]
        fn = s["fn"]
        if name.endswith(".fn"):
            kind = {"mime": FN_MIME}
        else:
            # Function-style scriptlet: adblock-rust calls it by name with the
            # filter's arguments, so it must start with `function <name>(`.
            if not FUNCTION_NAME_RE.match(fn):
                raise BuildError(f"uBO scriptlet {name} is not a named function")
            kind = {"mime": JS_MIME}
        res = {
            "name": name,
            "aliases": list(s["aliases"]),
            "kind": kind,
            "content": b64(fn.encode("utf-8")),
        }
        if s["dependencies"]:
            res["dependencies"] = list(s["dependencies"])
        if s["requiresTrust"]:
            res["permission"] = TRUSTED_PERMISSION
        resources.append(res)

    war = ubo_dir / "src" / "web_accessible_resources"
    for r in dump["redirects"]:
        if r["params"]:
            # Same rule as adblock-rust's resource assembler: entries with
            # params (click2load.html) need uBO's extension pages.
            continue
        name = r["name"]
        path = war / name
        if not path.is_file():
            raise BuildError(f"uBO redirect resource missing: {path}")
        data = path.read_bytes()
        mime = mime_from_name(name)
        if mime in TEXT_MIMES:
            data = data.decode("utf-8").replace("\r", "").encode("utf-8")
        resources.append(
            {
                "name": name,
                "aliases": list(r["alias"]),
                "kind": {"mime": mime},
                "content": b64(data),
            }
        )
    return resources


# --- Brave / Orbverse (same metadata format) -----------------------------------


def metadata_resources(base: Path, metadata_file: Path, source: str) -> list[dict]:
    entries = json.loads(metadata_file.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise BuildError(f"{metadata_file}: expected a JSON list")
    out = []
    for e in entries:
        path = (base / e["resourcePath"]).resolve()
        if base.resolve() not in path.parents:
            raise BuildError(f"{source}: {e['resourcePath']} escapes {base}")
        if not path.is_file():
            raise BuildError(f"{source}: {e['resourcePath']} does not exist")
        kind = e["kind"]
        if kind != "template" and (not isinstance(kind, dict) or kind.get("mime") not in VALID_MIMES):
            raise BuildError(f"{source}: {e['name']} has invalid kind {kind!r}")
        res = {
            "name": e["name"],
            "aliases": list(e.get("aliases", [])),
            "kind": kind,
            "content": b64(path.read_bytes()),
        }
        if e.get("dependencies"):
            res["dependencies"] = list(e["dependencies"])
        if e.get("permission"):
            res["permission"] = int(e["permission"])
        out.append(res)
    return out


# --- merging and checks ------------------------------------------------------


def merge(ubo: list[dict], brave: list[dict], orbverse: list[dict],
          brave_exclude_prefixes: list[str]) -> tuple[list[dict], dict]:
    """Merges the three sources. Returns (resources, report)."""
    report = {"brave_skipped_excluded": [], "brave_skipped_duplicate": [],
              "orbverse_overrides": [], "aliases_dropped": []}
    by_name: dict[str, dict] = {}
    order: list[str] = []

    def add(res: dict, source: str) -> None:
        if res["name"] not in by_name:
            order.append(res["name"])
        by_name[res["name"]] = dict(res, _source=source)

    for r in ubo:
        if r["name"] in by_name:
            raise BuildError(f"uBO defines {r['name']} twice")
        add(r, "ubo")
    for r in brave:
        if any(r["name"].startswith(p) for p in brave_exclude_prefixes):
            report["brave_skipped_excluded"].append(r["name"])
            continue
        if r["name"] in by_name:
            report["brave_skipped_duplicate"].append(r["name"])
            continue
        add(r, "brave")
    for r in orbverse:
        if r["name"] in by_name:
            report["orbverse_overrides"].append(r["name"])
        add(r, "orbverse")

    # Names and aliases share one namespace in adblock-rust. Drop aliases that
    # shadow another resource (earlier source wins).
    taken = set(by_name)
    resources = []
    for name in order:
        res = by_name[name]
        kept = []
        for alias in res["aliases"]:
            if alias in taken:
                report["aliases_dropped"].append(f"{name}: {alias}")
                continue
            taken.add(alias)
            kept.append(alias)
        res["aliases"] = kept
        resources.append(res)

    counts: dict[str, int] = {}
    for r in resources:
        counts[r["_source"]] = counts.get(r["_source"], 0) + 1
    report["counts"] = counts
    for r in resources:
        del r["_source"]
    return resources, report


def check_resources(resources: list[dict]) -> None:
    """Structural checks that mirror what adblock-rust accepts."""
    names: set[str] = set()
    for r in resources:
        names.add(r["name"])
        names.update(r["aliases"])
    for r in resources:
        name = r["name"]
        if not name or any(c.isspace() for c in name):
            raise BuildError(f"bad resource name {name!r}")
        content = base64.b64decode(r["content"], validate=True)
        kind = r["kind"]
        is_text = kind == "template" or kind.get("mime") in TEXT_MIMES | {FN_MIME, "text/css",
                                                                          "application/json",
                                                                          "text/xml"}
        if is_text:
            content.decode("utf-8")  # adblock-rust needs UTF-8 for these
        for dep in r.get("dependencies", []):
            if dep not in names:
                raise BuildError(f"{name} depends on unknown resource {dep}")
        if not 0 <= r.get("permission", 0) <= 255:
            raise BuildError(f"{name}: permission out of range")


def serialize(resources: list[dict]) -> bytes:
    return json.dumps(resources, ensure_ascii=True, separators=(",", ":")).encode("ascii")


# --- main --------------------------------------------------------------------


def build(upstreams: dict, ubo_dir: Path, brave_dir: Path, orbverse_dir: Path,
          out_dir: Path, node: str) -> dict:
    ubo = ubo_resources(ubo_dir, node)
    brave = metadata_resources(brave_dir / "resources", brave_dir / "metadata.json", "brave")
    orb_meta = orbverse_dir / "metadata.json"
    orbverse = (metadata_resources(orbverse_dir / "resources", orb_meta, "orbverse")
                if orb_meta.exists() else [])
    resources, report = merge(ubo, brave, orbverse,
                              upstreams["brave"].get("exclude_prefixes", []))
    check_resources(resources)
    payload = serialize(resources)
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise BuildError(f"payload is {len(payload)} bytes, limit {MAX_PAYLOAD_BYTES}")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "resources.json").write_bytes(payload)
    manifest = {
        "format": "orbverse-signed-v1",
        "payload": "resources.json",
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "payload_bytes": len(payload),
        "resource_count": len(resources),
        "sources": {
            "ubo": {k: upstreams["ubo"][k] for k in ("repo", "tag", "commit", "license")},
            "brave": {k: upstreams["brave"][k] for k in ("repo", "ref", "commit", "license")},
            "orbverse": {"path": "orbverse/", "license": "MPL-2.0"},
        },
        "report": report,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--upstreams", type=Path, default=REPO_ROOT / "upstreams.json")
    p.add_argument("--work", type=Path, default=REPO_ROOT / "work",
                   help="where upstream sources are fetched (default: work/)")
    p.add_argument("--out", type=Path, default=REPO_ROOT / "build")
    p.add_argument("--ubo-dir", type=Path, help="use this uBO checkout instead of fetching")
    p.add_argument("--brave-dir", type=Path, help="use this Brave checkout instead of fetching")
    p.add_argument("--orbverse-dir", type=Path, default=REPO_ROOT / "orbverse")
    p.add_argument("--node", default=os.environ.get("NODE", "node"))
    args = p.parse_args(argv)

    upstreams = json.loads(args.upstreams.read_text())
    try:
        ubo_dir = args.ubo_dir or fetch_pinned(
            upstreams["ubo"]["repo"], "refs/tags/" + upstreams["ubo"]["tag"],
            upstreams["ubo"]["commit"], args.work / "ubo")
        brave_dir = args.brave_dir or fetch_pinned(
            upstreams["brave"]["repo"], "refs/heads/" + upstreams["brave"]["ref"],
            upstreams["brave"]["commit"], args.work / "brave")
        manifest = build(upstreams, ubo_dir, brave_dir, args.orbverse_dir, args.out, args.node)
    except (BuildError, subprocess.CalledProcessError) as e:
        detail = getattr(e, "stderr", "") or ""
        print(f"error: {e}\n{detail}", file=sys.stderr)
        return 1
    r = manifest["report"]
    print(f"resources.json: {manifest['resource_count']} resources, "
          f"{manifest['payload_bytes']} bytes, sha256 {manifest['payload_sha256']}")
    print(f"  per source: {r['counts']}")
    print(f"  Brave skipped (excluded prefix): {len(r['brave_skipped_excluded'])}, "
          f"(uBO has it): {r['brave_skipped_duplicate']}")
    if r["orbverse_overrides"]:
        print(f"  Orbverse overrides: {r['orbverse_overrides']}")
    if r["aliases_dropped"]:
        print(f"  aliases dropped: {r['aliases_dropped']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
