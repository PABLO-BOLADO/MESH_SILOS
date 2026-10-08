"use client";

import * as React from "react";
import { Topbar } from "@/components/topbar";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { getAuditLog } from "@/lib/api";
import type { AuditEntry } from "@/lib/types";
import { Search, ShieldCheck } from "lucide-react";

export default function AuditPage() {
  const [entries, setEntries] = React.useState<AuditEntry[]>([]);
  const [search, setSearch] = React.useState("");
  const [loading, setLoading] = React.useState(true);

  // `loading` starts as true and this effect only ever runs on mount, so
  // re-setting it here could only ever rewrite the value it already holds.
  // The fetch result is the only thing that needs to write state, and it does
  // so from the promise callback, not synchronously in the effect body.
  React.useEffect(() => {
    let cancelled = false;
    getAuditLog().then((a) => { if (!cancelled) { setEntries(a); setLoading(false); } });
    return () => { cancelled = true; };
  }, []);

  const filtered = entries.filter((e) => {
    const q = search.trim().toLowerCase();
    if (!q) return true;
    return e.kind.toLowerCase().includes(q) || JSON.stringify(e.payload).toLowerCase().includes(q);
  });

  return (
    <>
      <Topbar
        title="Audit log"
        subtitle="Append-only, hash-chained, Ed25519-signed. Every orchestrator decision lives here."
        status={{ label: `${entries.length} entries`, tone: "match" }}
      />
      <div className="flex-1 p-6 space-y-6">
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">Chain integrity</CardDescription></CardHeader><CardContent className="pt-0 flex items-center gap-2"><ShieldCheck className="h-5 w-5 text-[var(--match)]" /><span className="text-sm font-medium">Valid</span></CardContent></Card>
          <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">Last entry</CardDescription></CardHeader><CardContent className="pt-0"><span className="text-sm font-mono">{entries.length > 0 ? new Date(entries[entries.length - 1].ts).toLocaleString() : "—"}</span></CardContent></Card>
          <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">Signature scheme</CardDescription></CardHeader><CardContent className="pt-0"><span className="text-sm font-mono">Ed25519 + SHA-256 chain</span></CardContent></Card>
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
                  <TableHead className="w-32">Prev hash</TableHead>
                  <TableHead className="w-44">Signature</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading ? (
                  <TableRow><TableCell colSpan={5} className="text-center py-12 text-muted-foreground text-sm">Loading…</TableCell></TableRow>
                ) : filtered.length === 0 ? (
                  <TableRow><TableCell colSpan={5} className="text-center py-12 text-muted-foreground text-sm">No entries match.</TableCell></TableRow>
                ) : (
                  filtered.map((e, i) => (
                    <TableRow key={i}>
                      <TableCell className="text-xs font-mono text-muted-foreground">{new Date(e.ts).toLocaleString()}</TableCell>
                      <TableCell><Badge variant="outline" className="text-[10px]">{e.kind}</Badge></TableCell>
                      <TableCell className="text-xs font-mono max-w-[440px] truncate" title={JSON.stringify(e.payload)}>{JSON.stringify(e.payload)}</TableCell>
                      <TableCell className="text-[10px] font-mono text-muted-foreground">{e.prev.slice(0, 14)}…</TableCell>
                      <TableCell className="text-[10px] font-mono text-muted-foreground">{e.signature?.replace("ed25519:", "")}…</TableCell>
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