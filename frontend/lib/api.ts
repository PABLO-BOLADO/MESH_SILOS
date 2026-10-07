/**
 * Typed API client for the SILOS FastAPI backend. Falls back to
 * in-memory fixtures when the backend is unreachable so the UI
 * always renders something coherent.
 */

import type {
  AuditEntry, CandidatePair, ComplianceReadiness, JobSummary,
  ProjectOverview, PromotionCounts, SiloAsset, SiloSummary,
} from "./types";
export type { SiloAsset, SiloSummary };
import { DEMO_OVERVIEW, DEMO_PAIRS, DEMO_AUDIT, DEMO_SILOS, DEMO_JOBS } from "./fixtures";

/**
 * Base URL for API calls.
 *
 * v0.6.2 — this defaulted to `/api`, but the FastAPI backend serves
 * every route at the **root** (`/overview`, `/silos`, `/pairs`, …);
 * there is no `/api` prefix anywhere in `backend/app.py`. Every call
 * therefore 404'd, `tryFetch` swallowed the error, and the UI silently
 * rendered demo fixtures forever. The product looked connected and
 * was not — which is precisely the failure mode the demo-data banner
 * exists to prevent, undermined from the other end.
 *
 * The default is now same-origin (empty string): `silos.launcher`
 * serves the API and the built UI from one port, so no prefix is
 * needed. Set `NEXT_PUBLIC_SILOS_API_URL` only when running
 * `npm run dev` against a backend on another port, e.g.
 * `http://127.0.0.1:8000`.
 */
const BACKEND_BASE =
  (typeof process !== "undefined" && process.env.NEXT_PUBLIC_SILOS_API_URL) || "";

async function tryFetch<T>(path: string, fallback: T): Promise<T> {
  try {
    const r = await fetch(`${BACKEND_BASE}${path}`, { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return (await r.json()) as T;
  } catch {
    return fallback;
  }
}

export async function getOverview(): Promise<ProjectOverview> {
  return tryFetch<ProjectOverview>("/overview", DEMO_OVERVIEW);
}

export async function getSilos(): Promise<SiloSummary[]> {
  return tryFetch<SiloSummary[]>("/silos", DEMO_SILOS);
}

export async function getPairs(opts?: {
  promotion?: string;
  search?: string;
  offset?: number;
  limit?: number;
}): Promise<{ items: CandidatePair[]; total: number; offset: number; limit: number }> {
  const params = new URLSearchParams();
  if (opts?.promotion && opts.promotion !== "__all__") params.set("promotion", opts.promotion);
  if (opts?.search) params.set("search", opts.search);
  if (opts?.offset) params.set("offset", String(opts.offset));
  if (opts?.limit) params.set("limit", String(opts.limit));
  const qs = params.toString();
  const url = `/pairs${qs ? `?${qs}` : ""}`;
  // Back-compat: when /pairs is paged, fall back to the demo fixture
  // so the empty-state UI keeps working without a running backend.
  return tryFetch<{ items: CandidatePair[]; total: number; offset: number; limit: number }>(
    url,
    { items: DEMO_PAIRS, total: DEMO_PAIRS.length, offset: 0, limit: DEMO_PAIRS.length },
  );
}

export async function getAuditLog(): Promise<AuditEntry[]> {
  return tryFetch<AuditEntry[]>("/audit", DEMO_AUDIT);
}

export async function getJobs(): Promise<JobSummary[]> {
  return tryFetch<JobSummary[]>("/jobs", DEMO_JOBS);
}

export async function getCompliance(): Promise<ComplianceReadiness> {
  return tryFetch<ComplianceReadiness>("/compliance", DEMO_OVERVIEW.compliance);
}

export async function startWeave(): Promise<JobSummary> {
  try {
    const r = await fetch(`${BACKEND_BASE}/jobs/weave`, { method: "POST" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return (await r.json()) as JobSummary;
  } catch {
    return {
      id: "demo-job",
      status: "queued",
      started_at: new Date().toISOString(),
    };
  }
}

export async function registerSilo(name: string, uri: string): Promise<unknown> {
  const r = await fetch(`${BACKEND_BASE}/silos`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, uri }),
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ message: `HTTP ${r.status}` }));
    throw new Error(err.message ?? `HTTP ${r.status}`);
  }
  return r.json();
}

export async function deleteSilo(name: string): Promise<void> {
  const r = await fetch(`${BACKEND_BASE}/silos/${encodeURIComponent(name)}`, {
    method: "DELETE",
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
}

export async function getArtifacts(): Promise<Array<{ name: string; size: number }>> {
  return tryFetch<Array<{ name: string; size: number }>>("/artifacts", []);
}

export async function downloadArtifact(name: string): Promise<void> {
  const token = typeof window !== "undefined" ? window.localStorage.getItem("silos_token") : null;
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  const r = await fetch(`${BACKEND_BASE}/artifacts/${encodeURIComponent(name)}`, { headers });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const blob = await r.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export async function downloadComplianceDoc(kind: "dpia" | "dpa"): Promise<void> {
  const token = typeof window !== "undefined" ? window.localStorage.getItem("silos_token") : null;
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  const filename = kind === "dpia" ? "DPIA.md" : "DPA.md";
  const r = await fetch(`${BACKEND_BASE}/compliance/${filename}`, { headers });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const blob = await r.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export async function submitReview(pairKey: string, decision: "accept" | "reject" | "unsure",
                                    rationale = ""): Promise<void> {
  const token = typeof window !== "undefined" ? window.localStorage.getItem("silos_token") : null;
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const r = await fetch(`${BACKEND_BASE}/review`, {
    method: "POST", headers,
    body: JSON.stringify({ pair_key: pairKey, decision, rationale }),
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ message: `HTTP ${r.status}` }));
    throw new Error(err.message ?? `HTTP ${r.status}`);
  }
}

export async function saveIntake(frameworkYaml: string): Promise<void> {
  const token = typeof window !== "undefined" ? window.localStorage.getItem("silos_token") : null;
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const r = await fetch(`${BACKEND_BASE}/intake/save`, {
    method: "POST", headers,
    body: JSON.stringify({ framework_yaml: frameworkYaml }),
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ message: `HTTP ${r.status}` }));
    throw new Error(err.message ?? `HTTP ${r.status}`);
  }
}

export function aggregateByPromotion(pairs: CandidatePair[]): PromotionCounts {
  const out: PromotionCounts = { MATCH: 0, CANDIDATE_LIKELY: 0, NO: 0, EXCLUDED: 0, REDUCED: 0 };
  for (const p of pairs) out[p.promotion] = (out[p.promotion] || 0) + 1;
  return out;
}

export function uniqueSilosFromPairs(pairs: CandidatePair[]): string[] {
  const set = new Set<string>();
  for (const p of pairs) { set.add(p.left.silo); set.add(p.right.silo); }
  return [...set].sort();
}

export function uniqueColumnsFromPairs(pairs: CandidatePair[]): string[] {
  const set = new Set<string>();
  for (const p of pairs) {
    set.add(`${p.left.silo}.${p.left.asset}.${p.left.column}`);
    set.add(`${p.right.silo}.${p.right.asset}.${p.right.column}`);
  }
  return [...set].sort();
}