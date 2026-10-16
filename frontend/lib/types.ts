/**
 * TypeScript mirror of `silos/core.py`. Keep these in sync — these
 * are the contracts the backend returns and the frontend consumes.
 */

export type CType =
  | "email" | "phone_e164" | "nif_es" | "cif_es" | "iban" | "bic"
  | "datetime" | "date" | "amount" | "enum" | "id_strong" | "id_weak"
  | "name" | "address" | "free_text" | "boolean" | "numeric"
  | "iso_country" | "iso_currency" | "nif_pt" | "ein" | "unknown";

export type PIILevel = "none" | "low" | "medium" | "high" | "special" | "payroll";

export type Promotion = "MATCH" | "CANDIDATE_LIKELY" | "NO" | "EXCLUDED" | "REDUCED";

/**
 * Mirrors `mesh_silos/core.py::EvidenceType`.
 *
 * `FRAMEWORK_GUIDED` was missing here while the backend emitted it — a
 * 12-member enum typed as 11, which is the kind of drift that only shows up as
 * an unhandled case in the interface. `frontend/lib/evidence.ts` has a
 * presentation entry for every member, and `scripts/verify-evidence.mjs`
 * asserts that the two stay in step in both directions.
 */
export type EvidenceType =
  | "IDENTIFIER" | "DISTRIBUTION" | "EMBEDDING" | "TEMPORAL"
  | "FK_STRUCTURAL" | "FRAMEWORK_GUIDED" | "PATTERN"
  | "VALUE_OVERLAP" | "VALUE_DISJOINT"
  | "SPECIAL" | "EXCLUSION" | "SEMANTIC";

export interface ColumnRef {
  silo: string;
  asset: string;
  column: string;
  /**
   * Physical namespace of the asset. Part of the *identity*, not decoration:
   * a warehouse holds ``ventas.orders`` and ``staging.orders`` as two tables,
   * and without the schema their columns would be one node. Empty for a
   * source with no namespace (CSV, SQLite, XLSX).
   */
  schema?: string;
  /** Outer namespace above ``schema`` (Snowflake database, BigQuery project). */
  catalog?: string;
}

export interface EvidenceRecord {
  worker_id: string;
  score: number;
  rationale: string;
  evidence_type: EvidenceType;
  extras?: Record<string, unknown>;
}

export interface CandidatePair {
  left: ColumnRef;
  right: ColumnRef;
  promotion: Promotion;
  best_score: number;
  evidence: EvidenceRecord[];
  /**
   * Cardinality of the relation, inferred from the two columns' profiled
   * uniqueness or set by hand on the Model screen. `null`/absent means "never
   * computed"; `"?"` means "computed and unmeasurable". The two differ on
   * purpose — see `mesh_silos/core.py::Cardinality`.
   */
  direction?: Direction | null;
  /** Who owns the direction: the profiler (`inferred`) or a human (`manual`). */
  direction_source?: "inferred" | "manual";
}

/**
 * How many rows on one side a row on the other relates to.
 *
 * The notation is Power BI's, with `X` for "many" (a value that repeats):
 * `1:1` both unique, `1:X` left unique / right repeats, `X:1` the reverse,
 * `X:X` both repeat. `"?"` is a real state — computed, but unmeasurable
 * because the profiler saw no rows.
 */
export type Direction = "1:1" | "1:X" | "X:1" | "X:X" | "?";

export interface SiloAsset {
  silo: string;
  name: string;
  schema?: string;
  catalog?: string;
  kind: "table" | "view" | "csv" | "parquet" | "json_records" | "json_wrapped";
  columns: string[];
  location: string;
  row_count: number;
  /**
   * Columns the source **declares** as the primary key.
   *
   * Empty means "not declared, or not readable through this connector" — never
   * "there is no primary key". A CSV has no constraints to read and a view
   * usually has none; use `extras.keys_reflected` to tell the two apart.
   */
  primary_key?: string[];
  /** Foreign keys the source declares, one entry per key. */
  foreign_keys?: {
    columns: string[];
    ref_schema: string;
    ref_table: string;
    ref_columns: string[];
  }[];
  extras?: Record<string, unknown>;
}

export interface SiloSummary {
  name: string;
  uri: string;
  /**
   * Registered silos are **counted, not listed**.
   *
   * `/api/silos` used to inline every column of every table of every silo —
   * measured at 3 000 tables that is a 1 044 KB response — so a dashboard
   * showing `silos.length` and `total_columns` parsed the whole warehouse to
   * do it. The catalogue has its own paged route, `/api/silos/{name}/assets`,
   * and these three counts are what the summary screens need.
   */
  assets: number;
  columns: number;
  rows: number;
  /**
   * The storage engine backing this silo, when the server reports it.
   *
   * `/api/graph` carries it on its nodes even when this summary does not, so a
   * declared engine read off the graph wins over anything derived here. See
   * `GraphNode.engine`.
   */
  engine?: string;
}

/**
 * The envelope every paged list route returns.
 *
 * One shape for `/silos`, `/silos/{name}/assets`, `/pairs` and `/audit`, so a
 * client has one pager to write. `total` is **after every filter**, which is
 * what makes a pager real rather than decorative; `count` is the size of the
 * window actually returned, so "showing 50 of 3 000" needs no arithmetic here;
 * and `limit` comes back clamped, so a client can see what it actually got.
 */
