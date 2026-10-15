/**
 * Why a pair got its verdict — the product's central claim, made visible.
 *
 * MESH_SILOS promotes a pair only when the evidence justifies it, and stores the
 * evidence. The interface used to show one number (`best_score`) in a column
 * headed "Score", which is unreadable on its own and, worse, misleading:
 * measured on the synthetic bank, `NO` pairs reach 1.340 and `MATCH` pairs sit
 * as low as 1.000, so the score does **not** separate the classes. The
 * evidence *types* do, and the rules below mirror
 * `mesh_silos/core.py::CandidatePair.promotion` exactly.
 *
 *   EXCLUSION present                  -> EXCLUDED   (payroll; beats everything)
 *   SPECIAL present                    -> REDUCED    (GDPR Art. 9)
 *   has_strong and not vetoed          -> MATCH
 *   semantic tie-break (needs algo.)   -> CANDIDATE_LIKELY
 *   medium_count >= 2 and not vetoed   -> CANDIDATE_LIKELY
 *   otherwise                          -> NO
 *
 * `VALUE_DISJOINT` **vetoes** a shape-only promotion but never downgrades an
 * existing strong match: a pair the algorithm already tied structurally stays
 * matched, with the disagreement kept in the evidence for the auditor. That
 * asymmetry is deliberate and is reproduced here rather than smoothed over.
 *
 * The groupings come from `mesh_silos/core.py` — `STRONG_EVIDENCE`,
 * `MEDIUM_EVIDENCE`, `NEGATIVE_EVIDENCE` — and are duplicated here because the
 * API sends type strings, not the classification. If they ever diverge, the
 * tests in `frontend/scripts/verify-evidence.mjs` are what notice.
 */

import type { CandidatePair, Direction, EvidenceRecord, EvidenceType, Promotion } from "./types";

/** Promotes a pair on its own. `mesh_silos/core.py::STRONG_EVIDENCE`. */
export const STRONG_EVIDENCE: ReadonlySet<EvidenceType> = new Set<EvidenceType>([
    "IDENTIFIER",
    "FK_STRUCTURAL",
    "VALUE_OVERLAP",
    "FRAMEWORK_GUIDED",
]);

/** Corroborates; two of these reach CANDIDATE_LIKELY. `MEDIUM_EVIDENCE`. */
export const MEDIUM_EVIDENCE: ReadonlySet<EvidenceType> = new Set<EvidenceType>([
    "DISTRIBUTION",
    "EMBEDDING",
    "TEMPORAL",
    "PATTERN",
]);

/** Forbids a shape-only promotion. `NEGATIVE_EVIDENCE`. */
export const NEGATIVE_EVIDENCE: ReadonlySet<EvidenceType> = new Set<EvidenceType>([
    "VALUE_DISJOINT",
]);

/** Governance overrides: these decide the verdict before anything else does. */
export const GOVERNANCE_EVIDENCE: ReadonlySet<EvidenceType> = new Set<EvidenceType>([
    "SPECIAL",
    "EXCLUSION",
]);

type Tone = "match" | "candidate" | "neutral" | "reduced" | "excluded";

export interface EvidencePresentation {
    /** Short label for a chip. */
    label: string;
    /** One clause, for a `title` attribute or a legend. */
    gloss: string;
    tone: Tone;
}

/**
 * Presentation for each evidence type. The `gloss` is what the type *means*,
 * not what it is called — a reader should not have to know the codebase.
 */
