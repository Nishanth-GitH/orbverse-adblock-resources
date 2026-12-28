// Dumps uBlock Origin's scriptlets and redirect-resource table as JSON.
//
// Usage: node dump_ubo_resources.mjs <dir-with-scriptlets.js> <redirect-resources.js>
//
// Both paths point into a copy of uBO's source tree prepared by
// build_resources.py (a directory whose package.json says "type": "module").
// Importing the modules only runs uBO's registration code (it builds an array
// of function objects); no scriptlet is executed. Output goes to stdout:
//   { "scriptlets": [ {name, aliases, fn, dependencies, requiresTrust, world} ],
//     "redirects":  [ {name, alias, data, params} ] }
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const [scriptletsDir, redirectsFile] = process.argv.slice(2);
if (!scriptletsDir || !redirectsFile) {
  console.error('usage: dump_ubo_resources.mjs <resources-dir> <redirect-resources.js>');
  process.exit(2);
}

const { builtinScriptlets } = await import(
  pathToFileURL(path.join(scriptletsDir, 'scriptlets.js')).href);
const redirects = (await import(pathToFileURL(redirectsFile).href)).default;

const nameOf = (dep) => {
  if (typeof dep === 'string') return dep;
  if (typeof dep === 'function') {
    if (dep.details && dep.details.name) return dep.details.name;
    const owner = builtinScriptlets.find((s) => s.fn === dep);
    if (owner) return owner.name;
  }
  throw new Error(`unresolvable dependency: ${String(dep).slice(0, 80)}`);
};

const asList = (v) => (v === undefined ? [] : Array.isArray(v) ? v : [v]);

const scriptlets = builtinScriptlets.map((s) => {
  if (typeof s.fn !== 'function') {
    throw new Error(`scriptlet ${s.name} has no function`);
  }
  return {
    name: s.name,
    aliases: asList(s.aliases),
    fn: s.fn.toString(),
    dependencies: asList(s.dependencies).map(nameOf),
    requiresTrust: s.requiresTrust === true,
    world: s.world || 'MAIN',
  };
});

const redirectList = [];
for (const [name, details] of redirects) {
  redirectList.push({
    name,
    alias: asList(details.alias),
    data: details.data || null,
    params: asList(details.params),
  });
}

process.stdout.write(JSON.stringify({ scriptlets, redirects: redirectList }));
