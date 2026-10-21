"use client";

/**
 * Per-route health, as opposed to the app-wide one.
 *
 * WHY THIS EXISTS
 * ---------------
 * `DataSourceProvider` probes exactly one endpoint, `/overview`, and every
 * route's callout is derived from that single result. So a page can report a
 * healthy source while the resource that page actually draws is dead. That is
 * the defect C6 names: the badge says "connected", the screen is empty, and
 * nothing on it says why.
 *
 * The fix is not a second global probe. It is per-resource state, which each
 * page already has: every `useResource` carries its own `data` / `loading` /
 * `error`. This component just names the resources that are not serving real
 * data, per resource, so the page stops speaking for a screen it is not
 * showing.
 *
 * WHAT "UNAVAILABLE" AND "FIXTURE" MEAN HERE
 * -----------------------------------------
 * `tryFetch` in `lib/api.ts` never rejects. It swallows the failure and hands
 * back the fixture. So a `tryFetch` route has no `error` to read and its honest
 * degraded state is "you are looking at the demo fixture", which is what
 * `unverified` already says. `getRelationshipGraph` is the opposite: a raw
 * fetch that returns `null`. Those two failure shapes need two different words,
 * and saying "unavailable" about the second while implying the first is fine is
 * exactly the confusion this removes.
 */

import { AlertTriangle, CircleSlash } from "lucide-react";

import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

export type RouteSignalState = "unavailable" | "fixture";

export interface RouteSignal {
  /** Which resource on this page, in the reader's words. */
  label: string;
  /** The endpoint that feeds it, so the report can be traced. */
  source: string;
  state: RouteSignalState;
  /** What the reader loses because of it. */
  detail: string;
  /**
   * The language of the detail, when it is not the reader's.
   *
   * The health report's own words about an endpoint are the backend's, and
   * they are shown as they are — declared, not rewritten, so a screen reader
   * changes voice exactly where the language changes.
   */
  detailLang?: string;
}

export interface RouteSignalNoteProps {
  signals: RouteSignal[];
  className?: string;
}

/**
 * Renders nothing when every resource is serving real data. That silence is the
 * contract: a page that has nothing to confess does not print a banner.
 */
export function RouteSignalNote({ signals, className }: RouteSignalNoteProps) {
  const { t } = useI18n();
  if (signals.length === 0) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      className={cn(
        "rounded-md border border-attention bg-surface-1 p-3",
        className,
      )}
    >
      <p className="flex items-center gap-1.5 text-sm font-semibold">
        <AlertTriangle aria-hidden className="h-4 w-4 shrink-0 text-attention-ink" />
        {t("app.components.notReadingLive")}
      </p>
      <ul className="mt-1.5 space-y-1.5">
        {signals.map((s) => (
          <li key={`${s.source}:${s.state}`} className="flex items-start gap-1.5">
            {s.state === "unavailable" ? (
              <CircleSlash aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-attention-ink" />
            ) : (
              <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-attention-ink" />
            )}
            <p className="t-meta text-muted-foreground">
              <strong className="font-semibold text-foreground">{s.label}</strong>{" "}
              <span lang={s.detailLang}>{s.detail}</span>{" "}
              <span className="t-mono text-[10px]">{s.source}</span>
            </p>
          </li>
        ))}
      </ul>
    </div>
  );
}