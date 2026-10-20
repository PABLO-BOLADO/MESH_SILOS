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
import {
  EVIDENCE_PRESENTATION,
  PROMO_GLOSS,
  PROMO_TONE,
  explainPair,
} from "@/lib/evidence";
import type { CandidatePair, Promotion } from "@/lib/types";
import { cn } from "@/lib/utils";

type Decision = "accept" | "reject" | "unsure";

/**
 * The verdicts a human still has to look at.
 *
 * Sent to the API as one filter rather than filtered in the browser. This page
 * used to call `getPairs()` with no arguments, which takes the endpoint's
 * default page of 100 rows and then dropped EXCLUDED/REDUCED from it — so the
 * "Pending" metric and the queue itself described "the first 100 pairs, minus
 * two verdicts", on a run with 335. The numbers were plausible, wrong, and
 * next to a badge reading the true total.
 */
const REVIEWABLE: Promotion[] = ["MATCH", "CANDIDATE_LIKELY", "NO"];

/** Largest page the endpoint will serve; it caps `limit` at 1000. */
const QUEUE_LIMIT = 1000;

/**
 * Rows rendered at a time.
 *
 * The whole reviewable set is fetched (so the counts are true), but only a
 * slice is *rendered*. Unpaged, this table drew ~335 rows × 3 buttons — a
 * 4.7 MB full-page capture and a thousand live handlers, which is unusable
 * however correct the numbers are.
 */
const PAGE_SIZE = 25;

/** Uncertain first, then by ascending score — cheapest to settle wins. */
const ORDER: Record<CandidatePair["promotion"], number> = {
  CANDIDATE_LIKELY: 0,
  MATCH: 1,
  NO: 2,
  REDUCED: 3,
  EXCLUDED: 4,
};

function pairKey(p: CandidatePair): string {
  const side = (r: CandidatePair["left"]) =>
    [r.silo, r.schema, r.asset, r.column].filter(Boolean).join(".");
  return `${side(p.left)}<->${side(p.right)}`;
}

/**
 * Where the focus goes after a decision.
 *
 * The decision replaces three buttons with a badge, so the element that held
 * the focus is **removed from the DOM** and the browser drops the focus to
 * `<body>`. A reviewer who then wants the next pair has to tab from the top
 * of the document again — on a queue of 361 pairs that makes the screen
 * unusable without a mouse.
 *
 * So the decision says where the focus should land, and an effect moves it
 * once the row has re-rendered. The rules, in order:
 *
 *   1. the **next** row that still needs a decision;
 *   2. failing that, the **previous** one (the decision was the last on the
 *      page);
 *   3. failing that, the **list itself**, which has an accessible name — not
 *      an element that no longer exists, and never `<body>`.
 */
type FocusTarget =
  | { kind: "row"; key: string }
  | { kind: "after"; key: string }
  | { kind: "list" }
  | null;

/** The id of the button that takes the focus for a given row. */
function acceptButtonId(key: string): string {
  return `review-accept-${key}`;
}

