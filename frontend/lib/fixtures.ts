/**
 * In-memory demo fixtures used when the FastAPI backend is offline.
 * Mirrors the synthetic bank's six silos and 29 MATCH pairs the
 * Python orchestrator produces.
 */

import type {
  AuditEntry, CandidatePair, JobSummary, Page, ProjectOverview,
  PromotionCounts, SiloAsset, SiloSummary,
} from "./types";

const now = () => new Date().toISOString();

/**
 * The demo silos with their catalogues.
 *
 * Private, and the two exports below are what consumers use: the API returns
 * summaries from `/api/silos` and a page of assets from
 * `/api/silos/{name}/assets`, so the offline fixtures have to have the same two
 * shapes or the demo screens would exercise a contract the server no longer
 * has.
 */
const _DEMO_SILO_ASSETS: { name: string; uri: string; assets: SiloAsset[] }[] = [
  {
    name: "customers_es",
    uri: "file://fixtures/customers_es.sqlite",
    assets: [{
      silo: "customers_es", name: "customers_es", kind: "table",
      columns: ["id", "dni", "nombre", "email", "telefono", "iban", "fecha_alta", "segmento", "sucursal"],
      location: "fixtures/customers_es.sqlite", row_count: 60,
    }],
  },
  {
    name: "customers_pt",
    uri: "file://fixtures/customers_pt.sqlite",
    assets: [{
      silo: "customers_pt", name: "clientes_pt", kind: "table",
      columns: ["id_cliente", "nif", "nome", "email", "telefone", "iban", "data_registo"],
      location: "fixtures/customers_pt.sqlite", row_count: 60,
    }],
  },
  {
    name: "crm_export",
    uri: "file://fixtures/crm_export.csv",
    assets: [{
      silo: "crm_export", name: "crm_export.csv", kind: "csv",
      columns: ["customer_code", "contact_email", "contact_phone", "contact_nif"],
      location: "fixtures/crm_export.csv", row_count: 60,
    }],
  },
  {
    name: "kyc_records",
    uri: "file://fixtures/kyc_records.json",
    assets: [{
      silo: "kyc_records", name: "kyc_records.json", kind: "json_records",
      columns: ["subject_id", "doc_number", "email_contact", "phone_e164", "country_residence", "pep_flag"],
      location: "fixtures/kyc_records.json", row_count: 60,
    }],
  },
  {
    name: "accounts",
    uri: "file://fixtures/accounts.parquet",
    assets: [{
      silo: "accounts", name: "accounts.parquet", kind: "parquet",
      columns: ["account_id", "customer_dni", "iban", "balance_eur", "open_date"],
      location: "fixtures/accounts.parquet", row_count: 60,
    }],
  },
  {
    name: "branches",
    uri: "file://fixtures/branches.csv",
    assets: [{
      silo: "branches", name: "branches.csv", kind: "csv",
      columns: ["branch_id", "branch_name", "country_iso", "manager_email"],
      location: "fixtures/branches.csv", row_count: 8,
    }],
  },
];

function _summarise(s: { name: string; uri: string; assets: SiloAsset[] }): SiloSummary {
  return {
    name: s.name,
    uri: s.uri,
    assets: s.assets.length,
    columns: s.assets.reduce((n, a) => n + a.columns.length, 0),
    rows: s.assets.reduce((n, a) => n + Math.max(0, a.row_count || 0), 0),
  };
}

/** `/api/silos` — a page of summaries, not the catalogue. */
export const DEMO_MESH_SILOS: Page<SiloSummary> = {
  items: _DEMO_SILO_ASSETS.map(_summarise),
  total: _DEMO_SILO_ASSETS.length,
  count: _DEMO_SILO_ASSETS.length,
  offset: 0,
  limit: 200,
};

/** `/api/silos/{name}/assets` — one page of the catalogue, for the offline demo. */
export function demoSiloAssets(
  name: string,
  { limit = 50, offset = 0, q = "" }: { limit?: number; offset?: number; q?: string } = {},
): Page<SiloAsset> {
  const silo = _DEMO_SILO_ASSETS.find((s) => s.name === name);
  const needle = q.trim().toLowerCase();
  const matched = (silo?.assets ?? []).filter((a) => {
    if (!needle) return true;
    return [a.schema, a.name, a.kind].filter(Boolean).join(" ").toLowerCase().includes(needle);
  });
  const window = matched.slice(Math.max(0, offset), Math.max(0, offset) + limit);
  return { items: window, total: matched.length, count: window.length, offset, limit };
}

const pair = (
  lsilo: string, lasset: string, lcol: string,
  rsilo: string, rasset: string, rcol: string,
  promotion: "MATCH" | "CANDIDATE_LIKELY" | "NO", score: number,
  rationale: string,
): CandidatePair => ({
  left: { silo: lsilo, asset: lasset, column: lcol },
  right: { silo: rsilo, asset: rasset, column: rcol },
  promotion,
  best_score: score,
  evidence: [{ worker_id: "identifier_worker_v1", score, rationale, evidence_type: "IDENTIFIER" }],
});

