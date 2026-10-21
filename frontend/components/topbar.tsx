"use client";

/**
 * Sticky page header. Three jobs:
 *   1. Typographic hierarchy — eyebrow (layer · section), big title, subtitle.
 *   2. Primary action — "Run weave", shown ONLY on the operational layer.
 *      Governance is read-only by design, so a compliance officer is never
 *      offered a mutation they should not perform.
 *   3. Provenance — the persistent backend banner lives here, which means every
 *      route (including routes owned by other people) shows it.
 */

import * as React from "react";
import { usePathname, useRouter } from "next/navigation";
import { Bell, Play, Search, X } from "lucide-react";
import { motion } from "framer-motion";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ThemeToggle } from "@/components/theme-toggle";
import { Badge } from "@/components/ui/badge";
import { toast } from "sonner";
import { startWeave, getAuditLogVerified } from "@/lib/api";
import { formatTime } from "@/lib/time";
import { cn } from "@/lib/utils";
import { AlertBanner } from "@/components/ui/alert-banner";
import { DataSourceBanner } from "@/components/data-source-notice";
import { useI18n } from "@/lib/i18n";
import {
  layerAccentClasses,
  layerForPath,
  navItemForPath,
} from "@/components/nav-config";

/** Entries the notification drawer asks for. It says so on screen. */
const DRAWER_LIMIT = 15;

interface TopbarProps {
  title: string;
  subtitle?: string;
  status?: {
    label: string;
    tone: "match" | "candidate" | "reduced" | "excluded" | "neutral";
  };
  showRunWeave?: boolean;
  /** Optional override for the eyebrow line. */
  eyebrow?: string;
}

