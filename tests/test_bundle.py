"""Tests for the generator and the signing format.

Run: python3 -m unittest discover -s tests -v
Needs `cryptography` (requirements.txt); the end-to-end build test also
needs `node` and is skipped without it. No network access.
"""

import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import build_resources as br  # noqa: E402
import sign_bundle as sb  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402


def throwaway_key():
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    return key, base64.b64encode(seed).decode()


class SignedFormatTest(unittest.TestCase):
    def setUp(self):
        self.key, self.seed_b64 = throwaway_key()
        self.tmp = Path(tempfile.mkdtemp())
        self.pub = self.tmp / "pub"
        self.pub.write_text(base64.b64encode(sb.raw_public(self.key.public_key())).decode() + "\n")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_layout_matches_browser(self):
        payload = b'[{"name":"x.js","aliases":[],"kind":{"mime":"application/javascript"},"content":""}]'
        signed, sig_b64 = sb.make_signed(payload, self.key)
        first, second, rest = signed.split(b"\n", 2)
        self.assertEqual(first, b"orbverse-signed-v1")
        self.assertEqual(second, sig_b64)
        self.assertEqual(len(base64.b64decode(second, validate=True)), 64)
        self.assertEqual(rest, payload)
        # The signature is over the payload bytes alone.
        self.key.public_key().verify(base64.b64decode(second), payload)
        self.assertEqual(sb.verify_signed(signed, self.key.public_key()), payload)

    def test_payload_with_newlines_is_signed_verbatim(self):
        payload = b'[\n  {"a": 1}\n]\n'
        signed, _ = sb.make_signed(payload, self.key)
        self.assertEqual(sb.verify_signed(signed, self.key.public_key()), payload)

    def test_tampering_is_rejected(self):
        signed, _ = sb.make_signed(b"[]", self.key)
        for bad, msg in [
            (signed[:-1] + b"}", "signature does not match"),
            (signed.replace(b"orbverse-signed-v1", b"orbverse-signed-v2"), "bad format"),
            (b"orbverse-signed-v1\n[]", "bad format"),
            (b"orbverse-signed-v1\n%%%\n[]", "bad signature encoding"),
        ]:
            with self.assertRaisesRegex(sb.SignError, msg):
                sb.verify_signed(bad, self.key.public_key())
        other, _ = throwaway_key()
        with self.assertRaisesRegex(sb.SignError, "signature does not match"):
            sb.verify_signed(signed, other.public_key())

    def test_sign_command_reads_key_from_env_only(self):
        payload_file = self.tmp / "resources.json"
        payload_file.write_bytes(b"[]")
        out = self.tmp / "out"
        with mock.patch.dict(os.environ, {sb.KEY_ENV: ""}):
            self.assertEqual(sb.main(["sign", "--payload", str(payload_file), "--out-dir", str(out),
                                      "--public-key", str(self.pub)]), 1)
        with mock.patch.dict(os.environ, {sb.KEY_ENV: self.seed_b64}):
            self.assertEqual(sb.main(["sign", "--payload", str(payload_file), "--out-dir", str(out),
                                      "--public-key", str(self.pub)]), 0)
            self.assertEqual(sb.main(["check-key", "--public-key", str(self.pub)]), 0)
        self.assertEqual(sb.main(["verify", "--signed", str(out / sb.SIGNED_NAME),
                                  "--payload", str(payload_file), "--public-key", str(self.pub)]), 0)
        sig = (out / sb.SIG_NAME).read_bytes().strip()
        self.assertEqual((out / sb.SIGNED_NAME).read_bytes().split(b"\n")[1], sig)

    def test_sign_refuses_key_that_does_not_match_public_key(self):
        payload_file = self.tmp / "resources.json"
        payload_file.write_bytes(b"[]")
        _, other_seed = throwaway_key()
        with mock.patch.dict(os.environ, {sb.KEY_ENV: other_seed}):
            self.assertEqual(sb.main(["sign", "--payload", str(payload_file), "--out-dir",
                                      str(self.tmp / "o"), "--public-key", str(self.pub)]), 1)
        self.assertFalse((self.tmp / "o").exists())

    def test_cpp_array(self):
        text = sb.cpp_array(bytes(range(32)))
        self.assertTrue(text.startswith("{\n    0x00, 0x01"))
        self.assertTrue(text.endswith("0x1e, 0x1f}"))
        self.assertEqual(text.count("0x"), 32)


