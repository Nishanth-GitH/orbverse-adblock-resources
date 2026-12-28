#!/usr/bin/env python3
"""Ed25519 signing and verification for the Orbverse resources bundle.

Signed file format (what the browser downloads, see
chrome/browser/orbverse/adblock/adblock_list_updater.cc in the browser):

    orbverse-signed-v1\\n
    <standard base64 (with padding) of the 64-byte Ed25519 signature>\\n
    <payload: resources.json bytes, exactly as signed>

The signature covers the payload bytes only (everything after the second
newline), verbatim. The browser checks it with BoringSSL ED25519_verify against
a 32-byte public key compiled into the binary.

Keys:
  * private key: standard base64 of the 32-byte Ed25519 seed. Read ONLY from
    the environment variable ORBVERSE_RESOURCES_SIGNING_KEY (in CI: the
    Actions secret of the same name). Never written by `sign`.
  * public key: standard base64 of the 32-byte raw public key, committed as
    keys/resources-ed25519.pub.

Commands:
  sign      --payload build/resources.json --out-dir build
            writes resources.signed and resources.json.sig (base64 signature)
  verify    --signed build/resources.signed [--public-key keys/...pub]
  check-key [--public-key keys/...pub]   secret matches the committed public key
  keygen    --private-out PATH --public-out PATH   (local, for rotation)
  cpp-key   [--public-key keys/...pub]   prints the C++ std::array initialiser

Needs the `cryptography` package (see requirements.txt).
"""

from __future__ import annotations

import argparse
import base64
import binascii
import os
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PUBLIC_KEY = REPO_ROOT / "keys" / "resources-ed25519.pub"
MAGIC = b"orbverse-signed-v1"
KEY_ENV = "ORBVERSE_RESOURCES_SIGNING_KEY"
SIGNED_NAME = "resources.signed"
SIG_NAME = "resources.json.sig"


class SignError(Exception):
    pass


def _b64decode_strict(text: str | bytes, size: int, what: str) -> bytes:
    try:
        raw = base64.b64decode(text.strip(), validate=True)
    except (binascii.Error, ValueError) as e:
        raise SignError(f"{what}: not valid base64") from e
    if len(raw) != size:
        raise SignError(f"{what}: expected {size} bytes, got {len(raw)}")
    return raw


def raw_public(key: Ed25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def private_key_from_env() -> Ed25519PrivateKey:
    value = os.environ.get(KEY_ENV, "")
    if not value.strip():
        raise SignError(f"{KEY_ENV} is not set")
    return Ed25519PrivateKey.from_private_bytes(_b64decode_strict(value, 32, KEY_ENV))


def load_public_key(path: Path) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(
        _b64decode_strict(path.read_text(), 32, str(path)))


def make_signed(payload: bytes, key: Ed25519PrivateKey) -> tuple[bytes, bytes]:
    """Returns (signed file bytes, base64 signature)."""
    sig_b64 = base64.b64encode(key.sign(payload))
    return MAGIC + b"\n" + sig_b64 + b"\n" + payload, sig_b64


def parse_signed(body: bytes) -> tuple[bytes, bytes]:
    """Splits a signed file exactly like StoreSignedResources() in the browser.

    Returns (signature, payload)."""
    first = body.find(b"\n")
    second = body.find(b"\n", first + 1) if first != -1 else -1
    if second == -1 or body[:first] != MAGIC:
        raise SignError("bad format")
    # base::Base64Decode (default policy) accepts only canonical, padded,
    # whitespace-free base64; validate=True is as strict.
    try:
        sig = base64.b64decode(body[first + 1:second], validate=True)
    except (binascii.Error, ValueError) as e:
        raise SignError("bad signature encoding") from e
    return sig, body[second + 1:]


def verify_signed(body: bytes, public_key: Ed25519PublicKey) -> bytes:
    """Verifies a signed file; returns the payload."""
    sig, payload = parse_signed(body)
    if len(sig) != 64:
        raise SignError("signature does not match")
    try:
        public_key.verify(sig, payload)
    except InvalidSignature as e:
        raise SignError("signature does not match") from e
    return payload


def cpp_array(pub: bytes) -> str:
    hexes = [f"0x{b:02x}" for b in pub]
    rows = [", ".join(hexes[i:i + 8]) for i in range(0, 32, 8)]
    return "{\n    " + ",\n    ".join(rows) + "}"


def cmd_sign(args) -> None:
    key = private_key_from_env()
    payload = args.payload.read_bytes()
    signed, sig_b64 = make_signed(payload, key)
    # Self-check against the committed public key before anything is written.
    verify_signed(signed, load_public_key(args.public_key))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / SIGNED_NAME).write_bytes(signed)
    (args.out_dir / SIG_NAME).write_bytes(sig_b64 + b"\n")
    print(f"signed {len(payload)} bytes -> {args.out_dir / SIGNED_NAME}")


def cmd_verify(args) -> None:
    payload = verify_signed(args.signed.read_bytes(), load_public_key(args.public_key))
    if args.payload is not None and args.payload.read_bytes() != payload:
        raise SignError(f"payload in {args.signed} differs from {args.payload}")
    print(f"OK: valid signature over {len(payload)} bytes")


def cmd_check_key(args) -> None:
    if raw_public(private_key_from_env().public_key()) != raw_public(load_public_key(args.public_key)):
        raise SignError(f"{KEY_ENV} does not match {args.public_key}")
    print(f"OK: {KEY_ENV} matches {args.public_key}")


def cmd_keygen(args) -> None:
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    fd = os.open(args.private_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(base64.b64encode(seed) + b"\n")
    args.public_out.write_bytes(base64.b64encode(raw_public(key.public_key())) + b"\n")
    print(f"private key -> {args.private_out} (mode 600; store it as the secret, then delete it)")
    print(f"public key  -> {args.public_out}")


def cmd_cpp_key(args) -> None:
    print(cpp_array(raw_public(load_public_key(args.public_key))))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sign")
    s.add_argument("--payload", type=Path, required=True)
    s.add_argument("--out-dir", type=Path, required=True)
    s.add_argument("--public-key", type=Path, default=DEFAULT_PUBLIC_KEY)
    s.set_defaults(func=cmd_sign)

    v = sub.add_parser("verify")
    v.add_argument("--signed", type=Path, required=True)
    v.add_argument("--payload", type=Path, help="also check the payload equals this file")
    v.add_argument("--public-key", type=Path, default=DEFAULT_PUBLIC_KEY)
    v.set_defaults(func=cmd_verify)

    c = sub.add_parser("check-key")
    c.add_argument("--public-key", type=Path, default=DEFAULT_PUBLIC_KEY)
    c.set_defaults(func=cmd_check_key)

    k = sub.add_parser("keygen")
    k.add_argument("--private-out", type=Path, required=True)
    k.add_argument("--public-out", type=Path, required=True)
    k.set_defaults(func=cmd_keygen)

    x = sub.add_parser("cpp-key")
    x.add_argument("--public-key", type=Path, default=DEFAULT_PUBLIC_KEY)
    x.set_defaults(func=cmd_cpp_key)

    args = p.parse_args(argv)
    try:
        args.func(args)
    except SignError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
