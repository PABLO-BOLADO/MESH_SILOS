"use client";

import * as React from "react";
import { Topbar } from "@/components/topbar";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { getJobs } from "@/lib/api";
import type { JobSummary } from "@/lib/types";
import { Activity, AlertCircle, Clock } from "lucide-react";

export default function ObservabilityPage() {
  const [jobs, setJobs] = React.useState<JobSummary[]>([]);
  const [loading, setLoading] = React.useState(true);

  React.useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getJobs().then((j) => { if (!cancelled) { setJobs(j); setLoading(false); } });
    return () => { cancelled = true; };
  }, []);

  const succeeded = jobs.filter((j) => j.status === "succeeded").length;
  const failed = jobs.filter((j) => j.status === "failed").length;
  const avgDur = (() => {
    const dur = jobs
      .filter((j) => j.started_at && j.finished_at)
      .map((j) => (new Date(j.finished_at!).getTime() - new Date(j.started_at).getTime()) / 1000);
    if (dur.length === 0) return 0;
    return dur.reduce((a, b) => a + b, 0) / dur.length;
  })();

  return (
    <>
      <Topbar
        title="Observability"
        subtitle="Job runs, durations, failures. Operator-first."
        status={{ label: `${jobs.length} jobs`, tone: failed > 0 ? "excluded" : "match" }}
      />
      <div className="flex-1 p-6 space-y-6">
        <div className="grid grid-cols-3 gap-4">
          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="text-xs uppercase tracking-wider flex items-center gap-1.5"><Activity className="h-3 w-3" />Succeeded</CardDescription>
            </CardHeader>
            <CardContent className="pt-0"><span className="text-3xl font-semibold tabular-nums text-[var(--match)]">{succeeded}</span></CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="text-xs uppercase tracking-wider flex items-center gap-1.5"><AlertCircle className="h-3 w-3" />Failed</CardDescription>
            </CardHeader>
            <CardContent className="pt-0"><span className="text-3xl font-semibold tabular-nums text-[var(--excluded)]">{failed}</span></CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="text-xs uppercase tracking-wider flex items-center gap-1.5"><Clock className="h-3 w-3" />Avg duration</CardDescription>
            </CardHeader>
            <CardContent className="pt-0"><span className="text-3xl font-semibold tabular-nums">{avgDur.toFixed(1)}s</span></CardContent>
          </Card>
        </div>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">All runs</CardTitle>
            <CardDescription>Newest first.</CardDescription>
          </CardHeader>
          <CardContent className="px-0 pt-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-32">Job</TableHead>
                  <TableHead className="w-24">Status</TableHead>
                  <TableHead>Started</TableHead>
                  <TableHead>Finished</TableHead>
                  <TableHead className="text-right">Pairs</TableHead>
                  <TableHead className="text-right">MATCH</TableHead>
                  <TableHead>Error</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading ? (
                  <TableRow><TableCell colSpan={7} className="text-center py-12 text-muted-foreground text-sm">Loading…</TableCell></TableRow>
                ) : jobs.length === 0 ? (
                  <TableRow><TableCell colSpan={7} className="text-center py-12 text-muted-foreground text-sm">No runs yet.</TableCell></TableRow>
                ) : (
                  jobs.map((j) => (
                    <TableRow key={j.id}>
                      <TableCell className="font-mono text-xs">{j.id}</TableCell>
                      <TableCell>
                        <Badge variant={j.status === "succeeded" ? "match" : j.status === "failed" ? "excluded" : "neutral"} className="text-[9px]">{j.status}</Badge>
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">{new Date(j.started_at).toLocaleString()}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">{j.finished_at ? new Date(j.finished_at).toLocaleString() : "—"}</TableCell>
                      <TableCell className="text-right tabular-nums">{j.pair_count ?? "—"}</TableCell>
                      <TableCell className="text-right tabular-nums">{j.promotion_counts?.MATCH ?? "—"}</TableCell>
                      <TableCell className="text-xs">
                        {j.error_code && <code className="text-[var(--excluded)] font-mono">[{j.error_code}]</code>}
                        {j.error_message && <span className="text-muted-foreground ml-2">{j.error_message}</span>}
                      </TableCell>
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