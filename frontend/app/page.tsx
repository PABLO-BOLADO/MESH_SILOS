"use client";

/**
 * Overview — the hub of the OPERATIONS layer.
 *
 * Shape: five oversized numbers first (the steward's whole question is
 * "how much is matched?"), then the promotion distribution, then the last run.
 * Compliance scores are demoted to a compact block — on this page they are
 * context, not the subject. The full regulatory view lives in layer 2.
 */

import * as React from "react";
import Link from "next/link";
import { motion } from "framer-motion";
import {
  Activity,
  ArrowRight,
  Database,
  FileSpreadsheet,
  GitMerge,
  ShieldCheck,
  Waypoints,
} from "lucide-react";

import { PageShell } from "@/components/page-shell";
import { staggerContainer, staggerItem } from "@/components/page-transition";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Metric, MetricGrid } from "@/components/ui/metric";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { DataSourceCallout } from "@/components/data-source-notice";
import { useResource } from "@/components/use-resource";
import { CountUp } from "@/components/count-up";
import { getOverview } from "@/lib/api";
import { getJobsVerified } from "@/lib/verified-api";
import { PROMO_TONE, type VerdictTone } from "@/lib/evidence";
import { formatDateTime, formatDuration } from "@/lib/time";
import type { JobSummary, PromotionCounts } from "@/lib/types";
import { cn } from "@/lib/utils";

/**
 * Display order for the breakdown: the classes that need a decision first.
 *
 * The *order* is this page's choice, so it lives here. The badge *tone* per
 * verdict does not — it is imported above, because it is a shared label and
 * a verdict must not be green on one screen and grey on another.
 */
const PROMOTIONS = ["MATCH", "CANDIDATE_LIKELY", "REDUCED", "NO", "EXCLUDED"] as const;

type PromoVariant = VerdictTone;

