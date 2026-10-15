/**
 * Verification harness for `lib/evidence.ts` — the module that tells a reader
 * **why** a pair got its verdict.
 *
 * WHY THIS EXISTS: the results page used to show one column, "Score", holding
 * `best_score`. Measured on the synthetic bank, `NO` pairs reach 1.340 and
 * `MATCH` pairs sit as low as 1.000, so that number cannot separate the classes
 * and cannot be acted on. The *evidence types* separate them, and the rules
 * that turn evidence into a verdict live in `silos_mesh/core.py`:
 *
 *     EXCLUSION present                  -> EXCLUDED
 *     SPECIAL present                    -> REDUCED
 *     has_strong and not vetoed          -> MATCH
 *     semantic tie-break (needs algo.)   -> CANDIDATE_LIKELY
 *     medium_count >= 2 and not vetoed   -> CANDIDATE_LIKELY
 *     otherwise                          -> NO
 *
 * `lib/evidence.ts` re-implements those rules for display. A re-implementation
 * that drifts is worse than no explanation at all, because it would caption a
 * badge with the wrong reason. This file is what notices.
 *
 * WHY THIS SHAPE: same as `verify-auth.mjs` and `verify-time.mjs` — no DOM, no
 * test runner in this workspace. It transpiles the REAL shipped module with the
 * project's own TypeScript and asserts on what it does. The Python side of the
 * same contract is `tests/integration/test_zz_audit_and_time_contract.py`,
 * which checks the shapes; this checks the *reasoning*.
 *
 * Run:  node scripts/verify-evidence.mjs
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

const evidence = loadTs(join(ROOT, "lib", "evidence.ts"));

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

function section(title) {
    console.log(`\n${title}`);
}

/** A pair as `/api/pairs` sends it. */
function pair(types, promotion, extras = {}) {
    return {
        left: { silo: "a", asset: "t", column: "l" },
        right: { silo: "b", asset: "t", column: "r" },
        promotion,
        best_score: 1,
        evidence: types.map((t, i) => ({
            worker_id: `w${i}`,
            score: 1,
            rationale: "r",
            evidence_type: t,
            ...extras,
        })),
    };
}

// ---------------------------------------------------------------------------
// The enum must match the backend, in both directions.
// ---------------------------------------------------------------------------

// `silos_mesh/core.py::EvidenceType`, transcribed. If the backend grows a
// member, this test fails until the interface is taught about it — which is the
// bug that was already there: `FRAMEWORK_GUIDED` was emitted by the backend and
// missing from `lib/types.ts`.
const BACKEND_EVIDENCE_TYPES = [
    "IDENTIFIER",
    "DISTRIBUTION",
    "EMBEDDING",
    "TEMPORAL",
    "FK_STRUCTURAL",
    "FRAMEWORK_GUIDED",
    "PATTERN",
    "SPECIAL",
    "EXCLUSION",
    "SEMANTIC",
    "VALUE_OVERLAP",
    "VALUE_DISJOINT",
];

const CLASSIFICATION_STRONG = ["IDENTIFIER", "FK_STRUCTURAL", "VALUE_OVERLAP", "FRAMEWORK_GUIDED"];
const CLASSIFICATION_MEDIUM = ["DISTRIBUTION", "EMBEDDING", "TEMPORAL", "PATTERN"];
const CLASSIFICATION_NEGATIVE = ["VALUE_DISJOINT"];

// `lib/types.ts::Promotion`, transcribed. The verdict vocabulary is presented
// on more than one page, so it lives in `lib/evidence.ts` — a single shared
// copy. These checks are what stop a page from re-declaring its own badge tone
// for a verdict, which is how the same word ends up meaning two things.
const PROMOTIONS = ["MATCH", "CANDIDATE_LIKELY", "NO", "EXCLUDED", "REDUCED"];

const BADGE_TONES = ["match", "candidate", "neutral", "excluded", "reduced"];

section("the evidence vocabulary matches the backend");
{
    const presented = Object.keys(evidence.EVIDENCE_PRESENTATION).sort();
    check(
        "every backend evidence type has a presentation entry",
        BACKEND_EVIDENCE_TYPES.every((t) => presented.includes(t)),
        `missing: ${BACKEND_EVIDENCE_TYPES.filter((t) => !presented.includes(t)).join(", ")}`,
    );
    check(
        "the interface invents no evidence type the backend cannot emit",
        presented.every((t) => BACKEND_EVIDENCE_TYPES.includes(t)),
        `extra: ${presented.filter((t) => !BACKEND_EVIDENCE_TYPES.includes(t)).join(", ")}`,
    );
    check(
        "the count agrees (this is the check FRAMEWORK_GUIDED failed)",
        presented.length === BACKEND_EVIDENCE_TYPES.length,
        `${presented.length} vs ${BACKEND_EVIDENCE_TYPES.length}`,
    );
    check(
        "every entry has a label and a gloss a reader can act on",
        presented.every(
            (t) =>
                typeof evidence.EVIDENCE_PRESENTATION[t].label === "string" &&
                evidence.EVIDENCE_PRESENTATION[t].label.length > 0 &&
                evidence.EVIDENCE_PRESENTATION[t].gloss.length > 20,
        ),
    );
}

