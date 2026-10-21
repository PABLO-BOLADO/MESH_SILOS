"use client";

/**
 * Observability — GOVERNANCE layer.
 *
 * Dense by design: the operator of this screen is looking for a failure, not
 * browsing. Compact rows, mono timestamps, no decorative motion, and the
 * status distribution stated as a proportion so an anomaly is readable at a
 * glance. Read-only: nothing here mutates a job.
 */

import * as React from "react";
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Clock,
  RefreshCw,
} from "lucide-react";

import { PageShell } from "@/components/page-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyRow } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Metric, MetricGrid } from "@/components/ui/metric";
import { SkeletonTable } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { DataSourceCallout } from "@/components/data-source-notice";
import { useDataSource } from "@/components/data-source-provider";
import { useResource } from "@/components/use-resource";
import { CountUp } from "@/components/count-up";
import { getJobsVerified } from "@/lib/verified-api";
import { formatDateTime, formatDuration, secondsBetween } from "@/lib/time";
import type { JobSummary } from "@/lib/types";
import catalogue from "@/lib/i18n/routes/observability.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";

type StatusVariant = "match" | "excluded" | "candidate" | "neutral";

function statusVariant(status: JobSummary["status"]): StatusVariant {
  if (status === "succeeded") return "match";
  if (status === "failed") return "excluded";
  if (status === "running") return "candidate";
  return "neutral";
}

registerCatalogue("observability", catalogue);

