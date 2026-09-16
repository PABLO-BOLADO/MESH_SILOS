/**
 * Typed API client for the SILOS FastAPI backend. Falls back to
 * in-memory fixtures when the backend is unreachable so the UI
 * always renders something coherent.
 */

import type {
  AuditEntry, CandidatePair, ComplianceReadiness, JobSummary,
  ProjectOverview, PromotionCounts, SiloAsset, SiloSummary,
} from "./types";
import { DEMO_OVERVIEW, DEMO_PAIRS, DEMO_AUDIT, DEMO_SILOS, DEMO_JOBS } from "./fixtures";

const BACKEND_BASE = (typeof process !== "undefined" && process.env.NEXT_PUBLIC_SILOS_API_URL) || "/api";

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

export async function getPairs(): Promise<CandidatePair[]> {
  return tryFetch<CandidatePair[]>("/pairs", DEMO_PAIRS);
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