section("the strength classification matches silos_mesh/core.py");
{
    const strong = [...evidence.STRONG_EVIDENCE].sort();
    const medium = [...evidence.MEDIUM_EVIDENCE].sort();
    const negative = [...evidence.NEGATIVE_EVIDENCE].sort();
    check("STRONG_EVIDENCE", JSON.stringify(strong) === JSON.stringify([...CLASSIFICATION_STRONG].sort()), strong.join(","));
    check("MEDIUM_EVIDENCE", JSON.stringify(medium) === JSON.stringify([...CLASSIFICATION_MEDIUM].sort()), medium.join(","));
    check("NEGATIVE_EVIDENCE", JSON.stringify(negative) === JSON.stringify([...CLASSIFICATION_NEGATIVE].sort()), negative.join(","));
    check(
        "the three sets do not overlap",
        ![...evidence.STRONG_EVIDENCE].some((t) => evidence.MEDIUM_EVIDENCE.has(t)) &&
        ![...evidence.NEGATIVE_EVIDENCE].some((t) => evidence.STRONG_EVIDENCE.has(t)),
    );
}

// ---------------------------------------------------------------------------
// The verdict vocabulary is shared, complete, and legible.
//
// Two pages render verdict badges. When each carried its own copy of the tone
// map and the hover gloss, a verdict could acquire a different colour or a
// different explanation depending on which screen you were on. The vocabulary
// now lives in `lib/evidence.ts`; these checks are what keep it complete.
// ---------------------------------------------------------------------------

section("the verdict vocabulary is shared and complete");
{
    const ordered = [...evidence.PROMOTIONS];
    check(
        "PROMOTIONS covers every verdict",
        ordered.length === PROMOTIONS.length && PROMOTIONS.every((p) => ordered.includes(p)),
        `got ${ordered.join(",")}`,
    );
    check("PROMOTIONS has no duplicates", new Set(ordered).size === ordered.length);
    check(
        "every verdict has a badge tone",
        PROMOTIONS.every((p) => typeof evidence.PROMO_TONE[p] === "string"),
        PROMOTIONS.filter((p) => !evidence.PROMO_TONE[p]).join(","),
    );
    check(
        "no badge tone is invented",
        PROMOTIONS.every((p) => BADGE_TONES.includes(evidence.PROMO_TONE[p])),
        PROMOTIONS.map((p) => `${p}=${evidence.PROMO_TONE[p]}`).join(","),
    );
    check(
        "every verdict has a gloss a reader can act on",
        PROMOTIONS.every(
            (p) => typeof evidence.PROMO_GLOSS[p] === "string" && evidence.PROMO_GLOSS[p].length > 30,
        ),
        PROMOTIONS.filter((p) => (evidence.PROMO_GLOSS[p] || "").length <= 30).join(","),
    );
    check(
        "the glosses are distinct",
        new Set(PROMOTIONS.map((p) => evidence.PROMO_GLOSS[p])).size === PROMOTIONS.length,
    );
    check(
        "the tones are distinct except where two verdicts genuinely share one",
        // Only `NO` is neutral; EXCLUDED and REDUCED must not look alike, because
        // one means "forbidden" and the other means "degraded on purpose".
        evidence.PROMO_TONE.EXCLUDED !== evidence.PROMO_TONE.REDUCED,
    );
    check(
        "governance verdicts read as governance",
        /never be joined/i.test(evidence.PROMO_GLOSS.EXCLUDED) &&
        /Art\. 9/.test(evidence.PROMO_GLOSS.REDUCED),
    );
}

// ---------------------------------------------------------------------------
// The promotion rules, case by case against the Python.
// ---------------------------------------------------------------------------

