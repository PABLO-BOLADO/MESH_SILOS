#!/usr/bin/env node
/**
 * The i18n gate: every visible string in the interface is either translated
 * through the catalogue or declared as English.
 *
 * WHY THIS EXISTS
 * ---------------
 * The catalogue covers the map, the rail and the chrome. The rest of the
 * interface is English prose inside a screen that claims to be in Spanish, and
 * nothing warns the reader. That is a **WCAG 3.1.2 (Language of Parts)**
 * failure, not a cosmetic one: a screen reader in Spanish pronounces English
 * with Spanish phonetics.
 *
 * So the rule is not "everything must be translated". The rule is:
 *
 *   - a string the reader needs to **operate** the screen — a heading, a
 *     button, a table header, a field label, an empty state, an error — is
 *     translated through `t()`;
 *   - a **longer block of prose** that is not translated carries `lang="en"`,
 *     which is the correct HTML and which makes the screen reader change
 *     voice in the right place;
 *   - a short string that is a **value** (a code, a unit, a product name) is
 *     exempt, and the exemptions are listed explicitly, because a silent
 *     exemption list is a list nobody can review.
 *
 * The gate fails when a string is none of those three.
 *
 * It also checks that the two catalogues declare **exactly** the same keys and
 * the same `{placeholders}`, so a half-translated catalogue cannot ship.
 *
 * The scanner lives in `i18n-scan.mjs`, shared with `i18n-matrix.mjs`: two
 * copies of a rule is two chances to be wrong.
 *
 * Run: npm run i18n:check
 */

import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { scanFile, blankComments } from "./i18n-scan.mjs";

const FRONTEND = fileURLToPath(new URL("..", import.meta.url));

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    const s = statSync(p);
    if (s.isDirectory()) {
      if (name === "node_modules" || name === "out" || name === ".next") continue;
      walk(p, out);
    } else if (name.endsWith(".tsx")) {
      out.push(p);
    }
  }
  return out;
}

/** The same walk, but for the modules that hold keys rather than JSX. */
function walkModules(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    const s = statSync(p);
    if (s.isDirectory()) {
      if (name === "node_modules" || name === "out" || name === ".next") continue;
      walkModules(p, out);
    } else if (name.endsWith(".ts") && !name.endsWith(".d.ts")) {
      out.push(p);
    }
  }
  return out;
}

/** The routes that own a catalogue of their own. */
const ROUTES = [
  "artifacts",
  "audit",
  "compliance",
  "intake",
  "login",
  "map",
  "model",
  "observability",
  "results",
  "review",
  "silos",
];

/**
 * The catalogue a file's keys have to live in.
 *
 * A **route's** page may use the shared catalogue, the chrome's catalogue and
 * its own. A **component** may use any of them: a component that only one
 * route renders may legitimately keep its strings in that route's catalogue,
 * and a rule that forbade it would be a false positive.
 */
