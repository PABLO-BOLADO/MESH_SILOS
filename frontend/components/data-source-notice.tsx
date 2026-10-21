"use client";

/**
 * Persistent, non-dismissible provenance UI for the backend connection.
 *
 * This is deliberately NOT a toast. A toast disappears, and a disappearing
 * warning about possibly-invented numbers is exactly the failure mode MESH_SILOS
 * must not have. The banner stays in the document flow of the sticky topbar on
 * every route, including routes owned by other people, because it is rendered
 * by <Topbar>.
 */

import * as React from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  KeyRound,
  PlugZap,
  RefreshCw,
  ServerCrash,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  diagnosticText,
  useDataSource,
  type DataSourceStatus,
} from "@/components/data-source-provider";
import { useI18n } from "@/lib/i18n";

/**
 * The tone of each state.
 *
 * The label is a **key**, not a string: this map lives at module scope, where
 * `t()` cannot be called (it is a hook), and a string here would be English
 * forever. The component translates the key when it renders.
 */
const TONE: Record<
  DataSourceStatus,
  { wrap: string; icon: React.ElementType<{ className?: string }>; labelKey: string }
> = {
  loading: {
    wrap: "bg-surface-1 text-muted-foreground border-hairline",
    icon: PlugZap,
    labelKey: "app.components.checkingBackend",
  },
  connected: {
    wrap: "bg-surface-1 text-muted-foreground border-hairline",
    icon: PlugZap,
    labelKey: "app.components.backendConnected",
  },
  demo: {
    wrap: "bg-[var(--attention)]/12 text-foreground border-[var(--attention)]/40",
    icon: AlertTriangle,
    labelKey: "app.components.demoData",
  },
  unauthenticated: {
    wrap: "bg-surface-1 text-foreground border-hairline",
    icon: KeyRound,
    labelKey: "app.components.notSignedInShort",
  },
  error: {
    wrap: "bg-destructive/12 text-foreground border-destructive/45",
    icon: ServerCrash,
    labelKey: "app.components.backendUnhealthy",
  },
};

/** Full-width bar. Sits under the topbar row on every page. */
export function DataSourceBanner({ className }: { className?: string }) {
  const { status, reason, baseUrl, httpStatus, transportError, checking, recheck } =
    useDataSource();
  const { t } = useI18n();
  const detail = diagnosticText(t, { reason, baseUrl, httpStatus, transportError });

  // Nothing to shout about when the data is real.
  if (status === "connected") return null;

  const tone = TONE[status];
  const Icon = tone.icon;

  return (
    <div
      role="status"
      aria-live="polite"
      data-status={status}
      className={cn(
        "flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t px-4 py-2 sm:px-6",
        tone.wrap,
        className,
      )}
    >
      <Icon className="h-4 w-4 shrink-0" aria-hidden />
      <span className="t-label shrink-0">{t(tone.labelKey)}</span>

      {status === "demo" && (
        /* `w-full sm:w-auto` + `sm:basis-0`: without an explicit basis the
           flex-1 paragraph collapsed to its minimum content width and the
           whole banner became a one-word-per-line column ~400px tall at
           375px. Below sm it now takes its own full-width row. */
        <p className="t-meta w-full min-w-0 flex-1 sm:w-auto sm:basis-0">
          <strong className="font-semibold">{t("app.components.backendDown")}</strong>{" "}
          Every figure, table and graph below is a built-in fixture — not your
          data. Do not quote it in a report, a filing or a decision until{" "}
          <code className="t-mono">{baseUrl}</code> answers.
        </p>
      )}

      {status === "error" && (
        <p className="t-meta w-full min-w-0 flex-1 sm:w-auto sm:basis-0">
          <strong className="font-semibold">{t("app.components.backendUnhealthy")}</strong>{" "}
          Falling back to built-in fixtures, so the figures below are not
          trustworthy.
        </p>
      )}

      {/* Not a failure state: nobody has signed in yet. Say exactly that, and
          offer the way out, instead of implying the backend is broken. */}
      {status === "unauthenticated" && (
        <p className="t-meta w-full min-w-0 flex-1 sm:w-auto sm:basis-0">
          <strong className="font-semibold">{t("app.components.notSignedIn")}</strong>{" "}
          {t("app.components.notSignedInBody")}
        </p>
      )}

      {detail && (
        <span className="t-mono w-full min-w-0 truncate opacity-70 sm:w-auto sm:flex-1 sm:basis-0" title={detail}>
          {detail}
        </span>
      )}

      {/* Re-checking cannot fix a missing session, so the action changes. */}
      {status === "unauthenticated" ? (
        <Button asChild size="sm" className="ml-auto h-7 shrink-0 px-2">
          <Link href="/login/">{t("app.components.signIn")}</Link>
        </Button>
      ) : (
        <Button
          variant="ghost"
          size="sm"
          onClick={recheck}
          disabled={checking}
          className="ml-auto h-7 shrink-0 px-2"
        >
          <RefreshCw className={cn("h-3.5 w-3.5", checking && "animate-spin")} />
          {checking ? t("app.components.checking") : t("app.components.recheck")}
        </Button>
      )}
    </div>
  );
}