export default function OverviewPage() {
  const overview = useResource<Awaited<ReturnType<typeof getOverview>>>(
    () => getOverview(),
    [],
  );
  // The run history is read with a read that rejects, not with `getJobs`.
  // `getJobs` answers with the demo fixture when the read fails and does not
  // say so, and this page states a verdict about a run — the green "succeeded"
  // badge in the table below and the status pill in the header. A verdict
  // cannot come from a fixture, so the read has to be able to fail.
  const jobs = useResource<JobSummary[]>(() => getJobsVerified(), []);

  const loading = overview.loading || jobs.loading;
  // The overview and the run history are two reads, and they fail
  // independently: a failed run history says nothing about the overview, so
  // it is reported in the card that draws it instead of replacing the page.
  const error = overview.error;

  const o = overview.data;
  const jobList = jobs.data ?? [];

  const totals: PromotionCounts | null = o
    ? (() => {
      const c = o.promotion_counts;
      const total = c.MATCH + c.CANDIDATE_LIKELY + c.NO + c.EXCLUDED + c.REDUCED;
      return total ? c : null;
    })()
    : null;
  const pairTotal = totals
    ? totals.MATCH + totals.CANDIDATE_LIKELY + totals.NO + totals.EXCLUDED + totals.REDUCED
    : 0;

  // Lifetime figures, kept visibly separate from the bars above. `undefined`
  // on a backend too old to send them, in which case the note is simply not
  // rendered rather than being filled in with a guess.
  const runsCounted = o?.runs_counted ?? 1;
  const cumulativeTotal = o?.promotion_counts_cumulative
    ? Object.values(o.promotion_counts_cumulative).reduce((a, b) => a + b, 0)
    : null;

  const lastJob = jobList[0];
  const statusTone: PromoVariant =
    lastJob?.status === "succeeded"
      ? "match"
      : lastJob?.status === "failed"
        ? "excluded"
        : "neutral";

  return (
    <PageShell
      reads={["/api/overview", "/api/jobs"]}
      title="Project overview"
      subtitle={o ? o.name : "Everything the orchestrator currently knows."}
      status={
        loading
          ? { label: "loading", tone: "neutral" }
          : jobs.error
            ? { label: "not read", tone: "neutral" }
            : { label: lastJob?.status ?? "idle", tone: statusTone }
      }
    >
      <DataSourceCallout />

      {error ? (
        <ErrorState
          title="Could not read the project overview"
          message={error}
          onRetry={() => {
            overview.reload();
            jobs.reload();
          }}
        />
      ) : loading ? (
        <div className="grid gap-6 lg:grid-cols-[1.6fr_1fr]">
          <SkeletonTable rows={6} cols={3} />
          <SkeletonTable rows={6} cols={2} />
        </div>
      ) : !o ? (
        <EmptyState title="No project loaded" description="Register a silo to get started." />
      ) : (
        <>
          <MetricGrid cols={5}>
            <Metric
              size="lg"
              label="Silos"
              value={<CountUp value={o.silos.length} />}
              hint="registered sources"
              icon={Database}
            />
            <Metric
              size="lg"
              label="Columns"
              value={<CountUp value={o.total_columns} />}
              hint="profiled"
              icon={Waypoints}
            />
            <Metric
              size="lg"
              label="Rows"
              value={<CountUp value={o.total_rows} />}
              hint="scanned per silo"
              icon={FileSpreadsheet}
            />
            <Metric
              size="lg"
              label="Matches"
              tone="match"
              value={<CountUp value={o.promotion_counts.MATCH} />}
              hint={
                pairTotal
                  ? `${((o.promotion_counts.MATCH / pairTotal) * 100).toFixed(1)}% of ${pairTotal.toLocaleString()} pairs, last run`
                  : "no pairs yet"
              }
              icon={GitMerge}
            />
            <Metric
              size="lg"
              label="Needs review"
              tone={o.promotion_counts.CANDIDATE_LIKELY > 0 ? "attention" : "neutral"}
              value={<CountUp value={o.promotion_counts.CANDIDATE_LIKELY} />}
              hint="awaiting your decision"
              icon={Activity}
            />
          </MetricGrid>

          <motion.div
            variants={staggerContainer}
            initial="hidden"
            animate="show"
            className="grid gap-6 lg:grid-cols-[1.6fr_1fr]"
          >
            <motion.div variants={staggerItem}>
              <Card className="h-full">
                <CardHeader>
                  <CardTitle>Promotion breakdown</CardTitle>
                  <p className="t-meta text-muted-foreground">
                    How the last run&rsquo;s candidate pairs ended up
                    classified — the same pair set the Crosswalk and the review
                    queue show.
                  </p>
                </CardHeader>
                <CardContent className="space-y-3.5">
                  {PROMOTIONS.map((key, idx) => {
                    const value = o.promotion_counts[key];
                    const pct = pairTotal ? (value / pairTotal) * 100 : 0;
                    return (
                      <motion.div
                        key={key}
                        initial={{ opacity: 0, x: -6 }}
                        animate={{ opacity: 1, x: 0 }}
                        transition={{
                          delay: 0.06 * idx,
                          duration: 0.3,
                          ease: [0.22, 1, 0.36, 1],
                        }}
                        className="space-y-1.5"
                      >
                        <div className="flex items-center justify-between gap-3">
                          <Badge variant={PROMO_TONE[key]} size="sm" className="t-mono">
                            {key}
                          </Badge>
                          <span className="t-mono text-muted-foreground">
                            {value.toLocaleString()} · {pct.toFixed(1)}%
                          </span>
                        </div>
                        <Progress value={pct} className="h-1.5" label={`${key} share of promoted pairs`} />
                      </motion.div>
                    );
                  })}

                  {/*
                    The cumulative figure is deliberately shown here rather
                    than merged into the bars. Each run re-scores the same
                    columns, so it is larger than the crosswalk by design, and
                    printing it unlabelled is how this page used to contradict
                    every other screen.
                  */}
                  {runsCounted > 1 && cumulativeTotal !== null && (
                    <p className="t-meta border-t border-[var(--hairline)] pt-3 text-muted-foreground">
                      The bars are the last run. Across all{" "}
                      {runsCounted.toLocaleString()} runs this process has made,
                      the orchestrator scored{" "}
                      <span className="t-mono">
                        {cumulativeTotal.toLocaleString()}
                      </span>{" "}
                      pair-verdicts in total — a larger number on purpose, since
                      every run re-scores the same columns. It counts work
                      done, not pairs found.
                    </p>
                  )}
                </CardContent>
              </Card>
            </motion.div>

            <motion.div variants={staggerItem}>
              <Card tone="well" className="h-full">
                <CardHeader>
                  <CardTitle>What to do next</CardTitle>
                  <p className="t-meta text-muted-foreground">
                    The operational path, in order.
                  </p>
                </CardHeader>
                <CardContent>
                  <ol className="space-y-2">
                    <NextStep
                      step={1}
                      href="/silos"
                      label="Confirm the sources"
                      detail={`${o.silos.length} silo${o.silos.length === 1 ? "" : "s"} · ${o.total_columns.toLocaleString()} columns profiled`}
                    />
                    <NextStep
                      step={2}
                      href="/map"
                      label="Inspect the evidence"
                      detail="Trace any node back to the pairs that produced it"
                    />
                    <NextStep
                      step={3}
                      href="/review"
                      label="Clear the queue"
                      detail={`${o.promotion_counts.CANDIDATE_LIKELY} pair${o.promotion_counts.CANDIDATE_LIKELY === 1 ? "" : "s"} the orchestrator would not commit on`}
                    />
                    <NextStep
                      step={4}
                      href="/results"
                      label="Export the crosswalk"
                      detail="CSV or JSON, for the BI layer"
                    />
                  </ol>

                  <div className="mt-5 border-t pt-4">
                    <div className="flex items-center gap-2">
                      <ShieldCheck aria-hidden className="h-3.5 w-3.5 text-muted-foreground" />
                      <span className="t-label text-muted-foreground">
                        Compliance readiness
                      </span>
                      <span className="t-mono ml-auto">
                        {Math.round(
                          ((o.compliance.rgpd_score +
                            o.compliance.lopdgdd_score +
                            o.compliance.eu_ai_act_score +
                            o.compliance.ens_media_score) /
                            4) *
                          100,
                        )}
                        %
                      </span>
                    </div>
                    <Button variant="ghost" size="sm" className="mt-1.5 h-7 px-1.5" asChild>
                      <Link href="/compliance">
                        Open the governance layer
                        <ArrowRight aria-hidden className="h-3.5 w-3.5" />
                      </Link>
                    </Button>
                  </div>
                </CardContent>
              </Card>
            </motion.div>
          </motion.div>

          <Card>
            <CardHeader className="flex-row items-center justify-between gap-3">
              <div>
                <CardTitle>Recent runs</CardTitle>
                <p className="t-meta text-muted-foreground">
                  {jobs.error
                    ? "The run history was not read, so no run is shown."
                    : `Last ${Math.min(5, jobList.length)} orchestrator runs on this project.`}
                </p>
              </div>
              <Button variant="outline" size="sm" asChild>
                <Link href="/observability">
                  All runs
                  <ArrowRight aria-hidden className="h-3.5 w-3.5" />
                </Link>
              </Button>
            </CardHeader>
            <CardContent className="px-0 pb-0 pt-0">
              {jobs.error ? (
                <div className="px-5 pb-5">
                  <ErrorState
                    title="The run history could not be read"
                    message={
                      <>
                        {jobs.error} This is a failed read, not an empty run
                        history: nothing here says whether a run succeeded.
                      </>
                    }
                    onRetry={jobs.reload}
                  />
                </div>
              ) : jobList.length === 0 ? (
                <div className="px-5 pb-5">
                  <EmptyState
                    compact
                    icon={Activity}
                    title="No runs recorded yet"
                    description="Start a weave from the top bar to generate the first crosswalk."
                  />
                </div>
              ) : (
                <Table density="compact">
                  <TableHeader>
                    <TableRow>
                      <TableHead className="pl-5">Job</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Started</TableHead>
                      <TableHead className="text-right">Duration</TableHead>
                      <TableHead className="text-right">Pairs</TableHead>
                      <TableHead className="pr-5 text-right">MATCH</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {jobList.slice(0, 5).map((j) => (
                      <TableRow key={j.id}>
                        <TableCell className="t-mono pl-5">{j.id}</TableCell>
                        <TableCell>
                          <Badge
                            size="sm"
                            variant={
                              j.status === "succeeded"
                                ? "match"
                                : j.status === "failed"
                                  ? "excluded"
                                  : "neutral"
                            }
                          >
                            {j.status}
                          </Badge>
                        </TableCell>
                        <TableCell className="t-mono text-muted-foreground">
                          {formatDateTime(j.started_at)}
                        </TableCell>
                        <TableCell className="t-mono text-right text-muted-foreground">
                          {j.started_at && j.finished_at
                            ? formatDuration(j.started_at, j.finished_at)
                            : "—"}
                        </TableCell>
                        <TableCell className="t-mono text-right">
                          {j.pair_count?.toLocaleString() ?? "—"}
                        </TableCell>
                        <TableCell className="t-mono pr-5 text-right">
                          {j.promotion_counts?.MATCH?.toLocaleString() ?? "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>

          <p className="t-mono flex flex-wrap items-center gap-x-2 text-muted-foreground">
            <span>v{o.version}</span>
            <span aria-hidden>·</span>
            <span>EUPL-1.2</span>
            <span aria-hidden>·</span>
            <span>
              Last run {formatDateTime(o.last_run_at)}{" "}
            </span>
          </p>
        </>
      )}
    </PageShell>
  );
}

function NextStep({
  step,
  href,
  label,
  detail,
}: {
  step: number;
  href: string;
  label: string;
  detail: string;
}) {
  return (
    <li>
      <Link
        href={href}
        className={cn(
          "group flex items-start gap-3 rounded-md px-2 py-2 -mx-2 transition-colors",
          "hover:bg-surface-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
        )}
      >
        <span
          aria-hidden
          className="t-mono mt-px flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-surface-1 text-muted-foreground group-hover:bg-primary group-hover:text-primary-foreground"
        >
          {step}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium leading-tight group-hover:text-primary">
            {label}
          </span>
          <span className="t-meta block truncate text-muted-foreground">
            {detail}
          </span>
        </span>
        <ArrowRight
          aria-hidden
          className="mt-1 h-3.5 w-3.5 shrink-0 text-muted-foreground/60 transition-transform group-hover:translate-x-0.5"
        />
      </Link>
    </li>
  );
}