export default function ObservabilityPage() {
  const { t } = useI18n();
  // A read that rejects, not `getJobs`. `getJobs` answers with the demo
  // fixture when the read fails and does not say so, and every figure on this
  // screen is a claim about runs that were measured: how many succeeded, how
  // many failed, how long they took. The badge above the tiles was already
  // gated on the source being unverified while the tiles printed numbers
  // anyway; here the read itself can fail, and the screen says so.
  const res = useResource<JobSummary[]>(() => getJobsVerified(), []);
  const { unverified } = useDataSource();
  const [autoRefresh, setAutoRefresh] = React.useState(false);

  React.useEffect(() => {
    if (!autoRefresh) return;
    const id = setInterval(res.reload, 5000);
    return () => clearInterval(id);
  }, [autoRefresh, res.reload]);

  const list = React.useMemo(() => res.data ?? [], [res.data]);

  /**
   * A failed read is not an empty run history, and an unverified source is
   * not a measurement either. The tiles below are claims about runs, so they
   * print a figure only when the read answered and the source is verified.
   */
  const readFailed = Boolean(res.error);
  const unmeasured = (
    <span className="text-sm font-mono text-muted-foreground">
      {readFailed ? t("app.observability.status.notRead") : t("common.unverified")}
    </span>
  );
  const quotable = !readFailed && !unverified;

  const stats = React.useMemo(() => {
    const succeeded = list.filter((j) => j.status === "succeeded").length;
    const failed = list.filter((j) => j.status === "failed").length;
    const durations = list
      .filter((j) => j.started_at && j.finished_at)
      .map((j) => secondsBetween(j.started_at, j.finished_at) ?? 0);
    const avg = durations.length
      ? durations.reduce((a, b) => a + b, 0) / durations.length
      : 0;
    const last = list[0];
    return {
      succeeded,
      failed,
      running: list.filter((j) => j.status === "running").length,
      avg,
      lastAt: last?.started_at ?? null,
      totalPairs: list.reduce((a, j) => a + (j.pair_count ?? 0), 0),
    };
  }, [list]);

  return (
    <PageShell
      reads={["/api/jobs"]}
      title={t("app.observability.title")}
      subtitle={t("app.observability.subtitle")}
      status={
        res.loading
          ? { label: t("app.observability.status.loading"), tone: "neutral" }
          : readFailed
            ? { label: t("app.observability.status.notRead"), tone: "neutral" }
            : unverified
              ? { label: t("common.unverified"), tone: "neutral" }
              : {
                label:
                  list.length === 1
                    ? t("app.observability.status.runs.one", { count: list.length })
                    : t("app.observability.status.runs.many", { count: list.length }),
                tone: stats.failed > 0 ? "excluded" : list.length ? "match" : "neutral",
              }
      }
      showRunWeave={false}
      eyebrow={t("app.observability.eyebrow")}
    >
      <DataSourceCallout />

      <MetricGrid cols={5}>
        <Metric
          size="sm"
          label={t("app.observability.metric.succeeded")}
          tone={quotable ? "match" : "neutral"}
          value={quotable ? <CountUp value={stats.succeeded} /> : unmeasured}
          icon={CheckCircle2}
          rule={false}
        />
        <Metric
          size="sm"
          label={t("app.observability.metric.failed")}
          tone={quotable && stats.failed ? "excluded" : "neutral"}
          value={quotable ? <CountUp value={stats.failed} /> : unmeasured}
          icon={AlertCircle}
        />
        <Metric
          size="sm"
          label={t("app.observability.metric.running")}
          tone={quotable && stats.running ? "candidate" : "neutral"}
          value={quotable ? <CountUp value={stats.running} /> : unmeasured}
          icon={Activity}
        />
        <Metric
          size="sm"
          label={t("app.observability.metric.avgDuration")}
          value={
            quotable ? (
              <CountUp value={Math.round(stats.avg * 10) / 10} decimals={1} suffix=" s" />
            ) : (
              unmeasured
            )
          }
          icon={Clock}
          rule={false}
        />
        <Metric
          size="sm"
          label={t("app.observability.metric.pairs")}
          value={quotable ? stats.totalPairs.toLocaleString() : unmeasured}
          rule={false}
        />
      </MetricGrid>

      <Card>
        <CardHeader className="flex-row flex-wrap items-center justify-between gap-3 pb-3">
          <div>
            <CardTitle>{t("app.observability.runs.title")}</CardTitle>
            <p className="t-meta text-muted-foreground">
              {readFailed
                ? t("app.observability.runs.notRead")
                : t("app.observability.runs.newestFirst", {
                    date: formatDateTime(stats.lastAt),
                  })}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setAutoRefresh((v) => !v)}
              aria-pressed={autoRefresh}
            >
              {autoRefresh
                ? t("app.observability.autoRefresh.off")
                : t("app.observability.autoRefresh.on")}
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={res.reload}
              disabled={res.loading}
            >
              <RefreshCw
                aria-hidden
                className={res.loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"}
              />
              {t("common.refresh")}
            </Button>
          </div>
        </CardHeader>

        <CardContent className="px-0 pb-0 pt-0">
          {res.error ? (
            <div className="px-5 pb-5">
              <ErrorState
                title={t("app.observability.error.title")}
                message={
                  <>
                    {/* The error is the backend's own message, in English: it is
                        quoted, so it declares its language. */}
                    <span lang="en">{res.error}</span>{" "}
                    {t("app.observability.error.body")}
                  </>
                }
                onRetry={res.reload}
              />
            </div>
          ) : res.loading ? (
            <div className="px-5 pb-5">
              <SkeletonTable rows={8} cols={7} />
            </div>
          ) : (
            <Table density="compact">
              <TableHeader>
                <TableRow>
                  <TableHead className="pl-5">{t("app.observability.table.job")}</TableHead>
                  <TableHead>{t("app.observability.table.status")}</TableHead>
                  <TableHead>{t("app.observability.table.started")}</TableHead>
                  <TableHead>{t("app.observability.table.finished")}</TableHead>
                  <TableHead className="text-right">{t("app.observability.table.duration")}</TableHead>
                  <TableHead className="text-right">{t("app.observability.table.pairs")}</TableHead>
                  <TableHead className="pr-5">{t("app.observability.table.error")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.length === 0 ? (
                  <EmptyRow
                    colSpan={7}
                    title={t("app.observability.empty.title")}
                    description={t("app.observability.empty.description")}
                  />
                ) : (
                  list.map((j) => {
                    const dur =
                      j.started_at && j.finished_at
                        ? formatDuration(j.started_at, j.finished_at)
                        : "—";
                    return (
                      <TableRow key={j.id}>
                        <TableCell className="t-mono pl-5">{j.id}</TableCell>
                        <TableCell>
                          <Badge size="sm" variant={statusVariant(j.status)}>
                            {j.status}
                          </Badge>
                        </TableCell>
                        <TableCell className="t-mono text-muted-foreground">
                          {formatDateTime(j.started_at)}
                        </TableCell>
                        <TableCell className="t-mono text-muted-foreground">
                          {j.finished_at
                            ? formatDateTime(j.finished_at)
                            : "—"}
                        </TableCell>
                        <TableCell className="t-mono text-right">{dur}</TableCell>
                        <TableCell className="t-mono text-right">
                          {j.pair_count?.toLocaleString() ?? "—"}
                        </TableCell>
                        <TableCell className="t-mono pr-5">
                          {j.error_code ? (
                            <span className="text-destructive">[{j.error_code}]</span>
                          ) : null}
                          {j.error_message ? (
                            <span className="ml-1.5 text-muted-foreground">
                              {j.error_message}
                            </span>
                          ) : null}
                          {!j.error_code && !j.error_message ? (
                            <span className="text-muted-foreground">—</span>
                          ) : null}
                        </TableCell>
                      </TableRow>
                    );
                  })
                )}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </PageShell>
  );
}