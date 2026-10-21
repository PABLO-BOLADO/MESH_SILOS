/**
 * Reads that reject instead of substituting a fixture.
 *
 * `lib/api.ts` already has both shapes — `tryFetch`, which hands back an
 * in-memory fixture when a read fails, and `fetchOrThrow`, which rejects — and
 * `lib/api.ts` belongs to another band, so the throwing reads a screen needs
 * live here rather than there.
 *
 * WHY A SCREEN NEEDS ONE
 * ----------------------
 * `tryFetch` returns a fixture and no provenance, so the caller cannot tell a
 * real read from a substituted one. That is the right default for a screen
 * that only wants to keep rendering, and the wrong one for a screen whose copy
 * asserts what the data means: "the run succeeded", painted green, and "1,204
 * pairs" are statements about a measurement, and a fixture cannot carry one.
 * `/audit` already took this route with `getAuditLogVerified`; this file is
 * the same move for the reads that still degrade.
 *
 * TWO RULES ARE COPIED, ON PURPOSE
 * -------------------------------
 * A second copy of a rule is a second place to get it wrong, but a rule that
 * lives in one file only is a rule the other file cannot follow:
 *
 *   - the base URL is resolved the same way, so a deployment that moves the
 *     API with `NEXT_PUBLIC_MESH_API_URL` moves both together;
 *   - a 401 clears the rejected session, because a dead token left in
 *     `localStorage` strands the operator on a session that can never succeed.
 */

import { authHeaders, endSession, readToken } from "./auth";
import type { JobSummary } from "./types";
import type { PagedPairs, PairQuery } from "./api";

const BACKEND_BASE =
  (typeof process !== "undefined" && process.env.NEXT_PUBLIC_MESH_API_URL) || "/api";

/**
 * One read, and a rejection that names the endpoint it failed on.
 *
 * The message is the point: the screen that renders it has to be able to say
 * WHICH read failed, because "could not load this view" is not an answer an
 * operator can act on.
 */
export async function fetchVerified<T>(path: string): Promise<T> {
  let r: Response;
  try {
    r = await fetch(`${BACKEND_BASE}${path}`, {
      cache: "no-store",
      headers: authHeaders(),
    });
  } catch {
    throw new Error(`Could not reach the MESH_SILOS backend at ${BACKEND_BASE}${path}.`);
  }
  if (r.status === 401) {
    // The same rule as `lib/api.ts`: a rejected token must not stay in
    // `localStorage`, and no redirect may fire for a request that simply had
    // no credentials.
    if (readToken()) endSession("expired");
    throw new Error(
      `The backend answered HTTP 401 for ${path}. The session is no longer valid.`,
    );
  }
  if (!r.ok) throw new Error(`The backend answered HTTP ${r.status} for ${path}.`);
  return (await r.json()) as T;
}

/**
 * The run history, or a rejection. `GET /api/jobs`.
 *
 * Used by the screens that state whether a run succeeded. A run that was never
 * read must not look like a run that succeeded.
 */
export async function getJobsVerified(): Promise<JobSummary[]> {
  return fetchVerified<JobSummary[]>("/jobs");
}

/**
 * The artefact list, or a rejection. `GET /api/artifacts`.
 *
 * The endpoint publishes names and sizes and nothing else, so nothing here
 * claims a signature, a checksum or a release state.
 */
export interface ArtifactEntry {
  name: string;
  size: number;
  /** The group the artefact belongs to, for the ones in a directory. */
  group?: string;
}

/**
 * What the run produced, **and what it did not**.
 *
 * The endpoint answers with an envelope, not a flat array:
 * `{"items": [...], "produced_groups": [...], "missing_groups": [...]}`. The
 * two group lists are what let a screen say "this project produced no
 * translation tables" — a different claim from "there is nothing to see".
 */
export interface ArtifactListing {
  items: ArtifactEntry[];
  produced_groups: string[];
  missing_groups: string[];
}

export async function getArtifactsVerified(): Promise<ArtifactListing> {
  return fetchVerified<ArtifactListing>("/artifacts");
}

/**
 * One page of candidate pairs, or a rejection. `GET /api/pairs`.
 *
 * The query is written out here rather than imported because `lib/api.ts`
 * keeps `getPairs`' query builder private. The two must stay in step: if the
 * endpoint's filters change, change both. `PairQuery` is the shared type, so
 * a caller cannot ask for a filter the endpoint does not know.
 */
export async function getPairsVerified(opts?: PairQuery): Promise<PagedPairs> {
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
  return fetchVerified<PagedPairs>(`/pairs${qs ? `?${qs}` : ""}`);
}
