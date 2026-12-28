# Orbverse fixes

Our own fast lane for scriptlets and redirect resources (docs/ADBLOCK-PLAN.md
3.5 and 3.6 in the browser repo). Licensed MPL-2.0.

Add a file to `resources/` and an entry to `metadata.json` (same format as
Brave's adblock-resources):

```json
{
  "name": "orbverse-example-fix.js",
  "aliases": [],
  "kind": {"mime": "application/javascript"},
  "resourcePath": "orbverse-example-fix.js"
}
```

* `kind` is `{"mime": "application/javascript"}` for a script used as
  `##+js(orbverse-example-fix.js)`, `{"mime": "fn/javascript"}` for a helper
  function other scriptlets list in `dependencies`, a MIME type such as
  `image/gif` for a `$redirect` resource, or `"template"` for an old-style
  `{{1}}` template.
* Optional: `"dependencies": ["safe-self.fn"]` (uBO helpers are available) and
  `"permission": 1` to make the resource usable only from trusted lists
  (uBO's own lists, the user's own rules).
* An entry with the same name as a uBO or Brave resource replaces it. The
  build prints every override.

Push to `main`: the workflow builds, validates, signs and publishes within
minutes.