export const EVIDENCE_PRESENTATION: Record<EvidenceType, EvidencePresentation> = {
    IDENTIFIER: {
        label: "identifier",
        gloss: "Both columns hold the same kind of identifier (a NIF, an EAN, an IBAN…).",
        tone: "match",
    },
    VALUE_OVERLAP: {
        label: "value overlap",
        gloss: "The two columns really share values, not just a shape.",
        tone: "match",
    },
    FK_STRUCTURAL: {
        label: "foreign key",
        gloss: "One column is the key the other one points at.",
        tone: "match",
    },
    FRAMEWORK_GUIDED: {
        label: "framework",
        gloss: "Your own Knowledge Framework declares these two belong together.",
        tone: "match",
    },
    DISTRIBUTION: {
        label: "distribution",
        gloss: "The value distributions have the same shape.",
        tone: "neutral",
    },
    PATTERN: {
        label: "pattern",
        gloss: "The values share a shape (length, character classes).",
        tone: "neutral",
    },
    TEMPORAL: {
        label: "temporal",
        gloss: "The date ranges line up.",
        tone: "neutral",
    },
    EMBEDDING: {
        label: "embedding",
        gloss: "The column names are semantically close. No worker emits this yet.",
        tone: "neutral",
    },
    SEMANTIC: {
        label: "semantic",
        gloss: "The local model's verdict. It never decides alone.",
        tone: "candidate",
    },
    VALUE_DISJOINT: {
        label: "no overlap",
        gloss: "Both columns were sampled and share no values. This blocks a shape-only match.",
        tone: "excluded",
    },
    SPECIAL: {
        label: "Art. 9 data",
        gloss: "Special-category data. The pair is reduced and cannot reach an artefact.",
        tone: "reduced",
    },
    EXCLUSION: {
        label: "excluded",
        gloss: "A column that must never be joined (payroll, health). Hard override.",
        tone: "excluded",
    },
};

export interface PairExplanation {
    /** The verdict, as the backend would compute it. */
    promotion: Promotion;
    /** One sentence a steward can read out loud. */
    sentence: string;
    /** The evidence that decided it — what to show first. */
    decisive: EvidenceType[];
    /** Evidence present but not decisive. */
    supporting: EvidenceType[];
    /** Blocking evidence, if any. */
    vetoing: EvidenceType[];
    /** True when a governance rule overrode the algorithmic verdict. */
    governed: boolean;
}

/** Badge tones available for a verdict. Matches the design tokens. */
export type VerdictTone = Tone;

/**
 * Verdicts in the order a steward triages them: the ones that need a decision
 * first, the ones that are already settled last.
 */
export const PROMOTIONS: readonly Promotion[] = [
    "MATCH",
    "CANDIDATE_LIKELY",
    "REDUCED",
    "EXCLUDED",
    "NO",
];

/** Badge tone per verdict. */
export const PROMO_TONE: Record<Promotion, VerdictTone> = {
    MATCH: "match",
    CANDIDATE_LIKELY: "candidate",
    NO: "neutral",
    EXCLUDED: "excluded",
    REDUCED: "reduced",
};

/**
 * The gloss a verdict badge carries, so a reader never has to guess a label.
 *
 * These live here rather than in each page because two pages render verdict
 * badges and the same word must not mean something different on each. The
 * project has already been bitten once by two private copies of the same
 * control drifting apart (the Jensen-Shannon implementations); the harness
 * `scripts/verify-evidence.mjs` asserts these cover exactly the verdict set.
 */
export const PROMO_GLOSS: Record<Promotion, string> = {
    MATCH: "Promoted: the evidence justifies it on its own.",
    CANDIDATE_LIKELY: "Needs a human: corroborated but not conclusive.",
    NO: "Not promoted: compared, and the evidence did not support it.",
    REDUCED: "Degraded on purpose: special-category data (GDPR Art. 9).",
    EXCLUDED: "Blocked outright: a column that must never be joined.",
};

/**
 * Match directions a reviewer can choose, in a fixed order.
 *
 * `"?"` is deliberately absent: it is not a direction anyone selects, it is
 * the profiler reporting it could not measure one. It is rendered, never
 * offered — which is why the Model screen iterates this and not the type.
 */
export const DIRECTIONS: readonly Direction[] = ["1:1", "1:X", "X:1", "X:X"];

/** Plain-language name for a direction, for a tooltip or an aria-label. */
export const DIRECTION_LABEL: Record<Direction, string> = {
    "1:1": "one to one",
    "1:X": "one to many",
    "X:1": "many to one",
    "X:X": "many to many",
    "?": "unmeasured",
};

/** One clause explaining a direction, so a reader never has to guess. */
export const DIRECTION_GLOSS: Record<Direction, string> = {
    "1:1": "Both columns are unique — one value on each side matches one on the other.",
    "1:X": "The left column is unique and the right repeats: one left row relates to many right rows.",
    "X:1": "The left column repeats and the right is unique: many left rows relate to one right row.",
    "X:X": "Both columns repeat — many-to-many.",
    "?": "The profiler saw no rows, so uniqueness could not be measured.",
};