function allowedCataloguesFor(file) {
  const rel = file.slice(FRONTEND.length).replace(/\\/g, "/");
  const shared = ["lib/i18n/catalogue"];
  const chrome = ["lib/i18n/routes/components"];
  const routeMatch = rel.match(/^app\/([^/]+)\//);
  if (routeMatch && ROUTES.includes(routeMatch[1])) {
    return [...shared, ...chrome, `lib/i18n/routes/${routeMatch[1]}`];
  }
  if (rel === "app/page.tsx") {
    // The home page has a catalogue of its own.
    return [...shared, ...chrome, "lib/i18n/routes/home"];
  }
  if (rel.startsWith("app/")) {
    // The layout and the not-found page: the shared catalogue and the chrome's.
    return [...shared, ...chrome];
  }
  // A component or a module: anywhere the catalogues reach.
  return null; // null means "the union of every catalogue"
}

/**
 * Every key the code asks for must exist.
 *
 * The check above asks whether visible strings go through `t()`. It did not
 * ask whether the key `t()` is given **exists** — and a key that does not
 * exist renders as `⚠ key`, on screen, in the reader's face. Three of them
 * did exactly that, on two routes, and the gate said PASS.
 *
 * The key is read from the source, not from the DOM: a missing key only shows
 * up on the route that happens to render it, and the gate has to hold for the
 * route nobody opened.
 */
function checkUsedKeys() {
  const catalogues = new Map();
  const load = (base) => {
    if (catalogues.has(base)) return catalogues.get(base);
    const catalogue = JSON.parse(readFileSync(join(FRONTEND, `${base}.en.json`), "utf8"));
    catalogues.set(base, catalogue);
    return catalogue;
  };
  load("lib/i18n/catalogue");
  const routesDir = join(FRONTEND, "lib/i18n/routes");
  for (const name of readdirSync(routesDir)) {
    if (name.endsWith(".en.json")) {
      load(`lib/i18n/routes/${name.slice(0, -".en.json".length)}`);
    }
  }
  const union = new Set();
  for (const catalogue of catalogues.values()) {
    for (const key of Object.keys(catalogue)) union.add(key);
  }

  const files = [
    ...walk(join(FRONTEND, "app")),
    ...walk(join(FRONTEND, "components")),
    ...walkModules(join(FRONTEND, "components")),
    ...walkModules(join(FRONTEND, "lib")),
  ];

  const problems = [];
  for (const file of files) {
    const source = blankComments(readFileSync(file, "utf8"));
    const allowed = allowedCataloguesFor(file);
    const where = file.slice(FRONTEND.length).replace(/\\/g, "/");
    for (const hit of source.matchAll(/\bt\(\s*"([A-Za-z][A-Za-z0-9_.]*)"/g)) {
      const key = hit[1];
      if (allowed === null) {
        if (!union.has(key)) {
          problems.push(`missing from every catalogue: ${key} (used in ${where})`);
        }
        continue;
      }
      const found = allowed.some((base) => key in catalogues.get(base));
      if (!found) {
        problems.push(`missing from the catalogue this file can use: ${key} (used in ${where})`);
      }
    }
  }
  return problems;
}

/**
 * The catalogue parity check: the same keys, the same placeholders.
 *
 * It checks the main catalogue and every per-route pair, because the route
 * catalogues are merged into the main one and a mismatch would be a missing
 * translation in the shipped bundle.
 */
function checkCatalogues() {
  const problems = [];
  const pairs = [["lib/i18n/catalogue", "lib/i18n/catalogue"]];
  const routesDir = join(FRONTEND, "lib/i18n/routes");
  if (existsSync(routesDir)) {
    for (const name of readdirSync(routesDir)) {
      if (!name.endsWith(".en.json")) continue;
      const base = name.slice(0, -".en.json".length);
      pairs.push([`lib/i18n/routes/${base}`, `lib/i18n/routes/${base}`]);
    }
  }
  for (const [enPath, esPath] of pairs) {
    const en = JSON.parse(readFileSync(join(FRONTEND, `${enPath}.en.json`), "utf8"));
    const es = JSON.parse(readFileSync(join(FRONTEND, `${esPath}.es.json`), "utf8"));
    const enKeys = Object.keys(en).sort();
    const esKeys = Object.keys(es).sort();
    for (const k of enKeys) {
      if (!(k in es)) problems.push(`${enPath}: missing in es: ${k}`);
    }
    for (const k of esKeys) {
      if (!(k in en)) problems.push(`${esPath}: missing in en: ${k}`);
    }
    for (const k of enKeys) {
      if (!(k in es)) continue;
      const ph = (s) => (String(s).match(/\{(\w+)\}/g) || []).sort().join(",");
      if (ph(en[k]) !== ph(es[k])) {
        problems.push(
          `${enPath}: placeholders differ: ${k} (en ${ph(en[k]) || "-"} / es ${ph(es[k]) || "-"})`,
        );
      }
    }
  }
  return problems;
}

const files = [
  ...walk(join(FRONTEND, "app")),
  ...walk(join(FRONTEND, "components")),
];

let total = 0;
const report = [];
for (const file of files) {
  const { violations } = scanFile(readFileSync(file, "utf8"));
  if (violations.length === 0) continue;
  total += violations.length;
  report.push({ file: file.slice(FRONTEND.length), violations });
}

const problems = checkCatalogues();
const keyProblems = checkUsedKeys();
const main = JSON.parse(
  readFileSync(join(FRONTEND, "lib/i18n/catalogue.en.json"), "utf8"),
);

console.log(`[i18n] scanned ${files.length} tsx file(s)`);
console.log(`[i18n] shared catalogue keys: ${Object.keys(main).length}`);

if (problems.length) {
  console.log("");
  console.log("  catalogue parity:");
  for (const p of problems) console.log(`    FAIL ${p}`);
}

if (keyProblems.length) {
  console.log("");
  console.log("  keys the code asks for and the catalogue does not have:");
  for (const p of keyProblems) console.log(`    FAIL ${p}`);
}

if (total) {
  console.log("");
  console.log(`  ${total} visible string(s) that are neither translated nor declared as English:`);
  for (const r of report) {
    console.log(`  ${r.file}`);
    for (const v of r.violations) {
      const where = v.attr ? `${v.attr}=` : v.kind === "template" ? "template" : "text";
      console.log(`    line ${v.line}: ${where} "${v.value}"`);
    }
  }
}

const failures = total + problems.length + keyProblems.length;
if (failures) {
  console.log("");
  console.log(
    `[i18n] FAIL: ${total} untranslated string(s), ${problems.length} catalogue problem(s), ${keyProblems.length} missing key(s).`,
  );
  console.log('Translate it with t(), or declare the block as English with lang="en".');
  process.exit(1);
}
console.log(
  "[i18n] PASS: every visible string is translated or declared as English, and every key the code asks for exists.",
);
