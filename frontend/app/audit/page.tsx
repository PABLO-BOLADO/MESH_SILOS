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
import { formatDateTime } from "@/lib/time";
import type { AuditEntry, ComplianceReadiness } from "@/lib/types";
import { Search, ShieldAlert, ShieldCheck } from "lucide-react";

/** Rows per request. The endpoint caps at 1000; this is a reading page. */
const PAGE_SIZE = 50;

export default function AuditPage() {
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
  const notRead = <span className="text-sm font-mono text-muted-foreground">not read</span>;

  return (
    <PageShell
      reads={["/api/audit", "/api/compliance"]}
      title="Audit log"
      subtitle="Decisions on the signed, hash-chained trail, newest first. Entries marked 'memory' are operational events that were never signed."
      status={{
        label: readFailed || unverified
          ? "not read"
          : entriesRes.loading || total <= entries.length
            ? `${total} entries`
            : `${entries.length} of ${total} entries`,
        // `getAuditPage` falls back to a NON-EMPTY DEMO_AUDIT, so an
        // unverifiable read used to render a confident green count of rows
        // that were never counted. The tone was hardcoded "match".
        tone: readFailed || unverified || entriesRes.loading ? "neutral" : "match",
      }}
    >
      <DataSourceCallout />

      {evicted > 0 && (
        <AlertBanner tone="attention" title="This view is a window, not the record">
          The read mirror keeps the most recent{" "}
          {mirrorCap?.toLocaleString() ?? "—"} entries and has already dropped{" "}
          {evicted.toLocaleString()} older ones. The counts on this page
          describe that window. Nothing is lost from the trail itself: the
          signed file on disk is the record, and its path is published by
          <span className="t-mono"> /api/compliance</span>.
        </AlertBanner>
      )}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <ChainIntegrityCard compliance={compliance} loading={complianceRes.loading} failed={Boolean(complianceRes.error)} />
        <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">Newest entry</CardDescription></CardHeader><CardContent className="pt-0">{readFailed ? notRead : <span className="text-sm font-mono">{entriesRes.loading ? "…" : newest ? formatDateTime(newest.ts) : "—"}</span>}</CardContent></Card>
        <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">Signed, on this page</CardDescription></CardHeader><CardContent className="pt-0">{readFailed ? notRead : <span className="text-sm font-mono">{entriesRes.loading ? "…" : `${durableOnPage} / ${entries.length}`}</span>}<p className="t-meta mt-1 text-muted-foreground">The rest of this page is mirror-only. The signed chain itself is the file on disk, not this view.</p></CardContent></Card>
      </div>

      <Card>
        <CardHeader className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
          <div>
            <CardTitle className="text-base">Entries</CardTitle>
            <CardDescription>
              A signed entry carries the hash of the one before it, so
              tampering breaks the chain. Entries badged{" "}
              <span className="t-mono">memory</span> are not on it at all —
              they are process events from this view&rsquo;s read mirror.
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
              placeholder="Filter this page…"
              aria-label="Filter the loaded audit entries by kind or payload"
              autoComplete="off"
              className="pl-8 w-[280px]"
            />
          </div>
        </CardHeader>
        <CardContent className="px-0 pt-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-44">Timestamp</TableHead>
                <TableHead className="w-44">Kind</TableHead>
                <TableHead>Payload</TableHead>
                <TableHead className="w-24">Custody</TableHead>
                <TableHead className="w-36">Chain hash</TableHead>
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
                  title="The audit log could not be read."
                  description={
                    <>
                      {entriesRes.error} This is a failed read, not an empty
                      mirror: nothing below says what is or is not in the signed
                      chain.
                    </>
                  }
                />
              ) : filtered.length === 0 ? (
                <EmptyRow
                  colSpan={5}
                  title="No entries match."
                  description={search ? `Nothing in this page matches "${search}".` : "The read mirror is empty."}
                />
              ) : (
                filtered.map((e, i) => (
                  <TableRow key={e.chain_hash ?? `${e.kind}-${i}`}>
                    <TableCell className="text-xs font-mono text-muted-foreground">{formatDateTime(e.ts)}</TableCell>
                    <TableCell><Badge variant="outline" size="sm">{e.kind}</Badge></TableCell>
                    <TableCell className="text-xs font-mono max-w-[440px] truncate" title={JSON.stringify(e.payload)}>{JSON.stringify(e.payload)}</TableCell>
                    <TableCell>
                      {e.durable ? (
                        <Badge variant="match" size="sm">signed</Badge>
                      ) : (
                        <Badge variant="neutral" size="sm">memory</Badge>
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
              Newest first — showing{" "}
              <span className="t-mono">
                {page * PAGE_SIZE + 1}–{page * PAGE_SIZE + entries.length}
              </span>{" "}
              of <span className="t-mono">{total.toLocaleString()}</span>
            </p>
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="outline"
                disabled={page === 0}
                onClick={() => setPage((p) => Math.max(0, p - 1))}
              >
                Newer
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
                Older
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
  let icon = <ShieldAlert className="h-5 w-5 text-muted-foreground" aria-hidden />;
  let label = "Checking…";
  let hint = "Reading the chain state from /api/compliance.";

  if (!loading && (failed || !compliance)) {
    icon = <ShieldAlert className="h-5 w-5 text-muted-foreground" aria-hidden />;
    label = "Unavailable";
    hint = failed
      ? "The custody state could not be read, so no verdict is claimed either way."
      : "The custody state could not be read.";
  } else if (!loading && compliance) {
    if (compliance.audit_log_chain_intact && compliance.audit_log_anchored) {
      icon = <ShieldCheck className="h-5 w-5 text-[var(--match)]" aria-hidden />;
      label = "Valid, anchored";
      hint = `${compliance.audit_log_signed_entries} signed entries, pinned to your public key.`;
    } else if (compliance.audit_log_chain_intact) {
      icon = <ShieldAlert className="h-5 w-5 text-[var(--attention-ink)]" aria-hidden />;
      label = "Consistent, unanchored";
      hint = "Internally consistent only — no trust anchor pinned, so this is tamper-evident, not custody.";
    } else {
      icon = <ShieldAlert className="h-5 w-5 text-[var(--excluded)]" aria-hidden />;
      label = "Not verified";
      hint = "The chain did not verify. Treat every entry below as suspect.";
    }
  }

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardDescription className="text-xs uppercase tracking-wider">Chain integrity</CardDescription>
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