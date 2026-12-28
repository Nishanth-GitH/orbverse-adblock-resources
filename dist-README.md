# orbverse-adblock-resources — published bundle

This branch is written by the workflow in the `main` branch. Do not edit it.

| File | What it is |
|---|---|
| `resources.signed` | What the Orbverse browser downloads: `orbverse-signed-v1\n<base64 Ed25519 signature>\n<resources.json>` |
| `resources.json` | The payload: scriptlets and redirect resources in adblock-rust's `Resource` JSON format |
| `resources.json.sig` | The base64 signature alone (same as line 2 of `resources.signed`) |
| `resources-ed25519.pub` | Base64 of the 32-byte Ed25519 public key |
| `manifest.json` | Upstream repos, tags, commits and licences that went into this build |
| `LICENSES/` | GPL-3.0 (uBlock Origin parts) and MPL-2.0 (Brave and Orbverse parts) |

Stable URL: `https://raw.githubusercontent.com/Nishanth-GitH/orbverse-adblock-resources/dist/resources.signed`

Licences: resources from uBlock Origin (scriptlets and redirect resources,
Copyright (C) Raymond Hill and contributors) are GPL-3.0-or-later; resources
from Brave's adblock-resources are MPL-2.0; Orbverse fixes are MPL-2.0. The
JavaScript in `resources.json` is the source code itself (base64-encoded);
the scripts that assemble it are on the `main` branch, and `manifest.json`
names the exact upstream commits.