export const DEMO_PAIRS: CandidatePair[] = [
  pair("customers_es", "customers_es", "email", "customers_pt", "clientes_pt", "email", "MATCH", 1.0, "Both columns profile as email from content."),
  pair("customers_es", "customers_es", "email", "crm_export", "crm_export.csv", "contact_email", "MATCH", 1.0, "Both columns profile as email from content."),
  pair("customers_es", "customers_es", "email", "kyc_records", "kyc_records.json", "email_contact", "MATCH", 1.0, "Both columns profile as email from content."),
  pair("customers_es", "customers_es", "telefono", "customers_pt", "clientes_pt", "telefone", "MATCH", 1.0, "Both columns profile as phone_e164 from content."),
  pair("customers_es", "customers_es", "telefono", "crm_export", "crm_export.csv", "contact_phone", "MATCH", 1.0, "Both columns profile as phone_e164 from content."),
  pair("customers_es", "customers_es", "telefono", "kyc_records", "kyc_records.json", "phone_e164", "MATCH", 1.0, "Both columns profile as phone_e164 from content."),
  pair("customers_es", "customers_es", "dni", "customers_pt", "clientes_pt", "nif", "MATCH", 0.85, "Cross-country national ID pair: nif_es ↔ nif_pt."),
  pair("customers_es", "customers_es", "dni", "accounts", "accounts.parquet", "customer_dni", "MATCH", 1.0, "Both columns profile as nif_es from content."),
  pair("customers_es", "customers_es", "dni", "kyc_records", "kyc_records.json", "doc_number", "MATCH", 1.0, "Both columns profile as nif_es from content."),
  pair("customers_es", "customers_es", "dni", "crm_export", "crm_export.csv", "contact_nif", "MATCH", 1.0, "Both columns profile as nif_es from content."),
  pair("customers_es", "customers_es", "iban", "customers_pt", "clientes_pt", "iban", "MATCH", 1.0, "Both columns profile as iban from content."),
  pair("customers_es", "customers_es", "iban", "accounts", "accounts.parquet", "iban", "MATCH", 1.0, "Both columns profile as iban from content."),
  pair("accounts", "accounts.parquet", "customer_dni", "kyc_records", "kyc_records.json", "doc_number", "MATCH", 1.0, "Both columns profile as nif_es from content."),
  pair("customers_pt", "clientes_pt", "email", "crm_export", "crm_export.csv", "contact_email", "MATCH", 1.0, "Both columns profile as email from content."),
  pair("customers_pt", "clientes_pt", "email", "kyc_records", "kyc_records.json", "email_contact", "MATCH", 1.0, "Both columns profile as email from content."),
  pair("customers_pt", "clientes_pt", "telefone", "kyc_records", "kyc_records.json", "phone_e164", "MATCH", 1.0, "Both columns profile as phone_e164 from content."),
  pair("customers_pt", "clientes_pt", "telefone", "crm_export", "crm_export.csv", "contact_phone", "MATCH", 1.0, "Both columns profile as phone_e164 from content."),
  pair("customers_pt", "clientes_pt", "nif", "kyc_records", "kyc_records.json", "doc_number", "MATCH", 0.85, "Cross-country national ID pair: nif_pt ↔ nif_es."),
  pair("customers_pt", "clientes_pt", "nif", "crm_export", "crm_export.csv", "contact_nif", "MATCH", 0.85, "Cross-country national ID pair: nif_pt ↔ nif_es."),
  pair("customers_pt", "clientes_pt", "iban", "accounts", "accounts.parquet", "iban", "MATCH", 1.0, "Both columns profile as iban from content."),
  pair("crm_export", "crm_export.csv", "contact_email", "kyc_records", "kyc_records.json", "email_contact", "MATCH", 1.0, "Both columns profile as email from content."),
  pair("crm_export", "crm_export.csv", "contact_phone", "kyc_records", "kyc_records.json", "phone_e164", "MATCH", 1.0, "Both columns profile as phone_e164 from content."),
  pair("crm_export", "crm_export.csv", "contact_nif", "kyc_records", "kyc_records.json", "doc_number", "MATCH", 1.0, "Both columns profile as nif_es from content."),
  pair("accounts", "accounts.parquet", "iban", "kyc_records", "kyc_records.json", "doc_number", "CANDIDATE_LIKELY", 0.4, "Single-medium evidence."),
  pair("branches", "branches.csv", "branch_id", "customers_es", "customers_es", "sucursal", "CANDIDATE_LIKELY", 0.5, "Two-medium evidence: distribution + length."),
  pair("branches", "branches.csv", "country_iso", "customers_es", "customers_es", "sucursal", "CANDIDATE_LIKELY", 0.5, "Two-medium evidence."),
  pair("branches", "branches.csv", "manager_email", "customers_es", "customers_es", "email", "CANDIDATE_LIKELY", 0.4, "Two-medium evidence."),
  pair("accounts", "accounts.parquet", "balance_eur", "accounts", "accounts.parquet", "open_date", "NO", 0.1, "Different CTypes."),
  pair("branches", "branches.csv", "branch_name", "customers_es", "customers_es", "nombre", "NO", 0.2, "Weak signature overlap; refused by SLM referee."),
];