export default function ReviewPage() {
  const res = useResource<Awaited<ReturnType<typeof getPairs>>>(
    () => getPairs({ promotion: REVIEWABLE, limit: QUEUE_LIMIT }),
    [],
  );
  const [reviewed, setReviewed] = React.useState<Record<string, Decision>>({});
  const [submitting, setSubmitting] = React.useState<string | null>(null);
  const [page, setPage] = React.useState(0);
  /**
   * Where the focus should land after the next decision, and what to say
   * about it. A ref, not state: it is consumed by an effect after the
   * re-render, and it must not itself cause one.
   */
  const pendingFocus = React.useRef<FocusTarget>(null);
  const [announcement, setAnnouncement] = React.useState("");

  const queue = React.useMemo(() => {
    const items = res.data?.items ?? [];
    return items
      .filter((p) => p.promotion !== "EXCLUDED" && p.promotion !== "REDUCED")
      .sort((a, b) => {
        const d = ORDER[a.promotion] - ORDER[b.promotion];
        return d !== 0 ? d : a.best_score - b.best_score;
      });
  }, [res.data]);

  // `res.total` is the count *after* the filter, so the header can say what
  // fraction of the work this page is holding. Before, there was nothing to
  // compare the queue against and no way to tell it had been truncated.
  const totalReviewable = res.data?.total ?? queue.length;
  const truncated = totalReviewable > queue.length;

  const decided = Object.values(reviewed);
  const accepted = decided.filter((v) => v === "accept").length;
  const rejected = decided.filter((v) => v === "reject").length;

  // A decision is recorded against the *pair*, not against its row number.
  // The old code keyed `reviewed` by array index, which is only stable while
  // the whole list is rendered at once — it would have silently re-pointed
  // every decision the moment a page boundary moved.
  const pending = queue.filter((p) => !reviewed[pairKey(p)]).length;

  const pageCount = Math.max(1, Math.ceil(queue.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const rows = queue.slice(safePage * PAGE_SIZE, safePage * PAGE_SIZE + PAGE_SIZE);

  /** The 1-based position of a row on the current page, for the announcement. */
  const rowPosition = React.useCallback(
    (key: string) => rows.findIndex((p) => pairKey(p) === key) + 1,
    [rows],
  );

  const decide = React.useCallback(
    async (target: CandidatePair, decision: Decision) => {
      const key = pairKey(target);
      setSubmitting(key);
      // Optimistic: the operator's click must feel immediate. A failed submit
      // reverts the row rather than leaving a phantom decision behind.
      setReviewed((r) => ({ ...r, [key]: decision }));
      /**
       * Where the focus should land, decided **after** the row re-renders.
       *
       * The decision only records *which* row was decided; the effect works
       * out the destination from the state as it is then, not as it was when
       * the button was pressed. A closure over the old `reviewed` would be
       * wrong twice over: it would not know about the rows decided a moment
       * ago, and it would not know about the row this very click decided.
       */
      pendingFocus.current = { kind: "after", key };
      try {
        await submitReview(key, decision);
        toast.success(`Pair ${decision === "accept" ? "accepted" : decision === "reject" ? "rejected" : "flagged"}`, {
          description: `${target.left.column} ↔ ${target.right.column} — written to the audit log.`,
        });
      } catch (e) {
        setReviewed((r) => {
          const next = { ...r };
          delete next[key];
          return next;
        });
        // A failed decision leaves the row as it was, so the focus belongs
        // back on the button that was pressed.
        pendingFocus.current = { kind: "row", key };
        toast.error("Review not submitted", {
          description: e instanceof Error ? e.message : String(e),
        });
      } finally {
        setSubmitting(null);
      }
    },
    // The destination is worked out in the effect, from the state as it is
    // then, so this callback does not need the state at all.
    [],
  );

  /**
   * Move the focus where the decision said, once the row has re-rendered.
   *
   * `focus()` on a button that is still `disabled` is a no-op, which is the
   * trap the login page already documents: the button of the row being
   * submitted is disabled while the request is in flight. So the move waits
   * for the next frame and tries again.
   */
  React.useEffect(() => {
    const target = pendingFocus.current;
    if (!target) return;
    /**
     * The destination, worked out from the state as it is NOW.
     *
     * `after` means: the row that was decided, and the next row that still
     * needs a decision — or the previous one, if the decision was the last on
     * the page — or the list, if there is nothing left to decide here.
     */
    let destination: FocusTarget = target;
    if (target.kind === "after") {
      const index = rows.findIndex((p) => pairKey(p) === target.key);
      const actionable = (i: number) =>
        i >= 0 && i < rows.length && !reviewed[pairKey(rows[i])];
      let next = -1;
      for (let i = index + 1; i < rows.length; i++) {
        if (actionable(i)) { next = i; break; }
      }
      if (next === -1) {
        for (let i = index - 1; i >= 0; i--) {
          if (actionable(i)) { next = i; break; }
        }
      }
      destination =
        next === -1 ? { kind: "list" } : { kind: "row", key: pairKey(rows[next]) };
    }
    let handle = 0;
    const move = () => {
      const el =
        destination.kind === "row"
          ? document.getElementById(acceptButtonId(destination.key))
          : document.getElementById("review-queue");
      if (!el) {
        // The row it wanted is gone. The list is the honest fallback — an
        // element that exists, with a name — and never `<body>`.
        const list = document.getElementById("review-queue");
        list?.focus();
        pendingFocus.current = null;
        setAnnouncement(
          `The row you decided is no longer in the list. The list has the focus. ${pending} pairs still pending.`,
        );
        return;
      }
      if (el instanceof HTMLButtonElement && el.disabled) {
        handle = requestAnimationFrame(move);
        return;
      }
      el.focus();
      pendingFocus.current = null;
      setAnnouncement(
        destination.kind === "row"
          ? `Row ${rowPosition(destination.key)} of ${rows.length} has the focus. ${pending} pairs still pending.`
          : `The list has the focus. ${pending} pairs still pending.`,
      );
    };
    handle = requestAnimationFrame(move);
    return () => cancelAnimationFrame(handle);
  }, [reviewed, submitting, rows, pending, rowPosition]);

  return (
    <PageShell
      reads={["/api/pairs"]}
      title="Review queue"
      subtitle={
        truncated
          ? `Showing the first ${queue.length.toLocaleString()} of ${totalReviewable.toLocaleString()} pairs that need a decision. Your decision is written to the signed audit log.`
          : "Pairs the orchestrator would not commit on. Your decision is written to the signed audit log."
      }
      status={
        res.loading
          ? { label: "loading", tone: "neutral" }
          : {
            label: truncated
              ? `${pending} of ${totalReviewable.toLocaleString()} pending`
              : `${pending} pending`,
            tone: pending > 0 ? "candidate" : "match",
          }
      }
      eyebrow="Review"
    >
      <DataSourceCallout />

      {/*
        The focus, said out loud.

        A screen reader user who accepts a pair hears the toast, but the toast
        is a status region that disappears; the **focus move** is the event
        that matters, and it is silent unless something announces it. This
        region says which row took the focus and how much work is left, so the
        queue can be worked through without sight of the cursor.
      */}
      <p id="review-announcement" aria-live="polite" className="sr-only">
        {announcement}
      </p>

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
              value={totalReviewable}
              hint={`MATCH, CANDIDATE_LIKELY and NO — ${queue.length.toLocaleString()} loaded`}
            />
          </MetricGrid>

          {truncated && (
            <AlertBanner tone="attention" title="This queue is longer than one page">
              The reviewable set is {totalReviewable.toLocaleString()} pairs and this
              screen holds {queue.length.toLocaleString()}. Decisions you make here
              are recorded either way; the rest are not lost, but they are not
              visible until the page is raised or the crosswalk is filtered.
            </AlertBanner>
          )}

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
                Most uncertain first. The Why column is the evidence that
                decided the verdict — read it before you accept.
              </p>
            </CardHeader>
            <CardContent className="px-0 pb-0 pt-0">
              {res.loading ? (
                <div className="px-5 pb-5">
                  <SkeletonTable rows={6} cols={4} />
                </div>
              ) : (
                <Table density="compact">
                  {/*
                    The list itself is a focus target: when the row that
                    wanted the focus is gone, the focus lands here — on an
                    element that exists, with a name a screen reader can read
                    out. `tabIndex={-1}` makes it focusable without putting it
                    in the tab order.
                  */}
                  <caption id="review-queue" tabIndex={-1} className="sr-only">
                    Pairs awaiting review, {rows.length} on this page, {pending} still
                    pending.
                  </caption>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="pl-5">Verdict</TableHead>
                      <TableHead className="max-w-[24rem]">Why</TableHead>
                      <TableHead>Pair</TableHead>
                      <TableHead className="pr-5 text-right">Decision</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {queue.length === 0 ? (
                      <EmptyRow
                        colSpan={4}
                        title="Nothing waiting for you"
                        description="The read returned no pairs awaiting a decision. This screen does not read the decision history, so it cannot say what became of them: they may have been decided, and they may never have existed."
                      />
                    ) : (
                      rows.map((p) => {
                        const key = pairKey(p);
                        const decision = reviewed[key];
                        const why = explainPair(p);
                        const top = p.evidence?.[0];
                        return (
                          <TableRow
                            key={key}
                            className={cn(
                              decision === "accept" && "bg-match/[0.06] opacity-70",
                              decision === "reject" && "opacity-45",
                            )}
                          >
                            <TableCell className="pl-5 align-top">
                              <Badge
                                size="sm"
                                variant={PROMO_TONE[p.promotion]}
                                title={PROMO_GLOSS[p.promotion]}
                              >
                                {p.promotion}
                              </Badge>
                            </TableCell>
                            <TableCell className="align-top">
                              <p
                                className="t-meta line-clamp-2 text-muted-foreground"
                                title={why.sentence}
                              >
                                {why.sentence}
                              </p>
                              {(why.decisive.length > 0 || why.vetoing.length > 0) && (
                                <div className="mt-1 flex flex-wrap gap-1">
                                  {[...why.decisive, ...why.vetoing].map((t) => (
                                    <Badge
                                      key={t}
                                      size="sm"
                                      variant={EVIDENCE_PRESENTATION[t].tone}
                                      title={EVIDENCE_PRESENTATION[t].gloss}
                                    >
                                      {EVIDENCE_PRESENTATION[t].label}
                                    </Badge>
                                  ))}
                                </div>
                              )}
                            </TableCell>
                            <TableCell className="align-top">
                              <span className="t-mono block">
                                {p.left.silo}.{p.left.asset}.{p.left.column}
                              </span>
                              <span className="t-mono block text-muted-foreground">
                                ↔ {p.right.silo}.{p.right.asset}.{p.right.column}
                              </span>
                              {top && (
                                <span
                                  className="t-meta mt-1 block text-muted-foreground"
                                  title={top.rationale}
                                >
                                  <span className="t-mono">{top.worker_id}</span>
                                  {": "}
                                  {top.rationale}
                                </span>
                              )}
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
                                    id={acceptButtonId(key)}
                                    size="sm"
                                    variant="outline"
                                    disabled={submitting === key}
                                    onClick={() => decide(p, "accept")}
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
                                    disabled={submitting === key}
                                    onClick={() => decide(p, "reject")}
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
                                    disabled={submitting === key}
                                    onClick={() => decide(p, "unsure")}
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

            {!res.loading && pageCount > 1 && (
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--hairline)] px-5 py-3">
                <p className="t-meta text-muted-foreground">
                  Showing{" "}
                  <span className="t-mono">
                    {safePage * PAGE_SIZE + 1}–{safePage * PAGE_SIZE + rows.length}
                  </span>{" "}
                  of <span className="t-mono">{queue.length.toLocaleString()}</span>
                </p>
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={safePage === 0}
                    onClick={() => setPage((p) => Math.max(0, p - 1))}
                  >
                    Previous
                  </Button>
                  <span className="t-meta t-mono text-muted-foreground">
                    {safePage + 1} / {pageCount}
                  </span>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={safePage >= pageCount - 1}
                    onClick={() => setPage((p) => Math.min(pageCount - 1, p + 1))}
                  >
                    Next
                  </Button>
                </div>
              </div>
            )}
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