/**
 * Typed API client for the MESH_SILOS FastAPI backend. Falls back to
 * in-memory fixtures when the backend is unreachable so the UI
 * always renders something coherent.
 */

import type {
  AuditEntry, CandidatePair, ComplianceReadiness, Direction, JobSummary, Page,
  ProjectOverview, Promotion, PromotionCounts, RelationshipGraph, SiloAsset,
  SiloSummary,
} from "./types";
export type { SiloAsset, SiloSummary, Page };
import {
  DEMO_OVERVIEW, DEMO_PAIRS, DEMO_AUDIT, DEMO_MESH_SILOS, DEMO_JOBS, demoSiloAssets,
} from "./fixtures";
import { authHeaders, endSession, readToken, AuthError } from "./auth";

/**
 * Base URL for API calls.
 *
 * v0.6.2 changed this away from `/api` because the backend served
 * every route at the root, so every call 404'd and the UI silently
 * rendered demo fixtures forever.
 *
 * v0.6.5 restores `/api`, for a second and decisive reason: the API
 * and the frontend pages collided on four exact paths — `/silos`,
 * `/audit`, `/compliance` and `/artifacts` were each both a JSON
 * endpoint and an HTML page. The API routes register before the
 * static mount and Starlette matches in order, so those four product
 * pages returned 401 and did not exist at all. The business API moved
 * under `/api` to end the collision class. The monitoring contract
 * (`/healthz`, `/metrics`, `/version`, `/air-gap`) deliberately stays
 * at the root, because Prometheus and a load balancer must not have to
 * know about a prefix.
 *
 * Override with `NEXT_PUBLIC_MESH_API_URL` when the API lives on a
 * different host, e.g. `http://127.0.0.1:8000/api`.
 */
const BACKEND_BASE =
  (typeof process !== "undefined" && process.env.NEXT_PUBLIC_MESH_API_URL) || "/api";

/**
 * A 401 while holding a token means the backend has rejected that token:
 * expired, revoked by a logout elsewhere, or the account was disabled. Leaving
 * it in `localStorage` would strand the operator on a session that can never
 * succeed, so it is cleared and they are returned to the login screen.
 *
 * The `readToken()` re-check matters: after `endSession` the token is gone, and
 * a redirect must never fire for a request that simply had no credentials.
 */
function noteUnauthorized(): void {
  if (!readToken()) return;
  endSession("expired");
}

/**
 * Pull a human-readable message out of a MESH_SILOS error body. Three shapes exist:
 * `{"code","message","details"}` from `MeshSilosError`, `{"detail": {...}}` from
 * FastAPI's `HTTPException`, and `{"detail": [...]}` from Pydantic validation.
 */
function extractMessage(payload: unknown): string | null {
  if (!payload || typeof payload !== "object") return null;
  const body = payload as Record<string, unknown>;
  if (typeof body.message === "string") return body.message;

  const detail = body.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const first = detail.find(
      (item) => item && typeof item === "object" && typeof (item as { msg?: unknown }).msg === "string",
    );
    return first ? String((first as { msg: string }).msg) : null;
  }
  if (detail && typeof detail === "object") {
    const nested = (detail as Record<string, unknown>).message;
    if (typeof nested === "string") return nested;
  }
  return null;
}

/**
 * Exchange credentials for a bearer token.
 *
 * Resolved against `BACKEND_BASE` rather than a hard-coded `/api/auth/token`
 * so the auth endpoint can never drift away from the base URL every other call
 * in this file uses (`NEXT_PUBLIC_MESH_API_URL` moves both together).
 *
 * Rejects — never falls back to a fixture. A login screen that "succeeded"
 * against invented data would be the worst possible outcome here.
 */
