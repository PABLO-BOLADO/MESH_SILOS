/**
 * Verification harness for the timestamp normalisation in `lib/time.ts`.
 *
 * WHY THIS EXISTS: every clock in the interface rendered **21 January 1970**
 * for months. The API sends epoch *seconds* (Python's `time.time()`), and
 * JavaScript's `Date` constructor takes *milliseconds*:
 *
 *     new Date(1792058029.68)  // 1970-01-21T…  not October 2026
 *
 * No type checker can catch this. At every boundary the value is a `number`,
 * both units are legal inputs to `Date`, and the fixture data in
 * `lib/fixtures.ts` used `new Date().toISOString()` so it never reproduced.
 * Only a real backend exposed it, which is why the fix is centralised in one
 * module and why this file asserts the unit decision directly.
 *
 * WHY THIS SHAPE: same reasoning as `verify-auth.mjs` — no DOM, no test runner
 * in this workspace. It transpiles the REAL shipped module with the project's
 * own TypeScript and asserts on what it actually does. `lib/time.ts` has no
 * imports and no browser dependency, so it needs no stubs at all.
 *
 * Run:  node scripts/verify-time.mjs
 */

import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(import.meta.url);
const ts = require("typescript");

function loadTs(file) {
  const js = ts.transpileModule(readFileSync(file, "utf8"), {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2020,
      esModuleInterop: true,
    },
    fileName: file,
  }).outputText;
  const mod = { exports: {} };
  new Function("exports", "require", "module", "__filename", "__dirname", js)(
    mod.exports,
    require,
    mod,
    file,
    dirname(file),
  );
  return mod.exports;
}

const time = loadTs(join(ROOT, "lib", "time.ts"));

// ---------------------------------------------------------------------------
// Assertions.
// ---------------------------------------------------------------------------

let passed = 0;
const failures = [];

function check(label, condition, detail = "") {
  if (condition) {
    passed += 1;
    console.log(`  ok   ${label}`);
  } else {
    failures.push(`${label}${detail ? ` — ${detail}` : ""}`);
    console.log(`  FAIL ${label}${detail ? ` — ${detail}` : ""}`);
  }
}

// The value that produced the historical bug. Hard-coded rather than
// `Date.now()`: a moving expectation cannot demonstrate a fixed one, and this
// is the exact number the API returned while the UI said 1970.
const EPOCH_SECONDS = 1792058029.68;
const EPOCH_MILLIS = Math.round(EPOCH_SECONDS * 1000);
const EXPECTED_YEAR = 2026;

console.log("seconds are seconds");
{
  const d = time.toDate(EPOCH_SECONDS);
  check(
    "an epoch-seconds value resolves to the intended year, not 1970",
    d !== null && d.getFullYear() === EXPECTED_YEAR,
    `got ${d ? d.toISOString() : "null"}`,
  );
  check(
    "and to the same instant as the millisecond form",
    d !== null && d.getTime() === EPOCH_MILLIS,
    `${d ? d.getTime() : "null"} vs ${EPOCH_MILLIS}`,
  );
}

console.log("\nmilliseconds are milliseconds");
{
  const d = time.toDate(EPOCH_MILLIS);
  check(
    "an epoch-milliseconds value is not multiplied a second time",
    d !== null && d.getTime() === EPOCH_MILLIS,
    `got ${d ? d.getTime() : "null"}`,
  );
  check(
    "seconds and milliseconds describe the same instant",
    time.toDate(EPOCH_SECONDS).getTime() === time.toDate(EPOCH_MILLIS).getTime(),
  );
}

console.log("\nthe unit boundary");
{
  // 1e12 ms is the year 33658; 1e12 s is also the year 33658. The two ranges
  // cannot overlap, which is what makes a magnitude test safe.
  const justUnder = 999_999_999_999;
  const atBoundary = 1_000_000_000_000;
  check(
    "just below the boundary is treated as seconds",
    time.toDate(justUnder).getTime() === justUnder * 1000,
  );
  check(
    "at the boundary is treated as milliseconds",
    time.toDate(atBoundary).getTime() === atBoundary,
  );
}

console.log("\nISO strings and absent values");
{
  check(
    "an ISO string parses directly",
    time.toDate("2026-10-15T09:41:14").getFullYear() === 2026,
  );
  check("null has no date", time.toDate(null) === null);
  check("undefined has no date", time.toDate(undefined) === null);
  check("the empty string has no date", time.toDate("") === null);
  check("an unparseable string has no date", time.toDate("not a date") === null);
  check("NaN has no date", time.toDate(Number.NaN) === null);
  check(
    "a rendered date is never the Invalid Date string",
    !/Invalid/.test(time.formatDateTime("not a date")),
    time.formatDateTime("not a date"),
  );
}

console.log("\nformatting");
{
  check(
    "formatDateTime uses the em dash for a missing value",
    time.formatDateTime(null) === "—",
  );
  check(
    "formatTime uses the em dash for a missing value",
    time.formatTime(undefined) === "—",
  );
  check(
    "formatDateTime of epoch seconds contains the real year",
    time.formatDateTime(EPOCH_SECONDS).includes("2026"),
    time.formatDateTime(EPOCH_SECONDS),
  );
  check(
    "no formatted value anywhere says 1970",
    ![
      time.formatDateTime(EPOCH_SECONDS),
      time.formatDateTime(EPOCH_MILLIS),
      time.formatDateTime("2026-10-15T09:41:14"),
    ].some((s) => s.includes("1970")),
  );
}

console.log("\ndurations");
{
  check("a duration between two epoch-seconds values is positive", time.secondsBetween(EPOCH_SECONDS, EPOCH_SECONDS + 5) === 5);
  check("a missing endpoint yields null", time.secondsBetween(EPOCH_SECONDS, null) === null);
  check("seconds render as Ns", time.formatDuration(EPOCH_SECONDS, EPOCH_SECONDS + 4) === "4s");
  check(
    "minutes render as Nm Ms",
    time.formatDuration(EPOCH_SECONDS, EPOCH_SECONDS + 92) === "1m 32s",
    time.formatDuration(EPOCH_SECONDS, EPOCH_SECONDS + 92),
  );
  check(
    "a duration with a missing end renders as an em dash, not NaN",
    time.formatDuration(EPOCH_SECONDS, null) === "—",
  );
  check(
    "the mixed case works: seconds start, milliseconds end",
    Math.round(time.secondsBetween(EPOCH_SECONDS, EPOCH_MILLIS)) === 0,
  );
}

// ===========================================================================
console.log(`\n${passed} passed, ${failures.length} failed`);
if (failures.length) {
  console.log(`\nFailed checks:\n  - ${failures.join("\n  - ")}`);
  process.exit(1);
}