export function Topbar({
  title,
  subtitle,
  status,
  showRunWeave = true,
  eyebrow,
}: TopbarProps) {
  const { t } = useI18n();
  const pathname = usePathname();
  const router = useRouter();

  const [running, setRunning] = React.useState(false);
  const [query, setQuery] = React.useState("");
  const [notifOpen, setNotifOpen] = React.useState(false);
  const [notifEntries, setNotifEntries] = React.useState<
    Array<{ ts: string; kind: string; summary: string }>
  >([]);
  const [loadingNotif, setLoadingNotif] = React.useState(false);
  /** Entries in the mirror, so the drawer can say whether it is showing all. */
  const [notifTotal, setNotifTotal] = React.useState<number | null>(null);
  /** Why the read failed, if it did. Empty drawer and unreadable log differ. */
  const [notifError, setNotifError] = React.useState<string | null>(null);
  const notifPanelRef = React.useRef<HTMLDivElement>(null);
  const notifButtonRef = React.useRef<HTMLButtonElement>(null);

  const layer = layerForPath(pathname);
  const section = navItemForPath(pathname);
  const accent = layerAccentClasses(layer.id);
  // Read-only layer: never offer a mutating action here.
  const canRunWeave = showRunWeave && layer.id === "ops";

  const onRunWeave = React.useCallback(async () => {
    setRunning(true);
    try {
      const job = await startWeave();
      toast.success(t("app.components.weaveStarted"), {
        description: t("app.components.weaveQueued", { id: job.id }),
      });
    } catch (e) {
      toast.error(t("app.components.weaveFailed"), {
        description: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setRunning(false);
    }
  }, [t]);

  const onOpenNotif = React.useCallback(async () => {
    setNotifOpen(true);
    setLoadingNotif(true);
    setNotifError(null);
    // Cleared before the read, so a second opening cannot show the rows of
    // the first one next to the error of the second.
    setNotifEntries([]);
    setNotifTotal(null);
    try {
      // Newest first, and ask for exactly what the panel shows.
      //
      // This used to be `getAuditLog()` with no arguments — the mirror
      // evicts from the front, so the endpoint's default `order=oldest`
      // returns the OLDEST surviving entries, and `.slice(-15)` then took
      // insertion positions 85–99 of that page. The panel was captioned "The
      // last 15 orchestrator decisions" while showing a contiguous block from
      // the middle of the retained window. It looked right for exactly as long
      // as the mirror held fewer than 100 entries.
      //
      // It also used to be the fixture variant, which substituted the demo
      // log and could not fail — so the `catch` below was unreachable and
      // the drawer showed the demo log's rows for a backend that was down.
      // This one throws: the drawer asserts what the mirror holds, so a
      // failed read has to be a failed read and not an empty log.
      const page = await getAuditLogVerified({ order: "newest", limit: DRAWER_LIMIT });
      const entries = page.items ?? [];
      const recent = entries.map((e) => {
        const p = e.payload as Record<string, unknown> | undefined;
        const summary = p
          ? Object.entries(p)
            .slice(0, 2)
            .map(
              ([k, v]) =>
                `${k}=${typeof v === "string" ? v.slice(0, 24) : JSON.stringify(v)}`,
            )
            .join(", ")
          : "";
        return { ts: e.ts, kind: e.kind, summary };
      });
      setNotifEntries(recent);
      setNotifTotal(page.total);
    } catch (e) {
      // The read failed. The drawer says so and names the endpoint: nothing
      // below it may claim what the mirror does or does not hold.
      setNotifError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingNotif(false);
    }
  }, []);

  // Dismiss the audit popover: Escape anywhere, or a click on the backdrop.
  React.useEffect(() => {
    if (!notifOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setNotifOpen(false);
        notifButtonRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [notifOpen]);

  const onSubmitSearch = React.useCallback(
    (e: React.FormEvent) => {
      e.preventDefault();
      const q = query.trim();
      router.push(q ? `/results?q=${encodeURIComponent(q)}` : "/results");
    },
    [query, router],
  );

  return (
    <header className="sticky top-14 z-30 border-b bg-background/92 backdrop-blur-md md:top-0">
      <div className="flex min-h-16 flex-wrap items-center gap-x-4 gap-y-3 px-4 py-3 sm:px-6">
        <div className="min-w-0 flex-1">
          <p className="t-label flex items-center gap-1.5 text-muted-foreground">
            <span aria-hidden className={cn("h-1.5 w-1.5 rounded-full", accent.bg)} />
            {t(layer.labelKey)}
            {eyebrow ? ` · ${eyebrow}` : section ? ` · ${t(section.labelKey)}` : ""}
          </p>

          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
            <h1 className="t-display truncate" title={title}>
              {title}
            </h1>
            {status && (
              <motion.span
                initial={{ opacity: 0, scale: 0.9 }}
                animate={{ opacity: 1, scale: 1 }}
                transition={{ type: "spring", stiffness: 260, damping: 22 }}
              >
                <Badge variant={status.tone} className="t-label">
                  {status.label}
                </Badge>
              </motion.span>
            )}
          </div>

          {subtitle && (
            /**
             * The subtitle is one line, and it truncates. In Spanish it is
             * longer than in English, so it truncates sooner — and a line
             * that is cut off with no way to read the rest is a line that
             * does not exist. The `title` carries the whole sentence, the
             * same rule the cluster names follow.
             */
            <p className="t-meta mt-1 truncate text-muted-foreground" title={subtitle}>
              {subtitle}
            </p>
          )}
        </div>

        {/* Global search hands off to the crosswalk — the only place a global
            query is meaningful. Replaces the previous decorative input that
            never did anything. */}
        <form
          role="search"
          onSubmit={onSubmitSearch}
          className="order-last w-full lg:order-none lg:w-auto lg:max-w-xs lg:flex-1"
        >
          <label htmlFor="global-search" className="sr-only">
            {t("app.components.searchLabel")}
          </label>
          <div className="relative">
            <Search
              aria-hidden
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
            />
            <Input
              id="global-search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("app.components.searchPlaceholder")}
              className="h-9 pl-8"
            />
          </div>
        </form>

        {canRunWeave && (
          <motion.div
            whileHover={{ scale: 1.02 }}
            whileTap={{ scale: 0.97 }}
            className="hidden shrink-0 sm:block"
          >
            <Button size="sm" onClick={onRunWeave} disabled={running}>
              <Play className="h-3.5 w-3.5" aria-hidden />
              {running ? t("app.components.starting") : t("app.components.runWeave")}
            </Button>
          </motion.div>
        )}

        <div className="flex shrink-0 items-center gap-1">
          <Button
            ref={notifButtonRef}
            variant="ghost"
            size="icon"
            aria-label={t("app.components.auditEntries")}
            aria-expanded={notifOpen}
            aria-haspopup="dialog"
            onClick={onOpenNotif}
          >
            <Bell className="h-4 w-4" aria-hidden />
          </Button>
          <ThemeToggle />
        </div>
      </div>

      <DataSourceBanner />

      {notifOpen && (
        <>
          <button
            type="button"
            aria-label={t("app.components.closeAuditEntries")}
            onClick={() => {
              setNotifOpen(false);
              notifButtonRef.current?.focus();
            }}
            className="fixed inset-0 z-40 cursor-default"
          />
          <motion.div
            ref={notifPanelRef}
            role="dialog"
            aria-modal="true"
            aria-label={t("app.components.auditEntries")}
            initial={{ opacity: 0, y: -6, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            transition={{ duration: 0.18 }}
            className="fixed left-1/2 top-28 z-50 w-[30rem] max-w-[92vw] -translate-x-1/2 rounded-xl border bg-popover p-4 shadow-pop"
          >
            <div className="mb-1 flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold">Recent audit entries</h2>
              <Button
                variant="ghost"
                size="icon"
                aria-label={t("app.components.closeAuditEntries")}
                onClick={() => {
                  setNotifOpen(false);
                  notifButtonRef.current?.focus();
                }}
              >
                <X className="h-4 w-4" aria-hidden />
              </Button>
            </div>
            <p className="t-meta mb-3 text-muted-foreground">
              {notifError
                ? t("app.components.auditNotRead")
                : notifEntries.length === 0
                  ? t("app.components.mirrorEmpty")
                  : notifTotal !== null && notifTotal > notifEntries.length
                    ? t("app.components.auditRecentOf", {
                        count: notifEntries.length,
                        total: notifTotal.toLocaleString(),
                      })
                    : t("app.components.auditRecentAll", { count: notifEntries.length })}
            </p>

            {loadingNotif ? (
              <p className="py-8 text-center text-sm text-muted-foreground">
                {t("app.components.loading")}
              </p>
            ) : notifError ? (
              /* The defect this replaces: the drawer used to render the demo
                 log's rows for a backend that was down, and its `catch` could
                 not run because the read it used never rejected. An empty
                 log and an unreadable log are different facts, and only one
                 of them was true here. */
              <AlertBanner tone="danger" role="alert" title={t("app.components.auditUnreadable")}>
                <span className="t-mono">/api/audit</span> answered {notifError}.
                This is a failed read, not an empty log: nothing here says what
                is or is not in the signed chain.
              </AlertBanner>
            ) : notifEntries.length === 0 ? (
              <p className="py-8 text-center text-sm text-muted-foreground">
                {t("app.components.noAuditEntries")}
              </p>
            ) : (
              <ul className="max-h-[60vh] space-y-1.5 overflow-y-auto">
                {notifEntries.map((e, i) => (
                  <li
                    key={`${e.ts}-${i}`}
                    className="rounded-md bg-surface-1 p-2 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <Badge variant="outline" className="t-mono">
                        {e.kind}
                      </Badge>
                      <span className="t-mono text-muted-foreground">
                        {formatTime(e.ts)}
                      </span>
                    </div>
                    {e.summary && (
                      <div className="t-mono mt-1 truncate text-muted-foreground">
                        {e.summary}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </motion.div>
        </>
      )}
    </header>
  );
}