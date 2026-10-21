"use client";

/**
 * Per-route health, consumed by every page.
 *
 * WHY THIS EXISTS
 * ---------------
 * `DataSourceProvider` probes exactly one endpoint, `/overview`, and every
 * screen's callout was derived from that single answer. So a page could report a
 * healthy source while the resource it actually draws was dead: the badge said
 * "connected", the panel was empty, and nothing on it said why. That is the
 * defect the route-health contract names, and the endpoint to fix it already
 * existed on the server (`GET /api/health/routes`) with nothing reading it.
 *
 * The rule this component implements is the one that matters for an auditor:
 *
 *     A panel is verified when ITS OWN route is `ok`.
 *
 * Not when some other route is `ok`. Not when the app is up.
 *
 * FOUR OUTCOMES, and they are not the same thing
 * ---------------------------------------------
 * For each endpoint a page declares:
 *
 *   1. in the report and `ok`      -> nothing is printed. Silence is the
 *      contract: a page with nothing to confess prints no banner.
 *   2. in the report and not `ok`  -> the server's own `detail`, verbatim.
 *      Not our paraphrase. The server distinguishes "no weave yet, the route
 *      answers empty, not an error" from "the crosswalk is unreadable" and only
 *      one of those is a fault, so re-wording it here would destroy the
 *      distinction the backend made on purpose.
 *   3. not in the report           -> "not covered", which is NOT a green tick.
 *      Three routes read `/api/jobs` and the report does not check it, so those
 *      screens have no health evidence at all. Saying nothing would be the same
 *      lie the single probe told.
 *   4. the report itself unreadable-> one signal saying so. An empty report
 *      would read as "nothing is wrong", which is the most dangerous fixture
 *      this app could invent, so `getRouteHealth` returns `null` instead.
 *
 * WHY NO SHARED CACHE
 * -------------------
 * One request per page view, on localhost, against an endpoint that reads a
 * handful of files. A module-level cache would save a few milliseconds and
 * would introduce a class of bug this app cannot afford: a cached report that
 * disagrees with the data on screen, which is precisely the failure the
 * component exists to remove.
 */

import * as React from "react";

import { getRouteHealth, type RouteHealthReport } from "@/lib/api";
import { RouteSignalNote, type RouteSignal } from "@/components/route-signal-note";
import { useI18n } from "@/lib/i18n";

/**
 * In the reader's words. The endpoint path is printed next to it anyway.
 *
 * The values are **keys**, not strings: this map lives at module scope, where
 * `t()` cannot be called (it is a hook), and a string here would be English
 * for ever. The component translates the key when it renders.
 */
const LABELS: Record<string, string> = {
  "/api/overview": "app.components.healthOverview",
  "/api/silos": "app.components.healthSilos",
  "/api/pairs": "app.components.healthPairs",
  "/api/graph": "app.components.healthGraph",
  "/api/artifacts": "app.components.healthArtefacts",
  "/api/audit": "app.components.healthAudit",
  "/api/compliance": "app.components.healthCompliance",
  "/api/jobs": "app.components.healthRuns",
};

export interface RouteHealthState {
  loading: boolean;
  /** `null` means the report itself could not be read. */
  report: RouteHealthReport | null;
  reload: () => void;
}

/** One read per page view. See the note above on why there is no cache. */
export function useRouteHealth(): RouteHealthState {
  const [nonce, setNonce] = React.useState(0);
  const [settled, setSettled] = React.useState<{
    key: number;
    report: RouteHealthReport | null;
  } | null>(null);

  React.useEffect(() => {
    let cancelled = false;
    void getRouteHealth().then((report) => {
      if (cancelled) return;
      setSettled({ key: nonce, report });
    });
    return () => {
      cancelled = true;
    };
  }, [nonce]);

  return {
    loading: settled?.key !== nonce,
    report: settled?.key === nonce ? settled.report : null,
    reload: React.useCallback(() => setNonce((n) => n + 1), []),
  };
}

/**
 * Turn a report into the signals for the endpoints a page reads.
 *
 * Exported separately from the component so the mapping can be read (and
 * changed) without going through React. The translator comes in as an
 * argument, because `t()` is a hook and this is a plain function.
 */
export function healthSignals(
  reads: readonly string[],
  state: RouteHealthState,
  labels: Record<string, string> = {},
  t: (key: string) => string = (key) => key,
): RouteSignal[] {
  if (state.loading) return [];

  if (state.report === null) {
    return [
      {
        label: t("app.components.healthSources"),
        source: "GET /api/health/routes",
        state: "unavailable",
        detail: t("app.components.healthNotRead"),
      },
    ];
  }

  const byPath = new Map(state.report.routes.map((r) => [r.path, r]));
  const signals: RouteSignal[] = [];

  for (const path of reads) {
    const entry = byPath.get(path);
    const key = LABELS[path];
    const label = labels[path] ?? (key ? t(key) : path);

    if (!entry) {
      signals.push({
        label,
        source: path,
        state: "unavailable",
        detail: t("app.components.healthNotCovered"),
      });
      continue;
    }
    if (!entry.ok) {
      const detail = entry.detail.trim();
      signals.push({
        label,
        source: path,
        state: "unavailable",
        detail: /[.!?]$/.test(detail) ? detail : `${detail}.`,
        /**
         * The backend's own words about its own endpoint: a count and two
         * booleans. The interface does not rewrite them — it declares them,
         * so a screen reader changes voice where the language changes.
         */
        detailLang: "en",
      });
    }
  }

  return signals;
}

export interface RouteHealthNoteProps {
  /** The API endpoints this page draws from. */
  reads: readonly string[];
  /** Overrides for the reader-facing label of a given endpoint. */
  labels?: Record<string, string>;
  className?: string;
}

/** Renders nothing when every endpoint this page reads is healthy. */
export function RouteHealthNote({ reads, labels, className }: RouteHealthNoteProps) {
  const { t } = useI18n();
  const state = useRouteHealth();
  const signals = React.useMemo(
    () => healthSignals(reads, state, labels, t),
    [reads, state, labels, t],
  );
  if (signals.length === 0) return null;
  return <RouteSignalNote signals={signals} className={className} />;
}