const auditEntry = (kind: string, payload: Record<string, unknown>, prev: string): AuditEntry => ({
  ts: now(), kind, payload, prev, signature: `ed25519:${prev.slice(0, 12)}…`,
  durable: true,
});

export const DEMO_AUDIT: AuditEntry[] = [
  auditEntry("job.start", { job_id: "job-001", trigger: "verify" }, "0".repeat(64)),
  auditEntry("profile.column", { silo: "customers_es", column: "email", ctype: "email" }, "a".repeat(64)),
  auditEntry("worker.evidence", { left: "customers_es.email", right: "customers_pt.email", evidence_type: "IDENTIFIER", score: 1.0 }, "b".repeat(64)),
  auditEntry("promotion.match", { left: "customers_es.email", right: "customers_pt.email" }, "c".repeat(64)),
  auditEntry("worker.evidence", { left: "customers_es.dni", right: "accounts.customer_dni", evidence_type: "IDENTIFIER", score: 1.0 }, "d".repeat(64)),
  auditEntry("promotion.match", { left: "customers_es.dni", right: "accounts.customer_dni" }, "e".repeat(64)),
  auditEntry("payroll_guard.refused", { silo: "hr_payroll", column: "salario_bruto" }, "f".repeat(64)),
  auditEntry("gdpr_art9.reduced", { silo: "health_records", column: "diagnostico_medico" }, "10".repeat(32)),
  auditEntry("job.end", { job_id: "job-001", pair_count: 29, match_count: 23 }, "11".repeat(32)),
];

export const DEMO_JOBS: JobSummary[] = [
  { id: "job-007", status: "succeeded", started_at: "2026-09-16T10:32:01Z", finished_at: "2026-09-16T10:32:08Z", promotion_counts: { MATCH: 23, CANDIDATE_LIKELY: 4, NO: 2, EXCLUDED: 0, REDUCED: 0 }, pair_count: 29 },
  { id: "job-006", status: "succeeded", started_at: "2026-09-15T18:14:55Z", finished_at: "2026-09-15T18:15:02Z", promotion_counts: { MATCH: 23, CANDIDATE_LIKELY: 4, NO: 2, EXCLUDED: 0, REDUCED: 0 }, pair_count: 29 },
  { id: "job-005", status: "failed", started_at: "2026-09-15T11:01:33Z", finished_at: "2026-09-15T11:01:34Z", error_code: "MESH_E021", error_message: "Connector parquet timed out after 30s." },
  { id: "job-004", status: "succeeded", started_at: "2026-09-14T22:50:14Z", finished_at: "2026-09-14T22:50:20Z", promotion_counts: { MATCH: 23, CANDIDATE_LIKELY: 4, NO: 2, EXCLUDED: 0, REDUCED: 0 }, pair_count: 29 },
  { id: "job-003", status: "succeeded", started_at: "2026-09-13T09:14:00Z", finished_at: "2026-09-13T09:14:06Z", promotion_counts: { MATCH: 23, CANDIDATE_LIKELY: 4, NO: 2, EXCLUDED: 0, REDUCED: 0 }, pair_count: 29 },
];

export const DEMO_PROMOTION_COUNTS: PromotionCounts = {
  MATCH: 23, CANDIDATE_LIKELY: 4, NO: 2, EXCLUDED: 0, REDUCED: 0,
};

export const DEMO_OVERVIEW: ProjectOverview = {
  name: "synthetic-bank-demo",
  silos: DEMO_MESH_SILOS.items,
  total_columns: DEMO_MESH_SILOS.items.reduce((acc, s) => acc + s.columns, 0),
  total_rows: DEMO_MESH_SILOS.items.reduce((acc, s) => acc + s.rows, 0),
  last_run_at: "2026-09-16T10:32:08Z",
  promotion_counts: DEMO_PROMOTION_COUNTS,
  compliance: {
    rgpd_score: 0.92,
    lopdgdd_score: 0.88,
    eu_ai_act_score: 0.81,
    ens_media_score: 0.74,
    payroll_refused: true,
    gdpr_art9_reduced: true,
    audit_log_signed: true,
    audit_log_chain_intact: true,
    audit_log_signed_entries: 42,
    audit_log_anchored: true,
    air_gap_enforced: true,
    sbom_present: true,
    chain_of_custody_present: true,
  },
  version: "0.1.0",
};