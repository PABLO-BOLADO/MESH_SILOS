"use client";

import * as React from "react";
import { motion } from "framer-motion";
import { PageShell } from "@/components/page-shell";
import { staggerContainer, staggerItem } from "@/components/page-transition";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { TableSkeleton } from "@/components/skeleton-strip";
import { CountUp } from "@/components/count-up";
import { getJobs } from "@/lib/api";
import type { JobSummary } from "@/lib/types";
import { Activity, AlertCircle, Clock, RefreshCw } from "lucide-react";

export default function ObservabilityPage() {
  const [jobs, setJobs] = React.useState<JobSummary[] | null>(null);
  const [autoRefresh, setAutoRefresh] = React.useState(false);

  const reload = React.useCallback(async () => {
    const j = await getJobs();
    setJobs(j);
  }, []);

  React.useEffect(() => { reload(); }, [reload]);

  React.useEffect(() => {
    if (!autoRefresh) return;
    const id = setInterval(reload, 5000);
    return () => clearInterval(id);
  }, [autoRefresh, reload]);

  const list = jobs ?? [];
  const succeeded = list.filter((j) => j.status === "succeeded").length;
  const failed = list.filter((j) => j.status === "failed").length;
  const avgDur = (() => {
    const dur = list
      .filter((j) => j.started_at && j.finished_at)
      .map((j) => (new Date(j.finished_at!).getTime() - new Date(j.started_at).getTime()) / 1000);
    if (dur.length === 0) return 0;
    return dur.reduce((a, b) => a + b, 0) / dur.length;
  })();

  return (
    <PageShell
      title="Observability"
      subtitle="Job runs, durations, failures. Operator-first."
      status={{ label: `${list.length} jobs`, tone: failed > 0 ? "excluded" : "match" }}
    >
      <div className="flex justify-end gap-2">
        <Button variant="outline" size="sm" onClick={() => setAutoRefresh((v) => !v)}>
          {autoRefresh ? "Stop auto-refresh" : "Auto-refresh (5 s)"}
        </Button>
        <motion.div whileHover={{ scale: 1.03 }} whileTap={{ scale: 0.97 }}>
          <Button variant="outline" size="sm" onClick={reload}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        </motion.div>
      </div>

      <motion.div variants={staggerContainer} initial="hidden" animate="show"
                  className="grid grid-cols-3 gap-4">
        <motion.div variants={staggerItem}>
          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="text-xs uppercase tracking-wider flex items-center gap-1.5">
                <Activity className="h-3 w-3" />Succeeded
              </CardDescription>
            </CardHeader>
            <CardContent className="pt-0">
              <span className="text-3xl font-semibold tabular-nums text-[var(--match)]">
                <CountUp value={succeeded} />
              </span>
            </CardContent>
          </Card>
        </motion.div>
        <motion.div variants={staggerItem}>
          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="text-xs uppercase tracking-wider flex items-center gap-1.5">
                <AlertCircle className="h-3 w-3" />Failed
              </CardDescription>
            </CardHeader>
            <CardContent className="pt-0">
              <span className="text-3xl font-semibold tabular-nums text-[var(--excluded)]">
                <CountUp value={failed} />
              </span>
            </CardContent>
          </Card>
        </motion.div>
        <motion.div variants={staggerItem}>
          <Card>
            <CardHeader className="pb-2">
              <CardDescription className="text-xs uppercase tracking-wider flex items-center gap-1.5">
                <Clock className="h-3 w-3" />Avg duration
              </CardDescription>
            </CardHeader>
            <CardContent className="pt-0">
              <span className="text-3xl font-semibold tabular-nums">
                <CountUp value={Math.round(avgDur * 10) / 10} decimals={1} suffix=" s" />
              </span>
            </CardContent>
          </Card>
        </motion.div>
      </motion.div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">All runs</CardTitle>
          <CardDescription>Newest first.</CardDescription>
        </CardHeader>
        <CardContent className="px-0 pt-0">
          {jobs === null ? (
            <div className="p-6"><TableSkeleton rows={5} cols={7} /></div>
          ) : list.length === 0 ? (
            <div className="text-center py-12 text-muted-foreground text-sm">
              No runs yet. Click <strong>Run weave</strong> in the topbar.
            </div>
          ) : (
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
                {list.map((j, idx) => (
                  <motion.tr
                    key={j.id}
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ delay: Math.min(idx * 0.02, 0.4), duration: 0.2 }}
                    className="border-b transition-colors hover:bg-muted/50"
                  >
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
                  </motion.tr>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </PageShell>
  );
}