export async function login(
  username: string,
  password: string,
): Promise<{ access_token: string; expires_in: number }> {
  let r: Response;
  try {
    r = await fetch(`${BACKEND_BASE}/auth/token`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
  } catch {
    throw new AuthError(
      "Could not reach the MESH_SILOS backend. Check that it is running and reachable.",
      0,
    );
  }

  if (!r.ok) {
    const payload = await r.json().catch(() => null);
    const detail = extractMessage(payload);
    if (r.status === 401) {
      // Deliberately not the backend's wording: the same message is used for an
      // unknown user and a wrong password, and that must stay indistinguishable.
      throw new AuthError("Incorrect username or password.", 401);
    }
    throw new AuthError(
      detail ?? `The backend answered HTTP ${r.status}.`,
      r.status,
    );
  }

  const body = (await r.json()) as { access_token?: unknown; expires_in?: unknown };
  if (typeof body.access_token !== "string" || !body.access_token) {
    throw new AuthError("The backend returned no access token.", r.status);
  }
  return {
    access_token: body.access_token,
    expires_in: typeof body.expires_in === "number" ? body.expires_in : 3600,
  };
}

/**
 * Revoke the current token server-side. Throws on failure; callers MUST still
 * end the local session regardless — see `components/sign-out-button.tsx`.
 */
export async function logout(): Promise<void> {
  const r = await fetch(`${BACKEND_BASE}/auth/logout`, {
    method: "POST",
    headers: authHeaders(),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
}

/**
 * Read an endpoint, and FAIL when it fails.
 *
 * This is the counterpart to {@link tryFetch}, and the reason it exists is a
 * honesty defect rather than a preference. `tryFetch` never rejects: it hands
 * back a fixture, so a caller can never tell a real read from a substituted
 * one. That is the right default for a screen that wants to keep rendering, and
 * the wrong one for a screen whose *copy* asserts what the data means — "the
 * read mirror is empty" is a statement about a read that never happened.
 *
 * So: `tryFetch` where the fixture is a legitimate fallback, `fetchOrThrow`
 * where the page has to be able to say it failed. `useResource` turns the
 * rejection into `error`, which is then reachable instead of dead.
 */
async function fetchOrThrow<T>(path: string): Promise<T> {
  const r = await fetch(`${BACKEND_BASE}${path}`, {
    cache: "no-store",
    headers: authHeaders(),
  });
  if (r.status === 401) noteUnauthorized();
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return (await r.json()) as T;
}

async function tryFetch<T>(path: string, fallback: T): Promise<T> {
  try {
    return await fetchOrThrow<T>(path);
  } catch {
    return fallback;
  }
}

/**
 * Per-route health — the contract `mesh_silos/backend/app.py` publishes at
 * `GET /api/health/routes`:
 *
 *     {"ok": bool, "checked": int, "unhealthy": int,
 *      "routes": [{"path": str, "ok": bool, "detail": str}, ...]}
 *
 * It replaces the single `/overview` probe that used to decide whether every
 * screen in the app was "verified": that flag was true of one endpoint and
 * stood in for the other nine.
 *
 * Returns `null` — never a fixture — when the report itself cannot be read.
 * A substituted report here would be the most dangerous kind of fixture in the
 * app: an empty one reads as "nothing is wrong".
 */
export interface RouteHealthEntry {
  path: string;
  ok: boolean;
  /** One actionable line from the server, quoted verbatim downstream. */
  detail: string;
}

export interface RouteHealthReport {
  ok: boolean;
  checked: number;
  unhealthy: number;
  routes: RouteHealthEntry[];
}

export async function getRouteHealth(): Promise<RouteHealthReport | null> {
  try {
    return await fetchOrThrow<RouteHealthReport>("/health/routes");
  } catch {
    return null;
  }
}

export async function getOverview(): Promise<ProjectOverview> {
  return tryFetch<ProjectOverview>("/overview", DEMO_OVERVIEW);
}

/**
 * Registered silos, as a page of **summaries**.
 *
 * This used to return the whole catalogue inline — every column of every table
 * of every silo — which at 3 000 tables was a 1 044 KB response. The dashboard
 * that reads it shows a count, so it parsed a megabyte of JSON to render two
 * numbers. The catalogue is `getSiloAssets`.
 */
export async function getSilos(): Promise<Page<SiloSummary>> {
  return tryFetch<Page<SiloSummary>>("/silos", DEMO_MESH_SILOS);
}

/**
 * One page of a silo's asset catalogue.
 *
 * Server-side paging and filtering on purpose: this list is the one whose size
 * is a function of the customer's warehouse, so it must never be downloaded
 * whole. `q` matches the asset's qualified name, which is what makes paging
 * usable — a reader looking for one table types it instead of paging to it.
 */
export async function getSiloAssets(
  name: string,
  { limit = 50, offset = 0, q = "" }: { limit?: number; offset?: number; q?: string } = {},
): Promise<Page<SiloAsset>> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (q.trim()) params.set("q", q.trim());
  return tryFetch<Page<SiloAsset>>(
    `/silos/${encodeURIComponent(name)}/assets?${params.toString()}`,
    demoSiloAssets(name, { limit, offset, q }),
  );
}

/**
 * One page of candidate pairs, with the facets needed to read it honestly.
 *
 * `facets` are computed server-side over the set narrowed only by `search` —
 * not by `promotion` or `silo` — so a chip can show what is available *behind*
 * the current filter. That is the whole point of a facet: a count that drops to
 * zero the moment you select it tells you nothing.
 *
 * `total` is the count after every filter (drives the pager); `matched` is the
 * count after `search` alone (drives "showing 20 of 361").
 */
export type PagedPairs = {
  items: CandidatePair[];
  total: number;
  matched: number;
  offset: number;
  limit: number;
  facets: {
    promotion: Partial<Record<Promotion, number>>;
    silo: Record<string, number>;
  };
};

export async function getPairs(opts?: {
  /**
   * One promotion, or several.
   *
   * A single value stays a single value on the wire. An array is joined with
   * commas because the endpoint reads a comma-separated set — the review
   * queue's unit of work is "everything still needing a human", which is three
   * promotions, and asking for them one at a time would put the caller back to
   * concatenating pages by hand.
   */
  promotion?: Promotion | "__all__" | (Promotion | "__all__")[];
  silo?: string;
  search?: string;
  offset?: number;
  limit?: number;
}): Promise<PagedPairs> {
  const params = new URLSearchParams();
  const promotions = (
    Array.isArray(opts?.promotion)
      ? opts.promotion
      : opts?.promotion
        ? [opts.promotion]
        : []
  ).filter((p) => p !== "__all__");
  if (promotions.length) params.set("promotion", promotions.join(","));
  if (opts?.silo && opts.silo !== "__all__") params.set("silo", opts.silo);
  if (opts?.search) params.set("search", opts.search);
  if (opts?.offset) params.set("offset", String(opts.offset));
  if (opts?.limit) params.set("limit", String(opts.limit));
  const qs = params.toString();
  const url = `/pairs${qs ? `?${qs}` : ""}`;
  // Back-compat: when /pairs is paged, fall back to the demo fixture
  // so the empty-state UI keeps working without a running backend.
  return tryFetch<PagedPairs>(url, {
    items: DEMO_PAIRS,
    total: DEMO_PAIRS.length,
    matched: DEMO_PAIRS.length,
    offset: 0,
    limit: DEMO_PAIRS.length,
    facets: {
      // Spread rather than passed through: `PromotionCounts` is a closed
      // interface and the facet map is an open `Partial<Record<...>>`, so the
      // two are structurally close and nominally different.
      promotion: { ...aggregateByPromotion(DEMO_PAIRS) },
      silo: Object.fromEntries(uniqueSilosFromPairs(DEMO_PAIRS).map((s) => [s, 0])),
    },
  });
}

/**
 * The table-level relationship graph, as `GET /api/graph` returns it.
 *
 * **No fixture fallback, deliberately.** Every other read in this file falls
 * back to an in-memory demo so a screen still renders with the backend down; a
 * graph is different, because the whole value of this endpoint is the claim
 * "these specific tables link these specific silos". Inventing that claim is
 * exactly the failure `tests/integration/test_backend_e2e.py::
 * TestNoFixtureLeakage` exists to prevent, and a bridge table that does not
 * exist is worse than an empty panel. So an unreachable backend resolves to
 * `null` and the caller says so.
 */
export async function getRelationshipGraph(opts?: {
  /** Largest edge list to accept. Nodes and bridges are always complete. */
  maxEdges?: number;
}): Promise<RelationshipGraph | null> {
  const params = new URLSearchParams();
  if (opts?.maxEdges !== undefined) params.set("max_edges", String(opts.maxEdges));
  const qs = params.toString();
  try {
    const r = await fetch(`${BACKEND_BASE}/graph${qs ? `?${qs}` : ""}`, {
      cache: "no-store",
      headers: authHeaders(),
    });
    if (r.status === 401) {
      noteUnauthorized();
      return null;
    }
    if (!r.ok) return null;
    return (await r.json()) as RelationshipGraph;
  } catch {
    return null;
  }
}

/**
 * One page of the audit log, exactly as `/api/audit` returns it.
 *
 * The endpoint is paged: it answers `{items, total, offset, limit}` plus the
 * chain-custody fields (`durable`, `path`, `anchored`, `mirror_cap`,
 * `evicted_from_mirror`). It used to be typed here as a bare `AuditEntry[]`,
 * so every caller did `entries.filter(...)` / `.slice(...)` on an object and
 * threw `TypeError: entries.filter is not a function` — which left the Audit
 * screen blank and the topbar's audit drawer silently empty, with the real
 * error only in the browser console.
 */
export type AuditPage = {
  items: AuditEntry[];
  total: number;
  offset: number;
  limit: number;
  /** Which end of the retained window these items came from. */
  order?: "oldest" | "newest";
  scope?: string;
  durable?: number;
  path?: string;
  anchored?: boolean;
  mirror_cap?: number;
  evicted_from_mirror?: number;
};

export async function getAuditLog(opts?: {
  offset?: number;
  limit?: number;
  kind?: string;
  /**
   * Defaults to `"oldest"` on the wire, so omitting it keeps the previous
   * behaviour. The audit screen asks for `"newest"`: the mirror evicts from
   * the front, so the default order hands back the oldest surviving events and
   * the entry an operator just signed is on the last page.
   */
  order?: "oldest" | "newest";
}): Promise<AuditPage> {
  const qs = auditQuery(opts);
  return tryFetch<AuditPage>(`/audit${qs ? `?${qs}` : ""}`, {
    items: DEMO_AUDIT,
    total: DEMO_AUDIT.length,
    offset: 0,
    limit: DEMO_AUDIT.length,
    order: "oldest",
  });
}

function auditQuery(opts?: {
  offset?: number;
  limit?: number;
  kind?: string;
  order?: "oldest" | "newest";
}): string {
  const params = new URLSearchParams();
  if (opts?.kind) params.set("kind", opts.kind);
  if (opts?.offset) params.set("offset", String(opts.offset));
  if (opts?.limit) params.set("limit", String(opts.limit));
  if (opts?.order) params.set("order", opts.order);
  return params.toString();
}

/**
 * The same read, but it throws instead of substituting `DEMO_AUDIT`.
 *
 * `/audit` is the custody screen. It says the mirror is empty, it counts how
 * many entries on the page are signed, and it prints the newest entry's
 * timestamp. All three are assertions about a read that happened. With
 * `getAuditLog` they were computed from a fixture instead — nine demo entries,
 * every one of them `durable: true`, stamped at the moment the fixture was
 * built — so a dead endpoint produced a confident green "9 / 9 signed" for the
 * person whose entire job is custody. This variant makes the failure
 * reachable; `audit/page.tsx` branches on it.
 */
export async function getAuditLogVerified(opts?: {
  offset?: number;
  limit?: number;
  kind?: string;
  order?: "oldest" | "newest";
}): Promise<AuditPage> {
  const qs = auditQuery(opts);
  return fetchOrThrow<AuditPage>(`/audit${qs ? `?${qs}` : ""}`);
}

export async function getJobs(): Promise<JobSummary[]> {
  return tryFetch<JobSummary[]>("/jobs", DEMO_JOBS);
}

export async function getCompliance(): Promise<ComplianceReadiness> {
  return tryFetch<ComplianceReadiness>("/compliance", DEMO_OVERVIEW.compliance);
}

/**
 * Compliance readiness, throwing on failure.
 *
 * `/audit` uses this because it renders a custody *verdict* from it — "Valid,
 * anchored", "N signed entries, pinned to your public key". A verdict is the
 * strongest claim the interface makes, so it cannot be printed from a fallback.
 */
export async function getComplianceVerified(): Promise<ComplianceReadiness> {
  return fetchOrThrow<ComplianceReadiness>("/compliance");
}

/**
 * The air-gap state, or `null` when it could not be measured.
 *
 * Deliberately NOT `tryFetch`. That helper falls back to
 * `DEMO_OVERVIEW.compliance`, whose `air_gap_enforced` is `true` — so
 * reading the air-gap claim from it means a backend that is unreachable,
 * unauthenticated or erroring renders as *enforced*. A fallback exists so
 * a demo looks like a product; it must not be the source of a compliance
 * signal.
 *
 * `null` is the honest third state and callers must render it. There is
 * no "assume the control holds" branch here.
 */
export async function getAirGapState(): Promise<boolean | null> {
  try {
    const r = await fetch(`${BACKEND_BASE}/compliance`, { headers: authHeaders() });
    if (r.status === 401) {
      endSession();
      return null;
    }
    if (!r.ok) return null;
    const body = (await r.json()) as { air_gap_enforced?: unknown };
    return typeof body.air_gap_enforced === "boolean" ? body.air_gap_enforced : null;
  } catch {
    return null;
  }
}

/**
 * Ask the backend to start a weave.
 *
 * Deliberately NOT `tryFetch`. A fallback here is worse than no fallback:
 * it made the topbar announce "Weave started — Job demo-job is queued" when
 * the backend was unreachable — a fabricated success for a job that does not
 * exist. Starting a run is a mutation, and a mutation that did not happen
 * must reject so the caller can say so.
 */
export async function startWeave(): Promise<JobSummary> {
  let r: Response;
  try {
    r = await fetch(`${BACKEND_BASE}/jobs/weave`, {
      method: "POST",
      headers: authHeaders(),
    });
  } catch {
    throw new Error("Could not reach the MESH_SILOS backend. Nothing was started.");
  }
  if (r.status === 401) {
    noteUnauthorized();
    throw new Error("Your session is no longer valid. Sign in and try again.");
  }
  if (!r.ok) {
    const payload = await r.json().catch(() => null);
    throw new Error(
      extractMessage(payload) ?? `The backend answered HTTP ${r.status}. Nothing was started.`,
    );
  }
  return (await r.json()) as JobSummary;
}

export async function registerSilo(name: string, uri: string): Promise<unknown> {
  const r = await fetch(`${BACKEND_BASE}/silos`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ name, uri }),
  });
  if (r.status === 401) noteUnauthorized();
  if (!r.ok) {
    const err = await r.json().catch(() => ({ message: `HTTP ${r.status}` }));
    throw new Error(err.message ?? `HTTP ${r.status}`);
  }
  return r.json();
}

