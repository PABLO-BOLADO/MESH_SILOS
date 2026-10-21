"use client";

/**
 * Audit log — GOVERNANCE layer.
 *
 * Custody is the point of this screen, so it reports what it measured rather
 * than what it hopes. "Chain integrity" reads ``audit_log_chain_intact`` and
 * ``audit_log_anchored`` from ``/api/compliance``; it used to be a hardcoded
 * green "Valid" tick that no data could contradict. Each row is labelled with
 * its own custody: ``durable`` entries reached the signed on-disk chain,
 * ``memory`` entries are operational events that only ever lived in the API's
 * read mirror.
 */

import * as React from "react";
import { PageShell } from "@/components/page-shell";
import { AlertBanner } from "@/components/ui/alert-banner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { EmptyRow } from "@/components/ui/empty-state";
import { SkeletonTable } from "@/components/ui/skeleton";
import { DataSourceCallout } from "@/components/data-source-notice";
import { useDataSource } from "@/components/data-source-provider";
import { useResource } from "@/components/use-resource";
import { getAuditLogVerified, getComplianceVerified, type AuditPage } from "@/lib/api";
import catalogue from "@/lib/i18n/routes/audit.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";
import { formatDateTime } from "@/lib/time";
import type { AuditEntry, ComplianceReadiness } from "@/lib/types";
import { Search, ShieldAlert, ShieldCheck } from "lucide-react";

/** Rows per request. The endpoint caps at 1000; this is a reading page. */
const PAGE_SIZE = 50;

registerCatalogue("audit", catalogue);

