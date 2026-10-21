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

import { scanFile } from "./i18n-scan.mjs";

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
  report.push({ file: file.slice(FRONTEND.length + 1), violations });
}

const problems = checkCatalogues();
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

if (total) {
  console.log("");
  console.log(`  ${total} visible string(s) that are neither translated nor declared as English:`);
  for (const r of report) {
    console.log(`  ${r.file}`);
    for (const v of r.violations) {
      const where = v.attr ? `${v.attr}=` : "text";
      console.log(`    line ${v.line}: ${where} "${v.value}"`);
    }
  }
}

const failures = total + problems.length;
if (failures) {
  console.log("");
  console.log(
    `[i18n] FAIL: ${total} untranslated string(s), ${problems.length} catalogue problem(s).`,
  );
  console.log('Translate it with t(), or declare the block as English with lang="en".');
  process.exit(1);
}
console.log("[i18n] PASS: every visible string is translated or declared as English.");