export async function deleteSilo(name: string): Promise<void> {
  const r = await fetch(`${BACKEND_BASE}/silos/${encodeURIComponent(name)}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  if (r.status === 401) noteUnauthorized();
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
}

export async function getArtifacts(): Promise<Array<{ name: string; size: number }>> {
  return tryFetch<Array<{ name: string; size: number }>>("/artifacts", []);
}

export async function downloadArtifact(name: string): Promise<void> {
  const r = await fetch(`${BACKEND_BASE}/artifacts/${encodeURIComponent(name)}`, {
    headers: authHeaders(),
  });
  if (r.status === 401) noteUnauthorized();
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
  const filename = kind === "dpia" ? "DPIA.md" : "DPA.md";
  const r = await fetch(`${BACKEND_BASE}/compliance/${filename}`, {
    headers: authHeaders(),
  });
  if (r.status === 401) noteUnauthorized();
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
  const r = await fetch(`${BACKEND_BASE}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ pair_key: pairKey, decision, rationale }),
  });
  if (r.status === 401) noteUnauthorized();
  if (!r.ok) {
    const err = await r.json().catch(() => ({ message: `HTTP ${r.status}` }));
    throw new Error(err.message ?? `HTTP ${r.status}`);
  }
}

/**
 * Set the cardinality of a promoted pair by hand.
 *
 * The inferred direction is only as good as the profiler's sample; a steward
 * often knows better. Recorded in the signed audit chain with the reviewer's
 * identity, exactly like a review decision — the override is a governed act,
 * not a preference — and the backend role-gates it to steward/reviewer.
 */
export async function setPairDirection(
  pairKey: string,
  direction: Direction,
  rationale = "",
): Promise<void> {
  const r = await fetch(`${BACKEND_BASE}/pairs/direction`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ pair_key: pairKey, direction, rationale }),
  });
  if (r.status === 401) noteUnauthorized();
  if (!r.ok) {
    const err = await r.json().catch(() => ({ message: `HTTP ${r.status}` }));
    throw new Error(err.message ?? `HTTP ${r.status}`);
  }
}

export async function saveIntake(frameworkYaml: string): Promise<void> {
  const r = await fetch(`${BACKEND_BASE}/intake/save`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ framework_yaml: frameworkYaml }),
  });
  if (r.status === 401) noteUnauthorized();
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