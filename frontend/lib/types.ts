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

export type EvidenceType =
  | "IDENTIFIER" | "DISTRIBUTION" | "EMBEDDING" | "TEMPORAL"
  | "FK_STRUCTURAL" | "PATTERN" | "VALUE_OVERLAP" | "VALUE_DISJOINT"
  | "SPECIAL" | "EXCLUSION" | "SEMANTIC";

export interface ColumnRef {
  silo: string;
  asset: string;
  column: string;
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
}

export interface SiloAsset {
  silo: string;
  name: string;
  kind: "table" | "csv" | "parquet" | "json_records" | "json_wrapped";
  columns: string[];
  location: string;
  row_count: number;
}

export interface SiloSummary {
  name: string;
  uri: string;
  assets: SiloAsset[];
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
  promotion_counts: PromotionCounts;
  compliance: ComplianceReadiness;
  version: string;
}