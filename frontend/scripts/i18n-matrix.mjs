#!/usr/bin/env node
/**
 * The i18n matrix: for each route, how many visible strings are declared as
 * English with `lang="en"` and how many are left unmarked.
 *
 * It uses **the same scanner** as the gate (`i18n-scan.mjs`), because two
 * copies of a rule is two chances to be wrong: they disagreed once, and the
 * gate said "every string is accounted for" while the matrix said forty-four
 * were not.
 *
 * Run: node scripts/i18n-matrix.mjs
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

import { scanFile } from "./i18n-scan.mjs";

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
  const at = perRoute.get(route) || { markedEnglish: 0, unmarked: 0 };
  at.markedEnglish += counts.markedEnglish;
  at.unmarked += counts.unmarked;
  perRoute.set(route, at);
}

console.log("| route | marked as English (lang=\"en\") | untranslated |");
console.log("|---|---|---|");
let unmarked = 0;
for (const [route, c] of [...perRoute.entries()].sort()) {
  unmarked += c.unmarked;
  const shown = route === "home" ? "/" : `/${route}`;
  console.log(`| ${shown} | ${c.markedEnglish} | ${c.unmarked} |`);
}
console.log(`\ntotal untranslated: ${unmarked}`);