/**
 * Condensed indicator for rails and headers where a full bar would not fit.
 * Uses `title` + visible text (never colour alone) to convey the state.
 */
export function DataSourcePill({ className }: { className?: string }) {
  const { status, reason, baseUrl, httpStatus, transportError, latencyMs, recheck, checking } =
    useDataSource();
  const { t } = useI18n();
  const detail = diagnosticText(t, { reason, baseUrl, httpStatus, transportError });

  const meta: Record<DataSourceStatus, { text: string; dot: string }> = {
    loading: { text: t("app.components.statusChecking"), dot: "bg-muted-foreground" },
    connected: {
      text:
        latencyMs === null
          ? t("app.components.statusConnected")
          : t("app.components.statusConnectedMs", { ms: latencyMs }),
      dot: "bg-[var(--match)]",
    },
    demo: { text: t("app.components.statusDemo"), dot: "bg-[var(--attention)]" },
    unauthenticated: { text: t("app.components.statusNotSignedIn"), dot: "bg-muted-foreground" },
    error: { text: t("app.components.statusBackendError"), dot: "bg-destructive" },
  };
  const m = meta[status];

  return (
    <button
      type="button"
      onClick={recheck}
      disabled={checking}
      title={detail ? `${m.text} — ${detail}` : m.text}
      className={cn(
        "group inline-flex max-w-full items-center gap-2 rounded-md border border-hairline",
        "bg-surface-1 px-2 py-1 text-left transition-colors hover:bg-surface-3",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
        "disabled:opacity-60",
        className,
      )}
    >
      <span className="relative flex h-2 w-2 shrink-0" aria-hidden>
        <span className={cn("absolute inset-0 rounded-full", m.dot)} />
        {status === "connected" && (
          <span className={cn("absolute inset-0 animate-ping rounded-full opacity-60", m.dot)} />
        )}
      </span>
      <span className="t-mono truncate">
        <span className="sr-only">{t("app.components.backendStatus")} </span>
        {checking && status === "loading" ? t("app.components.checkingEllipsis") : m.text}
      </span>
    </button>
  );
}

/**
 * Inline variant for the top of a data-heavy panel. Adds a hard left rule so
 * the provenance is unambiguous even when the global banner is scrolled past.
 */
export function DataSourceCallout({ className }: { className?: string }) {
  const { status, reason, baseUrl, httpStatus, transportError, unverified } =
    useDataSource();
  const { t } = useI18n();
  const detail = diagnosticText(t, { reason, baseUrl, httpStatus, transportError });

  return (
    <AnimatePresence initial={false} mode="wait">
      {unverified && (
        <motion.div
          key={status}
          initial={{ opacity: 0, y: -4 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -4 }}
          transition={{ duration: 0.2 }}
          className={cn(
            "flex items-start gap-3 rounded-lg border-l-[3px] bg-surface-1 py-2.5 pl-3 pr-3",
            status === "error"
              ? "border-destructive"
              : status === "unauthenticated"
                ? "border-muted-foreground"
                : "border-[var(--attention)]",
            className,
          )}
        >
          <AlertTriangle
            className={cn(
              "mt-0.5 h-4 w-4 shrink-0",
              status === "error"
                ? "text-destructive"
                : status === "unauthenticated"
                  ? "text-muted-foreground"
                  : "text-[var(--attention-ink)]",
            )}
            aria-hidden
          />
          <p className="t-meta text-muted-foreground min-w-0">
            {status === "unauthenticated" ? (
              <>
                <strong className="font-semibold text-foreground">
                  {t("app.components.statusNotSignedIn")}
                </strong>{" "}
                {t("app.components.callout.sampleUntilSignIn")}{" "}
                <Link href="/login/" className="underline underline-offset-4">
                  {t("app.components.signIn")}
                </Link>
                .
              </>
            ) : (
              <>
                <strong className="font-semibold text-foreground">
                  {t("app.components.fixtureData")}
                </strong>{" "}
                {t("app.components.callout.noBackend")}
              </>
            )}
            {detail ? ` (${detail})` : ""}
          </p>
        </motion.div>
      )}
    </AnimatePresence>
  );
}