function presentTypes(evidence: EvidenceRecord[]): EvidenceType[] {
    // De-duplicated and ordered by the presentation map, so a row's chips are
    // stable between renders and between pairs with the same evidence set.
    const seen = new Set<EvidenceType>();
    for (const e of evidence) seen.add(e.evidence_type);
    return [...seen].sort((a, b) => a.localeCompare(b));
}

/**
 * Explain a pair from its own evidence.
 *
 * Recomputed here rather than trusting `pair.promotion` alone so the two can be
 * compared: `PairExplanation.agreesWithApi` is false when the interface would
 * have decided differently, which is a signal worth surfacing rather than
 * hiding (see the results page, which shows it).
 */
export function explainPair(pair: CandidatePair): PairExplanation {
    const types = presentTypes(pair.evidence ?? []);
    const has = (t: EvidenceType) => types.includes(t);
    const strong = types.filter((t) => STRONG_EVIDENCE.has(t));
    const medium = types.filter((t) => MEDIUM_EVIDENCE.has(t));
    const negative = types.filter((t) => NEGATIVE_EVIDENCE.has(t));
    const governed = types.some((t) => GOVERNANCE_EVIDENCE.has(t));

    // Mirrors `CandidatePair.promotion`, in the same order.
    let promotion: Promotion;
    let decisive: EvidenceType[] = [];
    let sentence: string;

    if (has("EXCLUSION")) {
        promotion = "EXCLUDED";
        decisive = ["EXCLUSION"];
        sentence =
            "Excluded: one of these columns must never be joined (payroll or equivalent), so the pair is blocked whatever the other evidence says.";
    } else if (has("SPECIAL")) {
        promotion = "REDUCED";
        decisive = ["SPECIAL"];
        sentence =
            "Reduced: this touches special-category data (GDPR Art. 9), so it is degraded on purpose and cannot reach an artefact.";
    } else if (strong.length > 0 && negative.length === 0) {
        promotion = "MATCH";
        decisive = strong;
        sentence = `Matched on ${strong.map((t) => EVIDENCE_PRESENTATION[t].label).join(" + ")}, which is enough to promote on its own.`;
    } else if (strong.length > 0 && negative.length > 0) {
        // `has_strong` stays true with negative evidence present, but the veto
        // blocks promotion to MATCH. The backend reaches NO in this case.
        promotion = "NO";
        decisive = negative;
        sentence =
            "Not promoted: the structural signal is strong, but the columns share no values, so it is kept out of the crosswalk and the disagreement is recorded.";
    } else if (has("SEMANTIC") && medium.length >= 1) {
        promotion = "CANDIDATE_LIKELY";
        decisive = ["SEMANTIC"];
        sentence =
            "Needs review: the local model flagged it and an algorithmic worker agrees, but neither is decisive on its own.";
    } else if (medium.length >= 2 && negative.length === 0) {
        promotion = "CANDIDATE_LIKELY";
        decisive = medium;
        sentence = `Needs review: ${medium.length} independent weaker signals agree (${medium
            .map((t) => EVIDENCE_PRESENTATION[t].label)
            .join(", ")}), which is suggestive but not conclusive.`;
    } else if (negative.length > 0) {
        promotion = "NO";
        decisive = negative;
        sentence = "Not promoted: the columns were sampled and share no values.";
    } else if (medium.length === 1) {
        promotion = "NO";
        decisive = medium;
        sentence = `Not promoted: only one weak signal (${EVIDENCE_PRESENTATION[medium[0]].label}), and one is not enough.`;
    } else {
        promotion = "NO";
        sentence = "Not promoted: no evidence supported a link.";
    }

    const supporting = types.filter(
        (t) =>
            !decisive.includes(t) &&
            (STRONG_EVIDENCE.has(t) || MEDIUM_EVIDENCE.has(t) || t === "SEMANTIC"),
    );

    return {
        promotion,
        sentence,
        decisive,
        supporting,
        vetoing: negative,
        governed,
    };
}

/** True when the interface's reading matches what the API reported. */
export function explanationAgreesWithApi(pair: CandidatePair): boolean {
    return explainPair(pair).promotion === pair.promotion;
}
