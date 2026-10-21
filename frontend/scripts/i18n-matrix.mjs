#!/usr/bin/env node
/**
 * The i18n matrix: for each route, how many strings go through `t()`, how many
 * visible strings are declared as English with `lang="en"`, and how many are
 * left unmarked.
 *
 * It uses **the same scanner** as the gate (`i18n-scan.mjs`), because two
 * copies of a rule is two chances to be wrong: they disagreed once, and the
 * gate said "every string is accounted for" while the matrix said forty-four
 * were not.
 *
 * The `t()` count is read from the source with the same expression the gate
 * uses to look for a missing key, so the number here and the number the gate
 * checks are the same number.
 *
 * Run: node scripts/i18n-matrix.mjs
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

import { blankComments, scanFile } from "./i18n-scan.mjs";

const FRONTEND = fileURLToPath(new URL("..", import.meta.url));

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else if (name.endsWith(".tsx")) out.push(p);
  }
  return out;
}

const files = walk(join(FRONTEND, "app"));
const perRoute = new Map();
for (const file of files) {
  const rel = relative(FRONTEND, file).replace(/\\/g, "/");
  const route = rel.replace(/^app\//, "").replace(/\/page\.tsx$/, "") || "home";
  const { counts } = scanFile(readFileSync(file, "utf8"));
  const source = blankComments(readFileSync(file, "utf8"));
  const translated = [...source.matchAll(/\bt\(\s*"([A-Za-z][A-Za-z0-9_.]*)"/g)].length;
  const at = perRoute.get(route) || { translated: 0, markedEnglish: 0, unmarked: 0 };
  at.translated += translated;
  at.markedEnglish += counts.markedEnglish;
  at.unmarked += counts.unmarked;
  perRoute.set(route, at);
}

console.log("| route | strings through `t()` | declared `lang=\"en\"` | unmarked |");
console.log("|---|---|---|---|");
let unmarked = 0;
let translated = 0;
for (const [route, c] of [...perRoute.entries()].sort()) {
  unmarked += c.unmarked;
  translated += c.translated;
  const shown = route === "home" ? "/" : `/${route}`;
  console.log(`| ${shown} | ${c.translated} | ${c.markedEnglish} | ${c.unmarked} |`);
}
console.log(`\ntotal through t(): ${translated}`);
console.log(`total untranslated: ${unmarked}`);
