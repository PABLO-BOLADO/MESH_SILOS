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
import { Topbar } from "@/components/topbar";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { SkeletonTable } from "@/components/ui/skeleton";
import { DataSourceCallout } from "@/components/data-source-notice";
import { useResource } from "@/components/use-resource";
import { getAuditLog, getCompliance, type AuditPage } from "@/lib/api";
import { formatDateTime } from "@/lib/time";
import type { AuditEntry, ComplianceReadiness } from "@/lib/types";
import { Search, ShieldAlert, ShieldCheck } from "lucide-react";

export default function AuditPage() {
  const entriesRes = useResource<AuditPage>(() => getAuditLog(), []);
  const complianceRes = useResource<ComplianceReadiness>(() => getCompliance(), []);
  const [search, setSearch] = React.useState("");

  // `/api/audit` answers a page, not a bare array. Reading `.items` is what
  // keeps this screen from throwing on the first render.
  const entries = React.useMemo<AuditEntry[]>(
    () => entriesRes.data?.items ?? [],
    [entriesRes.data],
  );
  const compliance = complianceRes.data;

  const filtered = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return entries;
    return entries.filter(
      (e) =>
        e.kind.toLowerCase().includes(q) ||
        JSON.stringify(e.payload).toLowerCase().includes(q),
    );
  }, [entries, search]);

  const durableCount = React.useMemo(
    () => entries.filter((e) => e.durable).length,
    [entries],
  );

  return (
    <>
      <Topbar
        title="Audit log"
        subtitle="Decisions on the signed, hash-chained trail. Entries marked 'memory' are operational events that were never signed."
        status={{ label: `${entries.length} entries`, tone: "match" }}
      />
      <div className="flex-1 p-6 space-y-6">
        <DataSourceCallout />
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <ChainIntegrityCard compliance={compliance} loading={complianceRes.loading} />
          <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">Last entry</CardDescription></CardHeader><CardContent className="pt-0"><span className="text-sm font-mono">{entries.length > 0 ? formatDateTime(entries[entries.length - 1].ts) : "—"}</span></CardContent></Card>
          <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">On the signed chain</CardDescription></CardHeader><CardContent className="pt-0"><span className="text-sm font-mono">{entriesRes.loading ? "…" : `${durableCount} / ${entries.length}`}</span><p className="t-meta mt-1 text-muted-foreground">The rest are mirror-only events.</p></CardContent></Card>
        </div>

        <Card>
          <CardHeader className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
            <div>
              <CardTitle className="text-base">Entries</CardTitle>
              <CardDescription>Every audit entry references the previous hash. Tampering breaks the chain.</CardDescription>
            </div>
            <div className="relative">
              <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter by kind or payload…"
                aria-label="Filter audit entries by kind or payload"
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
                ) : filtered.length === 0 ? (
                  <TableRow><TableCell colSpan={5} className="text-center py-12 text-muted-foreground text-sm">No entries match.</TableCell></TableRow>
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
                      <TableCell className="text-[10px] font-mono text-muted-foreground">{e.chain_hash ? `${e.chain_hash.slice(0, 14)}…` : "—"}</TableCell>
                    </TableRow>
                  ))
                )}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>
    </>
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
}: {
  compliance: ComplianceReadiness | null;
  loading: boolean;
}) {
  let icon = <ShieldAlert className="h-5 w-5 text-muted-foreground" aria-hidden />;
  let label = "Checking…";
  let hint = "Reading the chain state from /api/compliance.";

  if (!loading && !compliance) {
    icon = <ShieldAlert className="h-5 w-5 text-muted-foreground" aria-hidden />;
    label = "Unavailable";
    hint = "The custody state could not be read.";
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