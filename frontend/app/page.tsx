"use client";

import * as React from "react";
import { Topbar } from "@/components/topbar";
import { KpiCard } from "@/components/kpi-card";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Separator } from "@/components/ui/separator";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { motion } from "framer-motion";
import { PageTransition, staggerContainer, staggerItem } from "@/components/page-transition";
import { KpiSkeletonStrip, CardSkeleton, TableSkeleton } from "@/components/skeleton-strip";
import { getOverview, getJobs } from "@/lib/api";
import type { JobSummary, ProjectOverview } from "@/lib/types";
import { Database, GitMerge, ShieldCheck, Workflow, FileSpreadsheet, Activity, ArrowRight } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

export default function OverviewPage() {
  const pathname = usePathname();
  const [overview, setOverview] = React.useState<ProjectOverview | null>(null);
  const [jobs, setJobs] = React.useState<JobSummary[]>([]);
  const [loading, setLoading] = React.useState(true);

  React.useEffect(() => {
    let cancelled = false;
    Promise.all([getOverview(), getJobs()]).then(([o, j]) => {
      if (!cancelled) {
        setOverview(o);
        setJobs(j);
        setLoading(false);
      }
    });
    return () => { cancelled = true; };
  }, []);

  if (loading || !overview) {
    return (
      <PageTransition routeKey={pathname}>
        <Topbar title="Project overview" subtitle="Loading…" status={{ label: "loading", tone: "neutral" }} />
        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          <KpiSkeletonStrip />
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <div className="lg:col-span-2"><CardSkeleton rows={6} /></div>
            <CardSkeleton rows={4} />
          </div>
          <TableSkeleton rows={5} cols={6} />
        </div>
      </PageTransition>
    );
  }

  const last = jobs[0];
  const siloCount = overview.silos.length;
  const columns = overview.total_columns;
  const rows = overview.total_rows;
  const match = overview.promotion_counts.MATCH;
  const candidate = overview.promotion_counts.CANDIDATE_LIKELY;
  const totalPairs = match + candidate + overview.promotion_counts.NO + overview.promotion_counts.EXCLUDED + overview.promotion_counts.REDUCED;
  const matchRate = totalPairs ? match / totalPairs : 0;
  const comp = overview.compliance;
  const compScore = (comp.rgpd_score + comp.lopdgdd_score + comp.eu_ai_act_score + comp.ens_media_score) / 4;

  return (
    <PageTransition routeKey={pathname}>
      <Topbar
        title="Project overview"
        subtitle={overview.name}
        status={{ label: last?.status || "idle", tone: last?.status === "succeeded" ? "match" : "neutral" }}
      />
      <div className="flex-1 overflow-y-auto p-6 space-y-6">
        {/* KPI strip — staggered entrance */}
        <motion.div
          variants={staggerContainer}
          initial="hidden"
          animate="show"
          className="grid grid-cols-2 lg:grid-cols-5 gap-4"
        >
          <motion.div variants={staggerItem}>
            <KpiCard label="Silos" value={siloCount} hint="Active data sources" icon={Database} />
          </motion.div>
          <motion.div variants={staggerItem}>
            <KpiCard label="Columns profiled" value={columns} hint="Across all silos" icon={Activity} />
          </motion.div>
          <motion.div variants={staggerItem}>
            <KpiCard label="Rows in scope" value={rows} hint="Σ per silo (capped)" icon={FileSpreadsheet} />
          </motion.div>
          <motion.div variants={staggerItem}>
            <KpiCard label="Matches" value={match} hint={`${(matchRate * 100).toFixed(1)}% match rate`} icon={GitMerge} tone="match" />
          </motion.div>
          <motion.div variants={staggerItem}>
            <KpiCard label="Compliance" value={Math.round(compScore * 100)} suffix="%" hint="RGPD · LOPDGDD · EU AI Act · ENS" icon={ShieldCheck} tone="match" />
          </motion.div>
        </motion.div>

        <motion.div
          variants={staggerContainer}
          initial="hidden"
          animate="show"
          className="grid grid-cols-1 lg:grid-cols-3 gap-6"
        >
          {/* Promotion breakdown */}
          <motion.div variants={staggerItem} className="lg:col-span-2">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Promotion breakdown</CardTitle>
                <CardDescription>Distribution of candidate pairs across the 5 promotion buckets.</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="space-y-4">
                  {(["MATCH", "CANDIDATE_LIKELY", "NO", "REDUCED", "EXCLUDED"] as const).map((k, idx) => {
                    const v = overview.promotion_counts[k];
                    const pct = totalPairs ? v / totalPairs : 0;
                    return (
                      <motion.div
                        key={k}
                        initial={{ opacity: 0, x: -8 }}
                        animate={{ opacity: 1, x: 0 }}
                        transition={{ delay: 0.1 + idx * 0.05, duration: 0.32, ease: [0.22, 1, 0.36, 1] }}
                        className="space-y-1.5"
                      >
                        <div className="flex items-center justify-between text-xs">
                          <Badge variant={k.toLowerCase() as "match" | "candidate" | "neutral" | "reduced" | "excluded"} className="uppercase">{k}</Badge>
                          <span className="font-medium tabular-nums">{v}</span>
                        </div>
                        <Progress value={pct * 100} />
                      </motion.div>
                    );
                  })}
                </div>
              </CardContent>
            </Card>
          </motion.div>

          {/* Compliance readiness */}
          <motion.div variants={staggerItem}>
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Compliance readiness</CardTitle>
                <CardDescription>Designed for (not certified to) the four EU frameworks.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <ComplianceRow label="RGPD" score={comp.rgpd_score} />
                <ComplianceRow label="LOPDGDD" score={comp.lopdgdd_score} />
                <ComplianceRow label="EU AI Act" score={comp.eu_ai_act_score} />
                <ComplianceRow label="ENS-media" score={comp.ens_media_score} />
                <Separator />
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <Check label="Payroll refused" value={comp.payroll_refused} />
                  <Check label="GDPR Art. 9 reduced" value={comp.gdpr_art9_reduced} />
                  <Check label="Audit log signed" value={comp.audit_log_signed} />
                  <Check label="Air-gap enforced" value={comp.air_gap_enforced} />
                  <Check label="SBOM present" value={comp.sbom_present} />
                  <Check label="Chain of custody" value={comp.chain_of_custody_present} />
                </div>
              </CardContent>
            </Card>
          </motion.div>
        </motion.div>

        {/* Last runs */}
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.3, duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
        >
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle className="text-base">Recent runs</CardTitle>
                <CardDescription>Last 5 orchestrator runs on this project.</CardDescription>
              </div>
              <Button variant="outline" size="sm" asChild>
                <Link href="/observability">All runs <ArrowRight className="h-3.5 w-3.5" /></Link>
              </Button>
            </CardHeader>
            <CardContent className="px-0 pt-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Job</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Started</TableHead>
                    <TableHead>Duration</TableHead>
                    <TableHead className="text-right">MATCH</TableHead>
                    <TableHead className="text-right">Pairs</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {jobs.slice(0, 5).map((j, idx) => {
                    const dur = j.started_at && j.finished_at
                      ? `${Math.round((new Date(j.finished_at).getTime() - new Date(j.started_at).getTime()) / 1000)}s`
                      : "—";
                    return (
                      <motion.tr
                        key={j.id}
                        initial={{ opacity: 0, y: 4 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: 0.35 + idx * 0.04, duration: 0.25 }}
                        className="border-b transition-colors hover:bg-muted/50 data-[state=selected]:bg-muted"
                      >
                        <TableCell className="font-mono text-xs">{j.id}</TableCell>
                        <TableCell>
                          <Badge variant={j.status === "succeeded" ? "match" : j.status === "failed" ? "excluded" : "neutral"}>
                            {j.status}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-muted-foreground text-xs">
                          {new Date(j.started_at).toLocaleString()}
                        </TableCell>
                        <TableCell className="text-xs">{dur}</TableCell>
                        <TableCell className="text-right tabular-nums">{j.promotion_counts?.MATCH ?? "—"}</TableCell>
                        <TableCell className="text-right tabular-nums">{j.pair_count ?? "—"}</TableCell>
                      </motion.tr>
                    );
                  })}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </motion.div>

        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ delay: 0.6, duration: 0.4 }}
          className="flex items-center gap-2 text-xs text-muted-foreground"
        >
          <Workflow className="h-3.5 w-3.5" />
          <span>v{overview.version} · EUPL-1.2 · Last run {overview.last_run_at ? new Date(overview.last_run_at).toLocaleString() : "—"}</span>
        </motion.div>
      </div>
    </PageTransition>
  );
}

function ComplianceRow({ label, score }: { label: string; score: number }) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <span className="font-medium">{label}</span>
        <span className="tabular-nums">{(score * 100).toFixed(0)}%</span>
      </div>
      <Progress value={score * 100} />
    </div>
  );
}

function Check({ label, value }: { label: string; value: boolean }) {
  return (
    <div className="flex items-center gap-1.5">
      <motion.span
        initial={{ scale: 0 }}
        animate={{ scale: 1 }}
        transition={{ type: "spring", stiffness: 320, damping: 18 }}
        className={`h-2 w-2 rounded-full ${value ? "bg-[var(--match)]" : "bg-[var(--excluded)]"}`}
      />
      <span className="text-muted-foreground">{label}</span>
    </div>
  );
}