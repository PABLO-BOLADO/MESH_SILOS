"use client";

/**
 * Data-source provider — makes MESH_SILOS' silent demo fallback honest.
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
 *   connected       — the backend answered with a payload matching the overview contract
 *   demo            — the backend is unreachable; everything on screen is a fixture
 *   unauthenticated — the backend answered 401: not signed in (or the token died)
 *   error           — the backend answered but is unhealthy (non-2xx / bad payload)
 *   loading         — probe in flight
 *
 * The probe validates the *shape* of the payload, not just the status code,
 * because a static export served from the same origin can answer `/api/*`
 * with HTML.
 *
 * `unauthenticated` exists because "backend unhealthy" is the wrong thing to
 * tell an operator who simply has not signed in yet: it sends them to debug a
 * server that is working perfectly. The two states look identical on the wire
 * until you read the status code.
 */

import * as React from "react";
import { authHeaders, endSession, readToken } from "@/lib/auth";
import type { Translate } from "@/lib/i18n";

export type DataSourceStatus =
  | "loading"
  | "connected"
  | "demo"
  | "unauthenticated"
  | "error";

/**
 * Why the backend is not answering.
 *
 * The **reason** travels; the sentence is built where it is shown. A banner
 * that stores an English sentence can only ever be shown in English, and the
 * reader who chose Spanish would be told, in English, why the numbers on the
 * screen are not to be trusted.
 */
export type DataSourceReason =
  | "notSignedIn"
  | "httpError"
  | "notJson"
  | "badContract"
  | "timeout"
  | "unreachable";

export interface DataSourceSnapshot {
  status: DataSourceStatus;
  /** Base URL MESH_SILOS talks to, resolved the same way `lib/api.ts` does. */
  baseUrl: string;
  checkedAt: number | null;
  latencyMs: number | null;
  /** Why the backend is not answering, when it is not. */
  reason: DataSourceReason | null;
  /** The HTTP status the backend answered, when it answered one. */
  httpStatus: number | null;
  /** The transport's own words, when the browser gave any. */
  transportError: string | null;
}

export interface DataSourceContextValue extends DataSourceSnapshot {
  /** True when displayed numbers may be fixtures rather than real data. */
  unverified: boolean;
  checking: boolean;
  recheck: () => void;
}

const BASE_URL =
  (typeof process !== "undefined" && process.env.NEXT_PUBLIC_MESH_API_URL) ||
  "/api";

const PROBE_TIMEOUT_MS = 6000;
const POLL_INTERVAL_MS = 45_000;

const initial: DataSourceSnapshot = {
  status: "loading",
  baseUrl: BASE_URL,
  checkedAt: null,
  latencyMs: null,
  reason: null,
  httpStatus: null,
  transportError: null,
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

type ProbeResult = Pick<
  DataSourceSnapshot,
  "status" | "reason" | "httpStatus" | "transportError" | "latencyMs"
>;

/** Exported so the 401 classification can be exercised without a DOM. */
export async function probe(baseUrl: string): Promise<ProbeResult> {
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
      // Sent for the same reason every real call sends it: without a token the
      // backend answers 401 and the probe could never report `connected`.
      headers: authHeaders(),
    });
    const latencyMs = elapsed();

    // 401 is an answer about the session, not about the backend's health.
    // A token that the backend has already rejected must not be left behind.
    if (r.status === 401) {
      if (readToken()) endSession("expired");
      return {
        status: "unauthenticated",
        reason: "notSignedIn",
        httpStatus: 401,
        transportError: null,
        latencyMs,
      };
    }

    if (!r.ok) {
      return {
        status: "error",
        reason: "httpError",
        httpStatus: r.status,
        transportError: null,
        latencyMs,
      };
    }

    const contentType = r.headers.get("content-type") ?? "";
    if (!contentType.includes("json")) {
      return {
        status: "demo",
        reason: "notJson",
        httpStatus: r.status,
        transportError: null,
        latencyMs,
      };
    }

    const body: unknown = await r.json();
    if (!isOverviewShaped(body)) {
      return {
        status: "demo",
        reason: "badContract",
        httpStatus: r.status,
        transportError: null,
        latencyMs,
      };
    }

    return {
      status: "connected",
      reason: null,
      httpStatus: r.status,
      transportError: null,
      latencyMs,
    };
  } catch (e) {
    const timedOut = e instanceof Error && e.name === "AbortError";
    return {
      status: "demo",
      reason: timedOut ? "timeout" : "unreachable",
      httpStatus: null,
      transportError: e instanceof Error ? e.message : String(e),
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

/**
 * The banner's sentence about a backend that is not answering.
 *
 * Built here, at the place that shows it, so it can be in the reader's
 * language. The values — the URL, the HTTP status, the browser's own error
 * message — are values, and they stay as they are.
 */
export function diagnosticText(
  t: Translate,
  snapshot: Pick<
    DataSourceSnapshot,
    "reason" | "baseUrl" | "httpStatus" | "transportError"
  >,
): string | null {
  const base = snapshot.baseUrl;
  switch (snapshot.reason) {
    case "notSignedIn":
      return t("app.components.diagnostic.notSignedIn", { base });
    case "httpError":
      return t("app.components.diagnostic.httpError", {
        status: snapshot.httpStatus ?? 0,
      });
    case "notJson":
      return t("app.components.diagnostic.notJson", { base });
    case "badContract":
      return t("app.components.diagnostic.badContract", { base });
    case "timeout":
      return t("app.components.diagnostic.timeout", { base });
    case "unreachable":
      return t("app.components.diagnostic.unreachable", {
        base,
        error: snapshot.transportError ?? "",
      });
    default:
      return null;
  }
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
      unverified:
      snapshot.status === "demo" ||
      snapshot.status === "unauthenticated" ||
      snapshot.status === "error",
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