"use client";

/**
 * Review queue — step 5 of the OPERATIONS layer, and the only page where the
 * steward writes back into the audit trail.
 *
 * Fixes a pre-existing build break: `getPairs()` returns
 * `{ items, total, offset, limit }`; the old file spread it as an array.
 */

import * as React from "react";
import {
  CheckCircle2,
  ListChecks,
  MessageSquareWarning,
  Sparkles,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";

import { PageShell } from "@/components/page-shell";
import { AlertBanner } from "@/components/ui/alert-banner";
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
import { useResource } from "@/components/use-resource";
import { getPairs, submitReview } from "@/lib/api";
import type { CandidatePair } from "@/lib/types";
import { cn } from "@/lib/utils";

type Decision = "accept" | "reject" | "unsure";

/** Uncertain first, then by ascending score — cheapest to settle wins. */
const ORDER: Record<CandidatePair["promotion"], number> = {
  CANDIDATE_LIKELY: 0,
  MATCH: 1,
  NO: 2,
  REDUCED: 3,
  EXCLUDED: 4,
};

function pairKey(p: CandidatePair): string {
  return `${p.left.silo}.${p.left.asset}.${p.left.column}<->${p.right.silo}.${p.right.asset}.${p.right.column}`;
}

export default function ReviewPage() {
  const res = useResource<Awaited<ReturnType<typeof getPairs>>>(
    () => getPairs(),
    [],
  );
  const [reviewed, setReviewed] = React.useState<Record<number, Decision>>({});
  const [submitting, setSubmitting] = React.useState<number | null>(null);

  const queue = React.useMemo(() => {
    const items = res.data?.items ?? [];
    return items
      .filter((p) => p.promotion !== "EXCLUDED" && p.promotion !== "REDUCED")
      .sort((a, b) => {
        const d = ORDER[a.promotion] - ORDER[b.promotion];
        return d !== 0 ? d : a.best_score - b.best_score;
      });
  }, [res.data]);

  const decided = Object.values(reviewed);
  const pending = queue.filter((_, i) => !reviewed[i]).length;
  const accepted = decided.filter((v) => v === "accept").length;
  const rejected = decided.filter((v) => v === "reject").length;

  const decide = React.useCallback(
    async (i: number, pair: CandidatePair, decision: Decision) => {
      setSubmitting(i);
      // Optimistic: the operator's click must feel immediate. A failed submit
      // reverts the row rather than leaving a phantom decision behind.
      setReviewed((r) => ({ ...r, [i]: decision }));
      try {
        await submitReview(pairKey(pair), decision);
        toast.success(`Pair ${decision === "accept" ? "accepted" : decision === "reject" ? "rejected" : "flagged"}`, {
          description: `${pair.left.column} ↔ ${pair.right.column} — written to the audit log.`,
        });
      } catch (e) {
        setReviewed((r) => {
          const next = { ...r };
          delete next[i];
          return next;
        });
        toast.error("Review not submitted", {
          description: e instanceof Error ? e.message : String(e),
        });
      } finally {
        setSubmitting(null);
      }
    },
    [],
  );

  return (
    <PageShell
      title="Review queue"
      subtitle="Pairs the orchestrator would not commit on. Your decision is written to the signed audit log."
      status={
        res.loading
          ? { label: "loading", tone: "neutral" }
          : { label: `${pending} pending`, tone: pending > 0 ? "candidate" : "match" }
      }
      eyebrow="Review"
    >
      <DataSourceCallout />

      {res.error ? (
        <ErrorState message={res.error} onRetry={res.reload} />
      ) : (
        <>
          <MetricGrid cols={4}>
            <Metric
              size="lg"
              label="Pending"
              tone={pending > 0 ? "attention" : "match"}
              value={pending}
              hint="awaiting your decision"
              icon={ListChecks}
            />
            <Metric size="lg" label="Accepted" tone="match" value={accepted} hint="this session" />
            <Metric
              size="lg"
              label="Rejected"
              tone="excluded"
              value={rejected}
              hint="this session"
            />
            <Metric
              size="lg"
              label="Queue size"
              value={queue.length}
              hint="EXCLUDED and REDUCED are filtered out"
            />
          </MetricGrid>

          {pending > 0 && (
            <AlertBanner tone="attention" title="Decisions are final and auditable">
              Accepting or rejecting a pair appends a signed entry to the audit
              log. There is no undo — if you change your mind, raise a new pair.
            </AlertBanner>
          )}

          <Card>
            <CardHeader className="pb-3">
              <CardTitle>Pairs awaiting review</CardTitle>
              <p className="t-meta text-muted-foreground">
                Ordered by promotion (most uncertain first), then by score
                (lowest first).
              </p>
            </CardHeader>
            <CardContent className="px-0 pb-0 pt-0">
              {res.loading ? (
                <div className="px-5 pb-5">
                  <SkeletonTable rows={6} cols={5} />
                </div>
              ) : (
                <Table density="compact">
                  <TableHeader>
                    <TableRow>
                      <TableHead className="pl-5">Promotion</TableHead>
                      <TableHead className="text-right">Score</TableHead>
                      <TableHead>Pair</TableHead>
                      <TableHead className="max-w-[22rem]">Rationale</TableHead>
                      <TableHead className="pr-5 text-right">Decision</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {queue.length === 0 ? (
                      <EmptyRow
                        colSpan={5}
                        title="Nothing waiting for you"
                        description="Every pair the orchestrator was unsure about has already been decided."
                      />
                    ) : (
                      queue.map((p, i) => {
                        const decision = reviewed[i];
                        return (
                          <TableRow
                            key={pairKey(p)}
                            className={cn(
                              decision === "accept" && "bg-match/[0.06] opacity-70",
                              decision === "reject" && "opacity-45",
                            )}
                          >
                            <TableCell className="pl-5">
                              <Badge
                                size="sm"
                                variant={
                                  p.promotion === "MATCH"
                                    ? "match"
                                    : p.promotion === "CANDIDATE_LIKELY"
                                      ? "candidate"
                                      : "neutral"
                                }
                              >
                                {p.promotion}
                              </Badge>
                            </TableCell>
                            <TableCell className="t-mono text-right">
                              {p.best_score.toFixed(2)}
                            </TableCell>
                            <TableCell>
                              <span className="t-mono block">
                                {p.left.silo}.{p.left.asset}.{p.left.column}
                              </span>
                              <span className="t-mono block text-muted-foreground">
                                ↔ {p.right.silo}.{p.right.asset}.{p.right.column}
                              </span>
                            </TableCell>
                            <TableCell>
                              <p
                                className="t-meta line-clamp-2 text-muted-foreground"
                                title={p.evidence[0]?.rationale || ""}
                              >
                                {p.evidence[0]?.rationale || "—"}
                              </p>
                            </TableCell>
                            <TableCell className="pr-5">
                              {decision ? (
                                <Badge
                                  size="sm"
                                  variant={
                                    decision === "accept"
                                      ? "match"
                                      : decision === "reject"
                                        ? "excluded"
                                        : "candidate"
                                  }
                                >
                                  {decision === "unsure" ? "needs-review" : decision}
                                </Badge>
                              ) : (
                                <div
                                  role="group"
                                  aria-label={`Decide ${p.left.column} against ${p.right.column}`}
                                  className="flex justify-end gap-1"
                                >
                                  <Button
                                    size="sm"
                                    variant="outline"
                                    disabled={submitting === i}
                                    onClick={() => decide(i, p, "accept")}
                                  >
                                    <CheckCircle2
                                      aria-hidden
                                      className="h-3.5 w-3.5 text-[var(--match)]"
                                    />
                                    Accept
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="outline"
                                    disabled={submitting === i}
                                    onClick={() => decide(i, p, "reject")}
                                  >
                                    <XCircle
                                      aria-hidden
                                      className="h-3.5 w-3.5 text-[var(--excluded)]"
                                    />
                                    Reject
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    disabled={submitting === i}
                                    onClick={() => decide(i, p, "unsure")}
                                  >
                                    <MessageSquareWarning aria-hidden className="h-3.5 w-3.5" />
                                    <span className="sr-only sm:not-sr-only">Unsure</span>
                                  </Button>
                                </div>
                              )}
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

          <Card tone="well">
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-2">
                <Sparkles aria-hidden className="h-4 w-4 text-muted-foreground" />
                SLM-1 referee
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className="t-meta text-muted-foreground">
                For the hardest pairs an on-device arbiter can propose a verdict.
                Not bundled in this build.
              </p>
              <Button variant="outline" size="sm" className="mt-3" disabled>
                Suggest a verdict
              </Button>
            </CardContent>
          </Card>
        </>
      )}
    </PageShell>
  );
}