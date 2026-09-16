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
import { getOverview, getJobs } from "@/lib/api";
import type { JobSummary, ProjectOverview } from "@/lib/types";
import { Database, GitMerge, ShieldCheck, Workflow, FileSpreadsheet, Activity, ArrowRight } from "lucide-react";
import Link from "next/link";

export default function OverviewPage() {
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
      <>
        <Topbar title="Project overview" subtitle="Loading…" status={{ label: "loading", tone: "neutral" }} />
        <div className="flex-1 grid place-items-center text-muted-foreground text-sm">
          Loading project state…
        </div>
      </>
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
    <>
      <Topbar
        title="Project overview"
        subtitle={overview.name}
        status={{ label: last?.status || "idle", tone: last?.status === "succeeded" ? "match" : "neutral" }}
      />
      <div className="flex-1 overflow-y-auto p-6 space-y-6">
        {/* KPI strip */}
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
          <KpiCard label="Silos" value={siloCount} hint="Active data sources" icon={Database} />
          <KpiCard label="Columns profiled" value={columns.toLocaleString()} hint="Across all silos" icon={Activity} />
          <KpiCard label="Rows in scope" value={rows.toLocaleString()} hint="Σ per silo (capped)" icon={FileSpreadsheet} />
          <KpiCard label="Matches" value={match} hint={`${(matchRate * 100).toFixed(1)}% match rate`} icon={GitMerge} tone="match" />
          <KpiCard label="Compliance" value={`${(compScore * 100).toFixed(0)}%`} hint="RGPD · LOPDGDD · EU AI Act · ENS" icon={ShieldCheck} tone="match" />
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Promotion breakdown */}
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">Promotion breakdown</CardTitle>
              <CardDescription>Distribution of candidate pairs across the 5 promotion buckets.</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="space-y-4">
                {(["MATCH", "CANDIDATE_LIKELY", "NO", "REDUCED", "EXCLUDED"] as const).map((k) => {
                  const v = overview.promotion_counts[k];
                  const pct = totalPairs ? v / totalPairs : 0;
                  return (
                    <div key={k} className="space-y-1.5">
                      <div className="flex items-center justify-between text-xs">
                        <Badge variant={k.toLowerCase() as "match" | "candidate" | "neutral" | "reduced" | "excluded"} className="uppercase">{k}</Badge>
                        <span className="font-medium tabular-nums">{v}</span>
                      </div>
                      <Progress value={pct * 100} />
                    </div>
                  );
                })}
              </div>
            </CardContent>
          </Card>

          {/* Compliance readiness */}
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
        </div>

        {/* Last runs */}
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
                {jobs.slice(0, 5).map((j) => {
                  const dur = j.started_at && j.finished_at
                    ? `${Math.round((new Date(j.finished_at).getTime() - new Date(j.started_at).getTime()) / 1000)}s`
                    : "—";
                  return (
                    <TableRow key={j.id}>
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
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </CardContent>
        </Card>

        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <Workflow className="h-3.5 w-3.5" />
          <span>v{overview.version} · EUPL-1.2 · Last run {overview.last_run_at ? new Date(overview.last_run_at).toLocaleString() : "—"}</span>
        </div>
      </div>
    </>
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
      <span
        className={`h-2 w-2 rounded-full ${value ? "bg-[var(--match)]" : "bg-[var(--excluded)]"}`}
      />
      <span className="text-muted-foreground">{label}</span>
    </div>
  );
}