# orbverse-adblock-resources

Signed scriptlet and redirect resources for the Orbverse browser's ad blocker
(docs/ADBLOCK-PLAN.md §3.4 in the browser repo).

Filter rules such as `example.com##+js(set-constant, adsBlocked, false)` or
`||ads.example^$redirect=noop.js` need the code they name. adblock-rust gets
that code as one `resources.json` file. This repo builds that file from
public upstream sources, checks it, signs it with Ed25519 and publishes it.
The browser downloads it, checks the signature against a public key compiled
into the binary, and loads it only if the signature is valid. Static files
only: there is no Orbverse server.

## Download location

```
https://raw.githubusercontent.com/Nishanth-GitH/orbverse-adblock-resources/dist/resources.signed
```

* Branch `dist` is written only by the workflow (one commit per changed
  bundle, so old bundles stay in history).
* The browser cannot authenticate, so **the repository must stay public**.
  While it is private, raw.githubusercontent.com answers 404 to anonymous
  requests and browsers get nothing (they keep their last good copy).
* Fallback mirror (not used by the browser yet):
  `https://cdn.jsdelivr.net/gh/Nishanth-GitH/orbverse-adblock-resources@dist/resources.signed`
  (jsDelivr caches branches for up to 12 hours).

## What goes into the bundle

| Source | What | Licence | Precedence |
|---|---|---|---|
| [uBlock Origin](https://github.com/gorhill/uBlock) at the tag + commit in `upstreams.json` | All scriptlets (`src/js/resources/*.js`) and redirect resources (`src/js/redirect-resources.js` + `src/web_accessible_resources/`) | GPL-3.0-or-later | 1 |
| [Brave adblock-resources](https://github.com/brave/adblock-resources) at the commit in `upstreams.json` | Cookie-notice rejectors, Twitch helpers and others, minus `brave-*` (Brave-browser-specific) and minus names uBO already has | MPL-2.0 | 2 |
| `orbverse/` (this repo) | Orbverse fixes: our own fast lane, see `orbverse/README.md` | MPL-2.0 | overrides both |

Format details:

* uBO scriptlets become function-style resources: `kind` `application/javascript`,
  `content` = base64 of the function source; adblock-rust calls the function
  with the filter's arguments. uBO helpers (`*.fn`) become `fn/javascript`
  dependencies.
* uBO's `requiresTrust` scriptlets (`trusted-*`) get `permission: 1`. The
  browser gives that bit only to trusted lists (uBO's own lists and the user's
  own rules, mask 0xff); other lists get 0 and cannot use them.
* uBO runs some scriptlets in an isolated world (cookies, storage, set-attr,
  click-element, …). adblock-rust has no isolated world, so they run in the
  page's main world, as in Brave.
* Redirect resources follow adblock-rust's own resource assembler: MIME type
  from the file extension, `\r` removed from text files, entries with `params`
  (click2load.html) left out.

## Signed file format

```
orbverse-signed-v1\n
<standard base64, padded, of the 64-byte Ed25519 signature>\n
<resources.json bytes>
```

The signature covers the bytes after the second newline, exactly as served
(RFC 8032 Ed25519, no pre-hashing). The browser
(`chrome/browser/orbverse/adblock/adblock_list_updater.cc`) splits at the
first two newlines, base64-decodes the signature, and calls BoringSSL
`ED25519_verify(payload, signature, kResourcesPublicKey)`.

## How the build works

```
python3 scripts/build_resources.py --out build     # fetch pinned upstreams, assemble
cargo build --release --locked --manifest-path validate/Cargo.toml
validate/target/release/orbverse-resources-validate build/resources.json
ORBVERSE_RESOURCES_SIGNING_KEY=... python3 scripts/sign_bundle.py sign --payload build/resources.json --out-dir build
python3 scripts/sign_bundle.py verify --signed build/resources.signed
```

Needs Python 3.10+, `git`, Node 18+ (to read uBO's ES modules; importing them
only registers functions, nothing runs), Rust (validator) and
`pip install -r requirements.txt` (`cryptography`, for signing only).

The validator uses adblock-rust **0.14.0**, the version compiled into the
browser. It loads the bundle the same way the browser does, resolves every
scriptlet with its dependencies, checks that `trusted-*` scriptlets are refused
for untrusted lists, and checks a few redirects. Keep its version in step with
the browser.

Tests: `python3 -m unittest discover -s tests -v`.

## Workflow (`.github/workflows/build.yml`)

* **Every 6 hours** (`17 */6 * * *`) and on manual dispatch: move the pins in
  `upstreams.json` to the newest stable uBO tag and Brave's head, commit that
  to `main`, then build, validate, sign, verify and publish.
* **On push to main**: build, validate, sign, verify and publish with the
  committed pins.
* **Quick fix** (YouTube and similar): Actions → "Build, sign and publish
  resources" → Run workflow. Optionally enter a uBO tag (for example a beta
  that carries an urgent scriptlet fix). Or add a resource under `orbverse/`
  and push. Browsers fetch resources every 6 hours, or at once with
  "Update now".
* The run summary lists added, removed and changed resources, so every change
  of code that runs in web pages can be reviewed.
* Publishing happens only if the bundle changed.

## Signing key

* Private key: base64 of the 32-byte Ed25519 seed, stored **only** as the
  Actions secret `ORBVERSE_RESOURCES_SIGNING_KEY`. It is never committed and
  never written to disk by the workflow.
* Public key: `keys/resources-ed25519.pub` (base64 of the 32 raw bytes). The
  same 32 bytes are compiled into the browser as `kResourcesPublicKey`.
* Without the secret or the public key file, the workflow builds and validates
  but publishes nothing (it shows a warning).

### Set up or rotate the key

Do this on your own computer, not in CI:

```
pip install -r requirements.txt
python3 scripts/sign_bundle.py keygen --private-out orbverse-resources.key --public-out keys/resources-ed25519.pub
```

1. Store the private key as the secret: GitHub → Settings → Secrets and
   variables → Actions → New repository secret →
   `ORBVERSE_RESOURCES_SIGNING_KEY`, value = the content of
   `orbverse-resources.key`. Or: `gh secret set ORBVERSE_RESOURCES_SIGNING_KEY < orbverse-resources.key`.
2. Delete the local private key (`shred -u orbverse-resources.key`). Keep an
   offline backup only if you want to be able to re-sign without a browser
   release.
3. Print the C++ form of the public key and put it into
   `kResourcesPublicKey` in the browser:
   `python3 scripts/sign_bundle.py cpp-key`
4. Commit `keys/resources-ed25519.pub` to `main`. That push runs the workflow,
   which signs and publishes.

Rotation order matters, because browsers only accept the key they were built
with. Release a browser with the new public key first, wait until most users
have it, then switch the secret and `keys/resources-ed25519.pub`. Between the
switch and a user's update, that user keeps the last bundle signed with the
old key (scriptlets keep working, they just stop updating). If the private key
leaks, switch at once and ship a browser update.

## Licences

See `LICENSE`. In short: our own scripts and the Orbverse fixes are MPL-2.0;
published resources from uBlock Origin are GPL-3.0-or-later (Copyright (C)
Raymond Hill and contributors); published resources from Brave's
adblock-resources are MPL-2.0 (Brave Software and contributors). Licence
texts are in `LICENSES/` and are published next to the bundle on `dist`. The
bundle contains the JavaScript source itself, and `upstreams.json` /
`manifest.json` name the exact upstream commits, so the corresponding source
of everything published is available. "uBlock Origin" and "Brave" are named
only to give credit; this project is not endorsed by either.
