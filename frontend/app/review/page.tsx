"use client";

/**
 * Review queue — step 5 of the OPERATIONS layer, and the only page where the
 * steward writes back into the audit trail.
 *
 * Fixes a pre-existing build break: `getPairs()` returns
 * `{ items, total, offset, limit }`; the old file spread it as an array.
 *
 * LANGUAGE
 * --------
 * The screen's own words — headings, headers, buttons, the announcements —
 * are translated. The prose the **engine** writes (the verdict sentence, the
 * worker's rationale) stays in English and is declared with `lang="en"`,
 * because it is written for an auditor and it is the engine's own wording.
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
import catalogue from "@/lib/i18n/routes/review.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";
import { getPairs, submitReview } from "@/lib/api";
import {
  EVIDENCE_PRESENTATION,
  PROMO_GLOSS,
  PROMO_TONE,
  explainPair,
} from "@/lib/evidence";
import type { CandidatePair, EvidenceType, Promotion } from "@/lib/types";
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

/**
 * The catalogue keys of the shared vocabularies this screen renders.
 *
 * The **verdict** code (MATCH) and the **evidence type** (IDENTIFIER) are
 * values and never change with the language; their labels and their
 * explanations do. A vocabulary this build does not know falls back to the
 * wording the evidence library carries, which is English.
 */
const PROMO_KEY: Record<Promotion, string> = {
  MATCH: "match",
  CANDIDATE_LIKELY: "candidateLikely",
  REDUCED: "reduced",
  EXCLUDED: "excluded",
  NO: "no",
};

const EVIDENCE_KEY: Record<EvidenceType, string> = {
  IDENTIFIER: "identifier",
  VALUE_OVERLAP: "valueOverlap",
  FK_STRUCTURAL: "fkStructural",
  FRAMEWORK_GUIDED: "frameworkGuided",
  DISTRIBUTION: "distribution",
  PATTERN: "pattern",
  TEMPORAL: "temporal",
  EMBEDDING: "embedding",
  SEMANTIC: "semantic",
  VALUE_DISJOINT: "valueDisjoint",
  SPECIAL: "special",
  EXCLUSION: "exclusion",
};

/** The message for a key, in the reader's language. */
type Translate = (key: string, values?: Record<string, string | number>) => string;

/** The verdict's explanation, translated. */
function promoGloss(t: Translate, promotion: Promotion): string {
  const key = PROMO_KEY[promotion];
  return key ? t(`app.review.promoGloss.${key}`) : PROMO_GLOSS[promotion];
}

/** The evidence type's chip label, translated. */
function evidenceLabel(t: Translate, type: EvidenceType): string {
  const key = EVIDENCE_KEY[type];
  return key ? t(`app.review.evidence.label.${key}`) : EVIDENCE_PRESENTATION[type].label;
}

/** The evidence type's explanation, translated. */
function evidenceGloss(t: Translate, type: EvidenceType): string {
  const key = EVIDENCE_KEY[type];
  return key ? t(`app.review.evidence.gloss.${key}`) : EVIDENCE_PRESENTATION[type].gloss;
}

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

registerCatalogue("review", catalogue);