export default function AuditPage() {
  const { t, n } = useI18n();
  // Newest first, and paged for real.
  //
  // The mirror evicts from the front, so `/api/audit` with its default order
  // returns the *oldest surviving* events. This screen used to call it with no
  // arguments at all — one page of 100, from the wrong end — and then label the
  // count "N entries". An operator who had just accepted a pair in the review
  // queue could not find that entry here: it was on the last page of a log the
  // screen never paged past. The chain is read from its tail now, which is the
  // end a person actually looks at.
  const [page, setPage] = React.useState(0);
  // Deliberately the *verified* reads. `getAuditLog` and `getCompliance` fall
  // back to fixtures, and this screen's copy makes assertions: "the read mirror
  // is empty", "9 / 9 signed", the newest entry's timestamp. Computed from a
  // fixture those become a confident custody report for a log nobody read, and
  // this is the one screen whose reader is a compliance officer. Throwing makes
  // `error` reachable, and the branch below uses it.
  const entriesRes = useResource<AuditPage>(
    () => getAuditLogVerified({ order: "newest", offset: page * PAGE_SIZE, limit: PAGE_SIZE }),
    [page],
  );
  const complianceRes = useResource<ComplianceReadiness>(() => getComplianceVerified(), []);
  const [search, setSearch] = React.useState("");
  const { unverified } = useDataSource();

  // `/api/audit` answers a page, not a bare array. Reading `.items` is what
  // keeps this screen from throwing on the first render.
  const entries = React.useMemo<AuditEntry[]>(
    () => entriesRes.data?.items ?? [],
    [entriesRes.data],
  );
  const compliance = complianceRes.data;

  /** Entries in the mirror, not entries on this page. */
  const total = entriesRes.data?.total ?? entries.length;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const filtered = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return entries;
    return entries.filter(
      (e) =>
        e.kind.toLowerCase().includes(q) ||
        JSON.stringify(e.payload).toLowerCase().includes(q),
    );
  }, [entries, search]);

  const durableOnPage = React.useMemo(
    () => entries.filter((e) => e.durable).length,
    [entries],
  );

  // The mirror is bounded and drops the oldest entries. The endpoint publishes
  // the cap and how many went over it precisely so a reader is not misled by
  // a headline count that stops growing; this screen used to drop the
  // disclosure on the floor.
  const mirrorCap = entriesRes.data?.mirror_cap;
  const evicted = entriesRes.data?.evicted_from_mirror ?? 0;

  // The newest entry in the whole mirror: `order=newest` puts it first.
  const newest = entries[0];

  /**
   * A failed read is not an empty mirror. Every count below is a claim about
   * what was read, so the whole screen says "not read" rather than showing a
   * zero, a ratio or a timestamp it does not have.
   */
  const readFailed = Boolean(entriesRes.error);
  const notRead = <span className="text-sm font-mono text-muted-foreground">{t("app.audit.status.notRead")}</span>;

  return (
    <PageShell
      reads={["/api/audit", "/api/compliance"]}
      title={t("app.audit.title")}
      subtitle={t("app.audit.subtitle", { badge: t("app.audit.custody.memory") })}
      status={{
        label: readFailed || unverified
          ? t("app.audit.status.notRead")
          : entriesRes.loading || total <= entries.length
            ? t("app.audit.status.count", {
              count: n(total),
              noun: total === 1 ? t("app.audit.noun.entry") : t("app.audit.noun.entries"),
            })
            : t("app.audit.status.of", { shown: n(entries.length), total: n(total) }),
        // `getAuditPage` falls back to a NON-EMPTY DEMO_AUDIT, so an
        // unverifiable read used to render a confident green count of rows
        // that were never counted. The tone was hardcoded "match".
        tone: readFailed || unverified || entriesRes.loading ? "neutral" : "match",
      }}
    >
      <DataSourceCallout />

      {evicted > 0 && (
        <AlertBanner tone="attention" title={t("app.audit.banner.title")}>
          {t("app.audit.banner.body", {
            cap: mirrorCap === undefined ? "—" : n(mirrorCap),
            evicted: n(evicted),
          })}{" "}
          <span className="t-mono">/api/compliance</span>.
        </AlertBanner>
      )}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <ChainIntegrityCard compliance={compliance} loading={complianceRes.loading} failed={Boolean(complianceRes.error)} />
        <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">{t("app.audit.card.newest")}</CardDescription></CardHeader><CardContent className="pt-0">{readFailed ? notRead : <span className="text-sm font-mono">{entriesRes.loading
          ? "…"
          : newest ? formatDateTime(newest.ts) : "—"}</span>}</CardContent></Card>
        <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">{t("app.audit.card.signed")}</CardDescription></CardHeader><CardContent className="pt-0">{readFailed ? notRead : <span className="text-sm font-mono">{entriesRes.loading ? "…" : `${durableOnPage} / ${entries.length}`}</span>}<p className="t-meta mt-1 text-muted-foreground">{t("app.audit.card.signedHint")}</p></CardContent></Card>
      </div>

      <Card>
        <CardHeader className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
          <div>
            <CardTitle className="text-base">{t("app.audit.card.entries")}</CardTitle>
            <CardDescription>
              {t("app.audit.card.entriesDescription", { badge: t("app.audit.custody.memory") })}
            </CardDescription>
          </div>
          <div className="relative">
            <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
            <Input
              id="audit-filter"
              name="audit-filter"
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t("app.audit.filter.placeholder")}
              aria-label={t("app.audit.filter.label")}
              autoComplete="off"
              className="pl-8 w-[280px]"
            />
          </div>
        </CardHeader>
        <CardContent className="px-0 pt-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-44">{t("app.audit.column.timestamp")}</TableHead>
                <TableHead className="w-44">{t("app.audit.column.kind")}</TableHead>
                <TableHead>{t("app.audit.column.payload")}</TableHead>
                <TableHead className="w-24">{t("app.audit.column.custody")}</TableHead>
                <TableHead className="w-36">{t("app.audit.column.chainHash")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {entriesRes.loading ? (
                <TableRow><TableCell colSpan={5} className="p-4"><SkeletonTable rows={6} cols={5} /></TableCell></TableRow>
              ) : readFailed ? (
                /* The defect this replaces: "No entries match. / The read mirror
                   is empty." printed whether the mirror was empty or the read
                   never happened. A custody officer reading the second version
                   would conclude the company had signed nothing. */
                <EmptyRow
                  colSpan={5}
                  title={t("app.audit.error.title")}
                  description={
                    <>
                      {/* The backend writes the reason in English: it is declared
                          as such instead of being read with Spanish phonetics. */}
                      <span lang="en">{entriesRes.error}</span> {t("app.audit.error.message")}
                    </>
                  }
                />
              ) : filtered.length === 0 ? (
                <EmptyRow
                  colSpan={5}
                  title={t("app.audit.empty.title")}
                  description={
                    search
                      ? t("app.audit.empty.filtered", { search })
                      : t("app.audit.empty.mirror")
                  }
                />
              ) : (
                filtered.map((e, i) => (
                  <TableRow key={e.chain_hash ?? `${e.kind}-${i}`}>
                    <TableCell className="text-xs font-mono text-muted-foreground">{formatDateTime(e.ts)}</TableCell>
                    <TableCell><Badge variant="outline" size="sm">{e.kind}</Badge></TableCell>
                    <TableCell className="text-xs font-mono max-w-[440px] truncate" title={JSON.stringify(e.payload)}>{JSON.stringify(e.payload)}</TableCell>
                    <TableCell>
                      {e.durable ? (
                        <Badge variant="match" size="sm">{t("app.audit.custody.signed")}</Badge>
                      ) : (
                        <Badge variant="neutral" size="sm">{t("app.audit.custody.memory")}</Badge>
                      )}
                    </TableCell>
                    <TableCell className="t-mono text-muted-foreground">{e.chain_hash ? `${e.chain_hash.slice(0, 14)}…` : "—"}</TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </CardContent>

        {!entriesRes.loading && pageCount > 1 && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--hairline)] px-5 py-3">
            <p className="t-meta text-muted-foreground">
              {t("app.audit.pagination.summary", {
                from: n(page * PAGE_SIZE + 1),
                to: n(page * PAGE_SIZE + entries.length),
                total: n(total),
              })}
            </p>
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="outline"
                disabled={page === 0}
                onClick={() => setPage((p) => Math.max(0, p - 1))}
              >
                {t("app.audit.pagination.newer")}
              </Button>
              <span className="t-meta t-mono text-muted-foreground">
                {page + 1} / {pageCount}
              </span>
              <Button
                size="sm"
                variant="outline"
                disabled={page >= pageCount - 1}
                onClick={() => setPage((p) => Math.min(pageCount - 1, p + 1))}
              >
                {t("app.audit.pagination.older")}
              </Button>
            </div>
          </div>
        )}
      </Card>
    </PageShell>
  );
}

