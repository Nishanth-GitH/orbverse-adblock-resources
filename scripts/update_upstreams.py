#!/usr/bin/env python3
"""Moves the pins in upstreams.json to the newest upstream versions.

* uBlock Origin: the newest stable release tag (x.y.z, no beta/rc suffix),
  or the tag given with --ubo-tag (quick-fix path: e.g. a beta tag such as
  1.79.1b3 when uBO ships an urgent scriptlet fix before a stable release).
* Brave adblock-resources: the current head of the pinned branch.

The commits are resolved with `git ls-remote` and written next to the
names, so every build is reproducible and every change of upstream code is a
reviewable commit in this repo's history.

Prints "changed" or "unchanged" as the last line. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STABLE_TAG_RE = re.compile(r"^\d+\.\d+\.\d+$")
ANY_TAG_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.\-]*$")


def ls_remote(repo: str, *refs: str) -> dict[str, str]:
    out = subprocess.run(["git", "ls-remote", repo, *refs], check=True,
                         capture_output=True, text=True).stdout
    result = {}
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        result[ref] = sha
    return result


def version_key(tag: str) -> tuple[int, ...]:
    return tuple(int(p) for p in tag.split("."))


def tag_commit(refs: dict[str, str], tag: str) -> str | None:
    """The commit a tag points to (peeled for annotated tags)."""
    return refs.get(f"refs/tags/{tag}^{{}}") or refs.get(f"refs/tags/{tag}")


def newest_stable_tag(refs: dict[str, str]) -> str:
    tags = [r[len("refs/tags/"):] for r in refs
            if r.startswith("refs/tags/") and not r.endswith("^{}")]
    stable = [t for t in tags if STABLE_TAG_RE.match(t)]
    if not stable:
        raise SystemExit("no stable uBO tag found")
    return max(stable, key=version_key)


def update(upstreams: dict, ubo_tag: str | None) -> dict:
    new = json.loads(json.dumps(upstreams))
    ubo = new["ubo"]
    refs = ls_remote(ubo["repo"], "refs/tags/*")
    if ubo_tag:
        if not ANY_TAG_RE.match(ubo_tag):
            raise SystemExit(f"bad tag name {ubo_tag!r}")
        tag = ubo_tag
    else:
        tag = newest_stable_tag(refs)
        # Never move backwards automatically (e.g. after a manual beta pin).
        if STABLE_TAG_RE.match(ubo["tag"]) and version_key(tag) < version_key(ubo["tag"]):
            tag = ubo["tag"]
        elif not STABLE_TAG_RE.match(ubo["tag"]):
            current_base = re.match(r"^(\d+\.\d+\.\d+)", ubo["tag"])
            if current_base and version_key(tag) <= version_key(current_base.group(1)) \
                    and tag != current_base.group(1):
                tag = ubo["tag"]
    commit = tag_commit(refs, tag)
    if not commit:
        raise SystemExit(f"uBO tag {tag} not found")
    ubo["tag"], ubo["commit"] = tag, commit

    brave = new["brave"]
    head = ls_remote(brave["repo"], f"refs/heads/{brave['ref']}").get(f"refs/heads/{brave['ref']}")
    if not head:
        raise SystemExit(f"Brave branch {brave['ref']} not found")
    brave["commit"] = head
    return new


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--upstreams", type=Path, default=REPO_ROOT / "upstreams.json")
    p.add_argument("--ubo-tag", help="pin this uBO tag instead of the newest stable one")
    args = p.parse_args(argv)

    old = json.loads(args.upstreams.read_text())
    new = update(old, args.ubo_tag or None)
    for name in ("ubo", "brave"):
        if old[name] != new[name]:
            ref = new[name].get("tag") or new[name].get("ref")
            print(f"{name}: {old[name]['commit'][:12]} -> {new[name]['commit'][:12]} ({ref})")
    if new == old:
        print("unchanged")
        return 0
    args.upstreams.write_text(json.dumps(new, indent=2, sort_keys=True) + "\n")
    print("changed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