class MergeTest(unittest.TestCase):
    def res(self, name, aliases=(), deps=()):
        r = {"name": name, "aliases": list(aliases), "kind": {"mime": "application/javascript"},
             "content": base64.b64encode(b"function f(){}").decode()}
        if deps:
            r["dependencies"] = list(deps)
        return r

    def test_precedence_and_aliases(self):
        ubo = [self.res("set-constant.js", ["set.js"]), self.res("safe-self.fn")]
        brave = [self.res("brave-fix.js"), self.res("set-constant.js"), self.res("cookie.js", ["set.js"])]
        orb = [self.res("safe-self.fn")]
        merged, report = br.merge(ubo, brave, orb, ["brave-"])
        names = [r["name"] for r in merged]
        self.assertEqual(names, ["set-constant.js", "safe-self.fn", "cookie.js"])
        self.assertEqual(report["brave_skipped_excluded"], ["brave-fix.js"])
        self.assertEqual(report["brave_skipped_duplicate"], ["set-constant.js"])
        self.assertEqual(report["orbverse_overrides"], ["safe-self.fn"])
        self.assertEqual(merged[2]["aliases"], [])  # set.js belongs to uBO
        self.assertEqual(report["counts"], {"ubo": 1, "orbverse": 1, "brave": 1})
        self.assertNotIn("_source", merged[0])

    def test_unknown_dependency_fails(self):
        with self.assertRaisesRegex(br.BuildError, "unknown resource"):
            br.check_resources([self.res("a.js", deps=["missing.fn"])])

    def test_mime_from_name(self):
        self.assertEqual(br.mime_from_name("noop.js"), "application/javascript")
        self.assertEqual(br.mime_from_name("noop-1s.mp4"), "video/mp4")
        self.assertEqual(br.mime_from_name("empty"), "application/octet-stream")


FAKE_SCRIPTLETS = """
import { registeredScriptlets, registerScriptlet } from './base.js';
function safeSelf() { return {}; }
registerScriptlet(safeSelf, { name: 'safe-self.fn' });
function setConstant(a = '', b = '') { const s = safeSelf(); }
registerScriptlet(setConstant, { name: 'set-constant.js', aliases: ['set.js'],
    dependencies: [safeSelf] });
function trustedThing() {}
registerScriptlet(trustedThing, { name: 'trusted-thing.js', requiresTrust: true,
    world: 'ISOLATED' });
export const builtinScriptlets = registeredScriptlets;
"""
FAKE_BASE = """
export const registeredScriptlets = [];
export const registerScriptlet = (fn, details) => {
    details.fn = fn; fn.details = details;
    if (Array.isArray(details.dependencies)) {
        details.dependencies.forEach((f, i, a) => { if (typeof f === 'function') a[i] = f.details.name; });
    }
    registeredScriptlets.push(details);
};
"""
FAKE_REDIRECTS = """
export default new Map([
    [ '1x1.gif', { alias: '1x1-transparent.gif', data: 'blob' } ],
    [ 'noop.js', { alias: ['noopjs'], data: 'text' } ],
    [ 'click2load.html', { params: [ 'aliasURL', 'url' ] } ],
]);
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class EndToEndTest(unittest.TestCase):
    def test_build_sign_verify(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        ubo = tmp / "ubo"
        (ubo / "src/js/resources").mkdir(parents=True)
        (ubo / "src/js/resources/scriptlets.js").write_text(FAKE_SCRIPTLETS)
        (ubo / "src/js/resources/base.js").write_text(FAKE_BASE)
        (ubo / "src/js/redirect-resources.js").write_text(FAKE_REDIRECTS)
        war = ubo / "src/web_accessible_resources"
        war.mkdir(parents=True)
        (war / "1x1.gif").write_bytes(b"GIF89a\x01\x00")
        (war / "noop.js").write_bytes(b"(function(){})();\r\n")
        brave = tmp / "brave"
        (brave / "resources").mkdir(parents=True)
        (brave / "resources/cookie-reject.js").write_text("(()=>{})();")
        (brave / "metadata.json").write_text(json.dumps([
            {"name": "cookie-reject.js", "aliases": [], "kind": {"mime": "application/javascript"},
             "resourcePath": "cookie-reject.js"}]))
        orb = tmp / "orbverse"
        (orb / "resources").mkdir(parents=True)
        (orb / "metadata.json").write_text("[]")
        upstreams = json.loads((ROOT / "upstreams.json").read_text())

        manifest = br.build(upstreams, ubo, brave, orb, tmp / "out", "node")
        payload = (tmp / "out/resources.json").read_bytes()
        resources = {r["name"]: r for r in json.loads(payload)}
        self.assertEqual(sorted(resources), ["1x1.gif", "cookie-reject.js", "noop.js",
                                             "safe-self.fn", "set-constant.js", "trusted-thing.js"])
        self.assertEqual(resources["safe-self.fn"]["kind"], {"mime": "fn/javascript"})
        self.assertEqual(resources["set-constant.js"]["dependencies"], ["safe-self.fn"])
        self.assertEqual(resources["set-constant.js"]["aliases"], ["set.js"])
        self.assertTrue(base64.b64decode(resources["set-constant.js"]["content"])
                        .startswith(b"function setConstant("))
        self.assertEqual(resources["trusted-thing.js"]["permission"], 1)
        self.assertNotIn("permission", resources["set-constant.js"])
        self.assertEqual(resources["1x1.gif"]["kind"], {"mime": "image/gif"})
        self.assertEqual(base64.b64decode(resources["noop.js"]["content"]), b"(function(){})();\n")
        self.assertEqual(manifest["resource_count"], 6)

        key, seed = throwaway_key()
        signed, _ = sb.make_signed(payload, key)
        self.assertEqual(sb.verify_signed(signed, key.public_key()), payload)


if __name__ == "__main__":
    unittest.main()
