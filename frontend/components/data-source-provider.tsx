"use client";

/**
 * Data-source provider — makes SILOS' silent demo fallback honest.
 *
 * `lib/api.ts` deliberately swallows transport errors and hands back hard-coded
 * fixtures (`tryFetch(path, FALLBACK)`). That keeps the UI renderable, but it
 * also means a compliance officer can be looking at invented numbers with no
 * indication whatsoever. Unacceptable for this product.
 *
 * `lib/api.ts` is owned by another team, so we do not touch it. Instead this
 * provider performs its OWN probe against the same base URL and publishes the
 * result as app-wide state:
 *
 *   connected — the backend answered with a payload matching the overview contract
 *   demo      — the backend is unreachable; everything on screen is a fixture
 *   error     — the backend answered but is unhealthy (non-2xx / bad payload)
 *   loading   — probe in flight
 *
 * The probe validates the *shape* of the payload, not just the status code,
 * because a static export served from the same origin can answer `/api/*`
 * with HTML.
 */

import * as React from "react";

export type DataSourceStatus = "loading" | "connected" | "demo" | "error";

export interface DataSourceSnapshot {
  status: DataSourceStatus;
  /** Base URL SILOS talks to, resolved the same way `lib/api.ts` does. */
  baseUrl: string;
  checkedAt: number | null;
  latencyMs: number | null;
  /** Human-readable reason, shown verbatim in the banner. */
  detail: string | null;
}

export interface DataSourceContextValue extends DataSourceSnapshot {
  /** True when displayed numbers may be fixtures rather than real data. */
  unverified: boolean;
  checking: boolean;
  recheck: () => void;
}

const BASE_URL =
  (typeof process !== "undefined" && process.env.NEXT_PUBLIC_SILOS_API_URL) ||
  "/api";

const PROBE_TIMEOUT_MS = 6000;
const POLL_INTERVAL_MS = 45_000;

const initial: DataSourceSnapshot = {
  status: "loading",
  baseUrl: BASE_URL,
  checkedAt: null,
  latencyMs: null,
  detail: null,
};

/**
 * Safe default so a component rendered outside the provider (e.g. a future
 * isolated story) still behaves sensibly instead of throwing.
 */
const DataSourceContext = React.createContext<DataSourceContextValue>({
  ...initial,
  unverified: true,
  checking: false,
  recheck: () => {},
});

type ProbeResult = Pick<DataSourceSnapshot, "status" | "detail" | "latencyMs">;

async function probe(baseUrl: string): Promise<ProbeResult> {
  const started = typeof performance !== "undefined" ? performance.now() : 0;
  const elapsed = () =>
    typeof performance !== "undefined"
      ? Math.round(performance.now() - started)
      : null;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), PROBE_TIMEOUT_MS);

  try {
    const r = await fetch(`${baseUrl}/overview`, {
      cache: "no-store",
      signal: controller.signal,
    });
    const latencyMs = elapsed();

    if (!r.ok) {
      return {
        status: "error",
        detail: `backend answered HTTP ${r.status} on /overview`,
        latencyMs,
      };
    }

    const contentType = r.headers.get("content-type") ?? "";
    if (!contentType.includes("json")) {
      return {
        status: "demo",
        detail: `${baseUrl}/overview did not return JSON — no backend is serving the API`,
        latencyMs,
      };
    }

    const body: unknown = await r.json();
    if (!isOverviewShaped(body)) {
      return {
        status: "demo",
        detail: `${baseUrl}/overview returned a payload that does not match the SILOS overview contract`,
        latencyMs,
      };
    }

    return { status: "connected", detail: null, latencyMs };
  } catch (e) {
    return {
      status: "demo",
      detail:
        e instanceof Error
          ? `${e.name === "AbortError" ? "request timed out" : e.message} — backend unreachable at ${baseUrl}`
          : `backend unreachable at ${baseUrl}`,
      latencyMs: elapsed(),
    };
  } finally {
    clearTimeout(timer);
  }
}

/** Structural check against `ProjectOverview` without importing the type at runtime. */
function isOverviewShaped(body: unknown): boolean {
  if (!body || typeof body !== "object") return false;
  const b = body as Record<string, unknown>;
  return (
    typeof b.name === "string" &&
    typeof b.total_columns === "number" &&
    Array.isArray(b.silos) &&
    !!b.promotion_counts &&
    typeof b.promotion_counts === "object"
  );
}

export function DataSourceProvider({ children }: { children: React.ReactNode }) {
  const [snapshot, setSnapshot] = React.useState<DataSourceSnapshot>(initial);
  // Starts as true: the very first probe runs on mount, and `status` is
  // "loading" for the same window. Background polls deliberately do NOT set
  // this — re-probing every 45s must not make the UI flicker.
  const [checking, setChecking] = React.useState(true);

  /**
   * Commits a probe result. The setState calls sit inside the `.then()`
   * continuation on purpose: they must not run synchronously inside the mount
   * effect, which would cascade an extra render pass on every page load.
   */
  const probeNow = React.useCallback(() => {
    probe(BASE_URL).then((result) => {
      setSnapshot((prev) => ({ ...prev, ...result, checkedAt: Date.now() }));
      setChecking(false);
    });
  }, []);

  React.useEffect(() => {
    probeNow();

    const interval = setInterval(probeNow, POLL_INTERVAL_MS);

    // The operator may have just started the backend in another terminal.
    window.addEventListener("focus", probeNow);
    window.addEventListener("online", probeNow);
    return () => {
      clearInterval(interval);
      window.removeEventListener("focus", probeNow);
      window.removeEventListener("online", probeNow);
    };
  }, [probeNow]);

  const value = React.useMemo<DataSourceContextValue>(
    () => ({
      ...snapshot,
      unverified: snapshot.status === "demo" || snapshot.status === "error",
      checking,
      recheck: () => {
        setChecking(true);
        probeNow();
      },
    }),
    [snapshot, checking, probeNow],
  );

  return <DataSourceContext.Provider value={value}>{children}</DataSourceContext.Provider>;
}

export function useDataSource(): DataSourceContextValue {
  return React.useContext(DataSourceContext);
}