/**
 * The chain's own state, read from the API rather than asserted.
 *
 * Three outcomes, because there are three: anchored custody (a key you hold
 * signed it), internally-consistent-but-unanchored (tamper-*evident* only —
 * whoever can write the file can re-sign it), and failed verification. A
 * single green "Valid" could not tell them apart.
 */
function ChainIntegrityCard({
  compliance,
  loading,
  failed,
}: {
  compliance: ComplianceReadiness | null;
  loading: boolean;
  failed: boolean;
}) {
  const { t, n } = useI18n();
  let icon = <ShieldAlert className="h-5 w-5 text-muted-foreground" aria-hidden />;
  let label = t("app.audit.chain.checking");
  let hint = t("app.audit.chain.reading");

  if (!loading && (failed || !compliance)) {
    icon = <ShieldAlert className="h-5 w-5 text-muted-foreground" aria-hidden />;
    label = t("app.audit.chain.unavailable");
    hint = failed
      ? t("app.audit.chain.failed")
      : t("app.audit.chain.failedShort");
  } else if (!loading && compliance) {
    if (compliance.audit_log_chain_intact && compliance.audit_log_anchored) {
      icon = <ShieldCheck className="h-5 w-5 text-[var(--match)]" aria-hidden />;
      label = t("app.audit.chain.valid");
      hint = t("app.audit.chain.validHint", { count: n(compliance.audit_log_signed_entries) });
    } else if (compliance.audit_log_chain_intact) {
      icon = <ShieldAlert className="h-5 w-5 text-[var(--attention-ink)]" aria-hidden />;
      label = t("app.audit.chain.consistent");
      hint = t("app.audit.chain.consistentHint");
    } else {
      icon = <ShieldAlert className="h-5 w-5 text-[var(--excluded)]" aria-hidden />;
      label = t("app.audit.chain.notVerified");
      hint = t("app.audit.chain.notVerifiedHint");
    }
  }

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardDescription className="text-xs uppercase tracking-wider">{t("app.audit.chain.title")}</CardDescription>
      </CardHeader>
      <CardContent className="pt-0">
        <div className="flex items-center gap-2">
          {icon}
          <span className="text-sm font-medium">{label}</span>
        </div>
        <p className="t-meta mt-1 text-muted-foreground">{hint}</p>
      </CardContent>
    </Card>
  );
}