export interface Page<T> {
  items: T[];
  total: number;
  count: number;
  offset: number;
  limit: number;
}

/**
 * One **table** in the relationship graph, as `GET /api/graph` reports it.
 *
 * The Crosswalk and the evidence map work at column level, which cannot answer
 * "is there a table that links two silos?". This node can: `silos_reached` is
 * every silo this table is tied to through a shared identifier, so
 * `is_bridge === true` means the table stands *between* silos — the transitory
 * node a multi-source join is usually built on.
 */
export interface GraphNode {
  /** ``silo[.schema].asset`` — the display id. */
  id: string;
  silo: string;
  schema: string;
  asset: string;
  /** How many of this table's columns take part in an identifier concept. */
  columns: number;
  /** Concept keys this table contributes a column to. */
  concepts: string[];
  /** Silos reachable through those concepts, this table's own included. */
  silos_reached: string[];
  /** True when it reaches **two or more silos other than its own**. */
  is_bridge: boolean;
  /** Rows, or `-1` when the silo never reported a count. */
  row_count: number;
  /**
   * The storage engine backing this silo, when the server reports it.
   *
   * Contract note: this is the authoritative channel for the graph. It was
   * added server-side after `lib/engines.ts` shipped a URI-derived fallback,
   * and the resolver prefers it, so the graph stops guessing the moment the
   * payload stops guessing. Optional on purpose: a server without it changes
   * nothing here, it only means every engine reads as derived.
   */
  engine?: string;
}

/** A table-to-table link produced by one identifier concept. */
export interface GraphEdge {
  left: string;
  right: string;
  concept: string;
  promotion: Promotion;
  score: number;
  evidence: string[];
}

/** A `CANDIDATE_LIKELY` edge that would merge two strong concepts. */
export interface GraphHeldBack {
  left: ColumnRef;
  right: ColumnRef;
  promotion: Promotion;
  score: number;
  /** Why it was not joined. Always present; the wording is the backend's. */
  why: string;
}

export interface RelationshipGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  /**
   * Always **complete**, even when `edges` is cut: a bridge missing from the
   * list would be a wrong answer rather than a short one.
   */
  bridges: GraphNode[];
  edges_truncated: boolean;
  summary: {
    tables: number;
    silos: number;
    edges: number;
    bridges: number;
    concepts: number;
    held_back: number;
  };
  held_back?: GraphHeldBack[];
}

export interface PromotionCounts {
  MATCH: number;
  CANDIDATE_LIKELY: number;
  NO: number;
  EXCLUDED: number;
  REDUCED: number;
}

export interface JobSummary {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  started_at: string;
  finished_at?: string | null;
  promotion_counts?: PromotionCounts;
  pair_count?: number;
  error_code?: string;
  error_message?: string;
}

export interface AuditEntry {
  ts: string;
  kind: string;
  payload: Record<string, unknown>;
  /**
   * True when this decision was also written to the signed on-disk chain.
   * The API's audit mirror also carries operational events (`job.start`,
   * `intake.save`, …) that were never signed, and those report `false`.
   */
  durable?: boolean;
  /** The signed-chain hash this entry landed on; present only when `durable`. */
  chain_hash?: string | null;
  /** Present on the demo fixtures; the API mirror does not return a prev. */
  prev?: string;
  signature?: string;
}

export interface ComplianceReadiness {
  rgpd_score: number;
  lopdgdd_score: number;
  eu_ai_act_score: number;
  ens_media_score: number;
  payroll_refused: boolean;
  gdpr_art9_reduced: boolean;
  audit_log_signed: boolean;
  /**
   * The chain verifies against its own records but no external trust
   * anchor is pinned. This is weaker than `audit_log_signed` and is
   * published separately so the UI cannot present it as custody.
   */
  audit_log_chain_intact: boolean;
  audit_log_signed_entries: number;
  audit_log_anchored: boolean;
  air_gap_enforced: boolean;
  sbom_present: boolean;
  chain_of_custody_present: boolean;
}

export interface ProjectOverview {
  name: string;
  silos: SiloSummary[];
  total_columns: number;
  total_rows: number;
  last_run_at: string | null;
  /**
   * Verdict counts for the **latest run** — the same crosswalk `/api/pairs`
   * serves, so these agree with the Crosswalk, the review queue and the map.
   */
  promotion_counts: PromotionCounts;
  /** What the server says that figure means, verbatim. */
  promotion_counts_scope?: string;
  /**
   * Verdict counts summed over **every** run in this process.
   *
   * Higher than `promotion_counts` whenever the project has been woven more
   * than once, and by design: each run re-scores the same columns, so a pair
   * compared three times is counted three times. It is a measure of work done,
   * not of pairs found. The two were once the same field, which made the
   * Overview disagree with every other screen.
   */
  promotion_counts_cumulative?: PromotionCounts;
  /** How many runs contributed to the cumulative figure. */
  runs_counted?: number;
  compliance: ComplianceReadiness;
  version: string;
}