export default function ReviewPage() {
  const { t } = useI18n();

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
        toast.success(
          t(
            decision === "accept"
              ? "app.review.toast.accepted"
              : decision === "reject"
                ? "app.review.toast.rejected"
                : "app.review.toast.flagged",
          ),
          {
            description: `${target.left.column} ↔ ${target.right.column} — ${t("app.review.toast.logged")}`,
          },
        );
      } catch (e) {
        setReviewed((r) => {
          const next = { ...r };
          delete next[key];
          return next;
        });
        // A failed decision leaves the row as it was, so the focus belongs
        // back on the button that was pressed.
        pendingFocus.current = { kind: "row", key };
        toast.error(t("app.review.toast.notSubmitted"), {
          description: e instanceof Error ? e.message : String(e),
        });
      } finally {
        setSubmitting(null);
      }
    },
    // The destination is worked out in the effect, from the state as it is
    // then, so this callback does not need the state at all.
    [t],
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
        setAnnouncement(t("app.review.announce.rowGone", { pending }));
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
          ? t("app.review.announce.rowFocus", {
              row: rowPosition(destination.key),
              rows: rows.length,
              pending,
            })
          : t("app.review.announce.listFocus", { pending }),
      );
    };
    handle = requestAnimationFrame(move);
    return () => cancelAnimationFrame(handle);
  }, [reviewed, submitting, rows, pending, rowPosition, t]);

  return (
    <PageShell
      reads={["/api/pairs"]}
      title={t("app.review.title")}
      subtitle={
        truncated
          ? t("app.review.subtitle.truncated", {
              shown: queue.length.toLocaleString(),
              total: totalReviewable.toLocaleString(),
            })
          : t("app.review.subtitle")
      }
      status={
        res.loading
          ? { label: t("app.review.status.loading"), tone: "neutral" }
          : {
              label: truncated
                ? t("app.review.status.pendingOf", {
                    pending,
                    total: totalReviewable.toLocaleString(),
                  })
                : t("app.review.status.pending", { pending }),
              tone: pending > 0 ? "candidate" : "match",
            }
      }
      eyebrow={t("app.review.eyebrow")}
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
        <ErrorState
          title={t("app.review.error.title")}
          message={<span lang="en">{res.error}</span>}
          retryLabel={t("common.retry")}
          onRetry={res.reload}
        />
      ) : (
        <>
          <MetricGrid cols={4}>
            <Metric
              size="lg"
              label={t("app.review.metric.pending")}
              tone={pending > 0 ? "attention" : "match"}
              value={pending}
              hint={t("app.review.metric.pending.hint")}
              icon={ListChecks}
            />
            <Metric
              size="lg"
              label={t("app.review.metric.accepted")}
              tone="match"
              value={accepted}
              hint={t("app.review.metric.session")}
            />
            <Metric
              size="lg"
              label={t("app.review.metric.rejected")}
              tone="excluded"
              value={rejected}
              hint={t("app.review.metric.session")}
            />
            <Metric
              size="lg"
              label={t("app.review.metric.queueSize")}
              value={totalReviewable}
              hint={t("app.review.metric.queueSize.hint", {
                loaded: queue.length.toLocaleString(),
              })}
            />
          </MetricGrid>

          {truncated && (
            <AlertBanner tone="attention" title={t("app.review.alert.truncated.title")}>
              {t("app.review.alert.truncated.body", {
                total: totalReviewable.toLocaleString(),
                shown: queue.length.toLocaleString(),
              })}
            </AlertBanner>
          )}

          {pending > 0 && (
            <AlertBanner tone="attention" title={t("app.review.alert.final.title")}>
              {t("app.review.alert.final.body")}
            </AlertBanner>
          )}

          <Card>
            <CardHeader className="pb-3">
              <CardTitle>{t("app.review.card.title")}</CardTitle>
              <p className="t-meta text-muted-foreground">{t("app.review.card.subtitle")}</p>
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
                    {t("app.review.caption", { rows: rows.length, pending })}
                  </caption>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="pl-5">{t("app.review.table.verdict")}</TableHead>
                      <TableHead className="max-w-[24rem]">{t("app.review.table.why")}</TableHead>
                      <TableHead>{t("app.review.table.pair")}</TableHead>
                      <TableHead className="pr-5 text-right">
                        {t("app.review.table.decision")}
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {queue.length === 0 ? (
                      <EmptyRow
                        colSpan={4}
                        title={t("app.review.empty.title")}
                        description={t("app.review.empty.description")}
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
                                title={promoGloss(t, p.promotion)}
                              >
                                {p.promotion}
                              </Badge>
                            </TableCell>
                            <TableCell className="align-top">
                              {/*
                                The verdict sentence is the engine's own
                                wording, written for an auditor, so it stays in
                                English — and is declared as English.
                              */}
                              <p
                                className="t-meta line-clamp-2 text-muted-foreground"
                                title={why.sentence}
                                lang="en"
                              >
                                {why.sentence}
                              </p>
                              {(why.decisive.length > 0 || why.vetoing.length > 0) && (
                                <div className="mt-1 flex flex-wrap gap-1">
                                  {[...why.decisive, ...why.vetoing].map((type) => (
                                    <Badge
                                      key={type}
                                      size="sm"
                                      variant={EVIDENCE_PRESENTATION[type].tone}
                                      title={evidenceGloss(t, type)}
                                    >
                                      {evidenceLabel(t, type)}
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
                                  lang="en"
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
                                  {t(`app.review.decision.${decision}`)}
                                </Badge>
                              ) : (
                                <div
                                  role="group"
                                  aria-label={t("app.review.aria.decide", {
                                    left: p.left.column,
                                    right: p.right.column,
                                  })}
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
                                    {t("app.review.action.accept")}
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
                                    {t("app.review.action.reject")}
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    disabled={submitting === key}
                                    onClick={() => decide(p, "unsure")}
                                  >
                                    <MessageSquareWarning aria-hidden className="h-3.5 w-3.5" />
                                    <span className="sr-only sm:not-sr-only">
                                      {t("app.review.action.unsure")}
                                    </span>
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

              {!res.loading && pageCount > 1 && (
                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--hairline)] px-5 py-3">
                  <p className="t-meta text-muted-foreground">
                    {t("app.review.pagination.showing", {
                      from: safePage * PAGE_SIZE + 1,
                      to: safePage * PAGE_SIZE + rows.length,
                      total: queue.length.toLocaleString(),
                    })}
                  </p>
                  <div className="flex items-center gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={safePage === 0}
                      onClick={() => setPage((p) => Math.max(0, p - 1))}
                    >
                      {t("app.review.pagination.previous")}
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
                      {t("app.review.pagination.next")}
                    </Button>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          <Card tone="well">
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-2">
                <Sparkles aria-hidden className="h-4 w-4 text-muted-foreground" />
                {t("app.review.referee.title")}
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className="t-meta text-muted-foreground">{t("app.review.referee.body")}</p>
              <Button variant="outline" size="sm" className="mt-3" disabled>
                {t("app.review.referee.suggest")}
              </Button>
            </CardContent>
          </Card>
        </>
      )}
    </PageShell>
  );
}