section("the verdict rules reproduce CandidatePair.promotion");
{
    const cases = [
        // [evidence types, expected verdict, why]
        [["VALUE_OVERLAP"], "MATCH", "one strong signal promotes alone"],
        [["IDENTIFIER"], "MATCH", "identifier alone is strong"],
        [["FK_STRUCTURAL"], "MATCH", "foreign key alone is strong"],
        [["FRAMEWORK_GUIDED"], "MATCH", "your own framework is strong"],
        [["IDENTIFIER", "PATTERN"], "MATCH", "strong plus corroboration"],
        [["DISTRIBUTION"], "NO", "one medium signal is not enough"],
        [["DISTRIBUTION", "PATTERN"], "CANDIDATE_LIKELY", "two mediums corroborate"],
        [["DISTRIBUTION", "PATTERN", "TEMPORAL"], "CANDIDATE_LIKELY", "three mediums"],
        [["PATTERN", "TEMPORAL"], "CANDIDATE_LIKELY", "a different medium pair"],
        [[], "NO", "no evidence"],
        [["VALUE_OVERLAP", "VALUE_DISJOINT"], "NO", "the veto blocks a shape-only promotion"],
        [["IDENTIFIER", "VALUE_DISJOINT"], "NO", "the veto overrides a strong signal"],
        [["DISTRIBUTION", "VALUE_DISJOINT"], "NO", "the veto with only weak support"],
        [["EXCLUSION"], "EXCLUDED", "payroll beats everything"],
        [["EXCLUSION", "VALUE_OVERLAP"], "EXCLUDED", "even with a strong signal present"],
        [["SPECIAL"], "REDUCED", "GDPR Art. 9 degrades the pair"],
        [["SPECIAL", "VALUE_OVERLAP"], "REDUCED", "still degraded"],
        [["EXCLUSION", "SPECIAL"], "EXCLUDED", "exclusion outranks reduction"],
        [["SEMANTIC", "PATTERN"], "CANDIDATE_LIKELY", "the model plus one algorithmic corroboration"],
        [["SEMANTIC"], "NO", "the model alone is never trusted"],
        [["SEMANTIC", "VALUE_OVERLAP"], "MATCH", "the strong signal decides, not the model"],
    ];

    for (const [types, expected, why] of cases) {
        const got = evidence.explainPair(pair(types, expected)).promotion;
        check(
            `${types.join("+") || "(none)"} -> ${expected}  [${why}]`,
            got === expected,
            `got ${got}`,
        );
    }
}

section("the explanation is readable, not just correct");
{
    const e = evidence.explainPair(pair(["IDENTIFIER", "VALUE_OVERLAP"], "MATCH"));
    check("it produces a sentence", typeof e.sentence === "string" && e.sentence.length > 30, e.sentence);
    check("it names the decisive evidence", e.decisive.length === 2, e.decisive.join(","));
    check("a MATCH sentence says why it is enough", /on its own/i.test(e.sentence), e.sentence);
    check("it is not governed", e.governed === false);

    const vetoed = evidence.explainPair(pair(["IDENTIFIER", "VALUE_DISJOINT"], "NO"));
    check("a vetoed pair reports the veto", vetoed.vetoing.includes("VALUE_DISJOINT"));
    check("a vetoed pair explains the disagreement", /no values|share no/i.test(vetoed.sentence), vetoed.sentence);

    const reduced = evidence.explainPair(pair(["SPECIAL"], "REDUCED"));
    check("a governance override is flagged", reduced.governed === true);
    check("a reduced pair mentions Art. 9", /Art\. 9/.test(reduced.sentence), reduced.sentence);

    const excluded = evidence.explainPair(pair(["EXCLUSION"], "EXCLUDED"));
    check("an excluded pair says never joined", /never be joined/i.test(excluded.sentence), excluded.sentence);

    const single = evidence.explainPair(pair(["DISTRIBUTION"], "NO"));
    check("a lone weak signal says one is not enough", /not enough/i.test(single.sentence), single.sentence);
}

section("agreement with the API is reported, not assumed");
{
    check(
        "it agrees when the evidence implies the reported verdict",
        evidence.explanationAgreesWithApi(pair(["VALUE_OVERLAP"], "MATCH")) === true,
    );
    check(
        "it disagrees when the API reports a verdict the evidence cannot support",
        evidence.explanationAgreesWithApi(pair([], "MATCH")) === false,
    );
    check(
        "a governed pair agrees with its override",
        evidence.explanationAgreesWithApi(pair(["EXCLUSION"], "EXCLUDED")) === true,
    );
}

section("degenerate input does not throw");
{
    // A pair with no `evidence` key at all: the API can send that for a
    // re-hydrated graph, and a crash here would take the whole page down.
    const bare = {
        left: { silo: "a", asset: "t", column: "l" },
        right: { silo: "b", asset: "t", column: "r" },
        promotion: "NO",
        best_score: 0,
    };
    let threw = false;
    try {
        const e = evidence.explainPair(bare);
        check("a pair without an evidence array is handled", e.promotion === "NO", e.promotion);
    } catch (err) {
        threw = true;
        failures.push(`explainPair threw on a pair with no evidence: ${err.message}`);
    }
    check("it did not throw", threw === false);
}

// ===========================================================================
console.log(`\n${passed} passed, ${failures.length} failed`);
if (failures.length) {
    console.log(`\nFailed checks:\n  - ${failures.join("\n  - ")}`);
    process.exit(1);
}
