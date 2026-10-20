"use client";

/**
 * Results — the promoted crosswalk, and the page where the product's central
 * claim either holds up or does not: *every* verdict is justified by evidence
 * you can read.
 *
 * ## What was wrong with the previous version
 *
 * It showed a column headed "Score" containing `(best_score ?? 0).toFixed(3)`,
 * and five chips labelled "on this page" sitting beside a badge showing the
 * global total. The score does not separate the classes — measured on the
 * synthetic bank, `NO` pairs reach **1.340** and `MATCH` pairs sit as low as
 * **1.000** — so it was a number that could not be acted on. And the two
 * counts, one line apart, described different sets, which reads as a
 * contradiction rather than as information.
 *
 * ## What it does now
 *
 * * **Facets come from the server** (`/api/pairs` → `facets`), computed over
 *   the set narrowed only by *search*, so a chip shows what is behind the
 *   current filter instead of what is on the screen.
 * * **The evidence is the column.** Each row shows the evidence types that
 *   produced its verdict, and expanding the row shows what each one actually
 *   measured — the Jaccard overlap, the shared value count, the detected
 *   identifier type. That is the answer to "why are these two columns the same
 *   customer?", which is the question the product exists to answer.
 * * **The verdict is explained in words**, recomputed from the evidence by
 *   `lib/evidence.ts` so the sentence and the badge cannot disagree.
 * * **The silo filter filters on the server.** It used to narrow only the page
 *   already fetched, so choosing a silo whose pairs were on page 4 reported
 *   "no results".
 */

import * as React from "react";
import { motion } from "framer-motion";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  FileSearch,
  RefreshCw,
  Search,
} from "lucide-react";
import { toast } from "sonner";

import { PageShell } from "@/components/page-shell";
import { staggerContainer, staggerItem } from "@/components/page-transition";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyRow } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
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
import { getPairsVerified } from "@/lib/verified-api";
import {
  DIRECTION_GLOSS,
  EVIDENCE_PRESENTATION,
  PROMOTIONS,
  PROMO_GLOSS,
  PROMO_TONE,
  explainPair,
  type PairExplanation,
} from "@/lib/evidence";
import type { CandidatePair, EvidenceRecord, EvidenceType, Promotion } from "@/lib/types";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 50;

/** Every pair is the same two column references in a canonical order. */
function pairKey(p: CandidatePair): string {
  const side = (r: CandidatePair["left"]) =>
    [r.silo, r.schema, r.asset, r.column].filter(Boolean).join(".");
  return `${side(p.left)}~${side(p.right)}`;
}

/**
 * The cardinality of the relation, with its provenance.
 *
 * `inferred` comes from the two columns' profiled uniqueness; `manual` means a
 * reviewer set it on the Model screen and it is in the signed audit log. The
 * gloss is the tooltip, so `1:X` never has to be decoded from memory, and a
 * human-owned value is never mistaken for a measurement.
 */
function DirectionCell({ pair }: { pair: CandidatePair }) {
  const value = pair.direction ?? "?";
  const manual = pair.direction_source === "manual";
  return (
    <span className="inline-flex items-center gap-1.5">
      <Badge
        size="sm"
        variant={value === "?" ? "neutral" : "soft"}
        className="t-mono"
        title={DIRECTION_GLOSS[value]}
      >
        {value}
      </Badge>
      {manual && <span className="t-meta text-muted-foreground">manual</span>}
    </span>
  );
}

export default function ResultsPage() {
  const [page, setPage] = React.useState(0);
  const [promotion, setPromotion] = React.useState<Promotion | "__all__">("__all__");
  const [search, setSearch] = React.useState("");
  const [silo, setSilo] = React.useState("__all__");
  const [expanded, setExpanded] = React.useState<string | null>(null);

  // The global search in the topbar hands off here via /results?q=…
  //
  /* eslint-disable react-hooks/set-state-in-effect --
   Synchronising with an external system (the URL). A lazy useState initialiser
   would read window.location on the client only and desync SSR from hydration,
   and useSearchParams() is not usable under `output: "export"` without a
   Suspense boundary. */
  React.useEffect(() => {
    const q = new URLSearchParams(window.location.search).get("q");
    if (q) {
      setSearch(q);
      setPage(0);
    }
  }, []);
  /* eslint-enable react-hooks/set-state-in-effect */

  // A read that rejects, not `getPairs`. `getPairs` answers with the demo
  // fixture when the read fails and does not say so, so the crosswalk on this
  // screen could be a built-in sample wearing the badge of a measurement —
  // every count on the page, and the export, would come from it. The fixture
  // is not wrong; it is not this project, and this screen states figures
  // about this project. The rejection is what makes the difference visible.
  const res = useResource<Awaited<ReturnType<typeof getPairsVerified>>>(
    () =>
      getPairsVerified({
        promotion: promotion === "__all__" ? undefined : promotion,
        silo: silo === "__all__" ? undefined : silo,
        search: search || undefined,
        offset: page * PAGE_SIZE,
        limit: PAGE_SIZE,
      }),
    [promotion, silo, search, page],
  );

  /**
   * The provenance check this route did not have. A failed read is not an
   * empty crosswalk, and a source the app cannot vouch for is not a
   * measurement either, so the counts say which of the two they are instead
   * of printing a number nobody can attribute.
   */
  const { unverified } = useDataSource();
  const readFailed = Boolean(res.error);
  const quotable = !readFailed && !unverified;
  const unmeasured = (
    <span className="text-sm font-mono text-muted-foreground">
      {readFailed ? "not read" : "unverified"}
    </span>
  );

  const list = React.useMemo<CandidatePair[]>(() => res.data?.items ?? [], [res.data]);
  const total = res.data?.total ?? 0;
  const matched = res.data?.matched ?? 0;
  const facets = res.data?.facets;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const silos = React.useMemo(
    () => Object.keys(facets?.silo ?? {}).sort(),
    [facets],
  );

  // The facet counts are the *available* totals behind the current search, not
  // the totals of the page on screen. Labelling them correctly is the whole
  // point — see the component header.
  const promotionFacet = facets?.promotion ?? {};

  const filtersActive = promotion !== "__all__" || silo !== "__all__" || search !== "";

  const csvFor = React.useCallback(
    (rows: CandidatePair[]) =>
      [
        ["promotion", "left_silo", "left_asset", "left_column", "right_silo", "right_asset", "right_column", "evidence"],
        ...rows.map((p) => [
          p.promotion,
          p.left.silo,
          p.left.asset,
          p.left.column,
          p.right.silo,
          p.right.asset,
          p.right.column,
          explainPair(p).decisive.join("+"),
        ]),
      ]
        .map((row) => row.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(","))
        .join("\n"),
    [],
  );

  const onDownloadCsv = React.useCallback(() => {
    const url = URL.createObjectURL(new Blob([csvFor(list)], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `crosswalk-${promotion === "__all__" ? "all" : promotion}-p${page + 1}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success(`Exported ${list.length} of ${total.toLocaleString()} rows`, {
      description: filtersActive
        ? "This is one page of the current filter — page through, or clear a filter, to export more."
        : "This is one page. Use the API or a route exporter for the whole crosswalk.",
    });
  }, [list, total, promotion, page, filtersActive, csvFor]);

  const onCopyJson = React.useCallback(async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(list, null, 2));
      toast.success(`Copied ${list.length} pairs to the clipboard`);
    } catch {
      toast.error("Clipboard unavailable", {
        description: "The browser refused clipboard access.",
      });
    }
  }, [list]);

  return (
    <PageShell
      reads={["/api/pairs"]}
      eyebrow="Operations"
      title="Crosswalk"
      subtitle="Every pair the orchestrator classified, with the evidence that decided it."
      status={
        res.loading
          ? { label: "loading", tone: "neutral" }
          : readFailed
            ? { label: "not read", tone: "neutral" }
            : unverified
              ? { label: "unverified", tone: "neutral" }
              : { label: `${total.toLocaleString()} pairs`, tone: "match" }
      }
    >
      <DataSourceCallout />

      {/* ---------------------------------------------------------------- */}
      {/* Facets. Server-side, so they describe what is behind the filter,  */}
      {/* not what happens to be on the page.                               */}
      {/* ---------------------------------------------------------------- */}
      <motion.div
        variants={staggerContainer}
        initial="hidden"
        animate="show"
        className="grid grid-cols-2 gap-3 lg:grid-cols-5"
      >
        {PROMOTIONS.map((k) => {
          const count = promotionFacet[k] ?? 0;
          const selected = promotion === k;
          return (
            <motion.div key={k} variants={staggerItem}>
              <button
                type="button"
                onClick={() => {
                  setPromotion(selected ? "__all__" : k);
                  setPage(0);
                  setExpanded(null);
                }}
                aria-pressed={selected}
                title={PROMO_GLOSS[k]}
                className={cn(
                  "flex w-full flex-col items-start gap-1.5 rounded-lg border px-3 py-2.5 text-left transition-colors",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
                  selected
                    ? "border-primary/60 bg-accent"
                    : "border-hairline bg-surface-2 hover:bg-surface-3",
                )}
              >
                <Badge size="sm" variant={PROMO_TONE[k]} className="t-mono">
                  {k}
                </Badge>
                <span className="text-2xl font-semibold leading-none tabular-nums">
                  {quotable ? count.toLocaleString() : unmeasured}
                </span>
                <span className="text-xs leading-tight text-muted-foreground">
                  {selected ? "filtering on this" : "pairs with this verdict"}
                </span>
              </button>
            </motion.div>
          );
        })}
      </motion.div>

      {/* ---------------------------------------------------------------- */}
      {/* Filters                                                           */}
      {/* ---------------------------------------------------------------- */}
      <Card>
        <CardHeader className="flex-row flex-wrap items-center justify-between gap-2 pb-3">
          <CardTitle className="text-base">Filters</CardTitle>
          <div className="flex flex-wrap items-center gap-2">
            {filtersActive && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  setPromotion("__all__");
                  setSilo("__all__");
                  setSearch("");
                  setPage(0);
                }}
              >
                Clear all
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={res.reload} disabled={res.loading}>
              <RefreshCw aria-hidden className={cn("h-3.5 w-3.5", res.loading && "animate-spin")} />
              Refresh
            </Button>
          </div>
        </CardHeader>
        <CardContent className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="space-y-1.5 lg:col-span-2">
            <label htmlFor="res-search" className="t-label block text-muted-foreground">
              Search
            </label>
            <div className="relative">
              <Search
                aria-hidden
                className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
              />
              <Input
                id="res-search"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(0);
                }}
                placeholder="silo / asset / column"
                className="t-mono pl-8"
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <label id="res-promo-label" className="t-label block text-muted-foreground">
              Verdict
            </label>
            <Select
              value={promotion}
              onValueChange={(v) => {
                setPromotion(v as Promotion | "__all__");
                setPage(0);
              }}
            >
              <SelectTrigger aria-labelledby="res-promo-label">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">
                  {quotable ? `All (${matched.toLocaleString()})` : "All"}
                </SelectItem>
                {PROMOTIONS.map((p) => (
                  <SelectItem key={p} value={p} className="t-mono">
                    {quotable ? `${p} (${promotionFacet[p] ?? 0})` : p}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1.5">
            <label id="res-silo-label" className="t-label block text-muted-foreground">
              Silo
            </label>
            <Select
              value={silo}
              onValueChange={(v) => {
                setSilo(v);
                setPage(0);
              }}
            >
              <SelectTrigger aria-labelledby="res-silo-label">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">All</SelectItem>
                {silos.map((s) => (
                  <SelectItem key={s} value={s} className="t-mono">
                    {quotable ? `${s} (${facets?.silo[s] ?? 0})` : s}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </CardContent>
      </Card>

      {/* ---------------------------------------------------------------- */}
      {/* The table                                                         */}
      {/* ---------------------------------------------------------------- */}
      {res.error ? (
        <ErrorState
          title="The crosswalk could not be read"
          message={
            <>
              {res.error} This is a failed read, not an empty crosswalk: no
              count on this page says anything about the pairs in this project.
            </>
          }
          onRetry={res.reload}
        />
      ) : (
        <Card>
          <CardHeader className="flex-row flex-wrap items-baseline justify-between gap-2 pb-3">
            <div>
              <CardTitle className="text-base">
                {quotable ? (
                  <>
                    {total.toLocaleString()} pair{total === 1 ? "" : "s"}
                    {filtersActive && (
                      <span className="ml-2 text-sm font-normal text-muted-foreground">
                        of {matched.toLocaleString()} compared
                      </span>
                    )}
                  </>
                ) : (
                  unmeasured
                )}
              </CardTitle>
              <p className="t-meta mt-0.5 text-muted-foreground">
                Expand a row to read the evidence behind the verdict.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={onCopyJson}
                disabled={list.length === 0}
              >
                <Copy aria-hidden className="h-3.5 w-3.5" />
                Copy JSON
              </Button>
              <Button size="sm" onClick={onDownloadCsv} disabled={list.length === 0}>
                <Download aria-hidden className="h-3.5 w-3.5" />
                Download CSV
              </Button>
            </div>
          </CardHeader>
          <CardContent className="px-0 pb-0 pt-0">
            {res.loading ? (
              <div className="px-5 pb-5">
                <SkeletonTable rows={10} cols={5} />
              </div>
            ) : (
              <Table density="compact">
                <TableHeader>
                  <TableRow>
                    {/*
                      The expand column has no visible heading — it is a
                      control, not a column of data — but an empty header cell
                      is still an empty header cell: axe flags it
                      (`empty-table-header`), because a table whose header cell
                      says nothing is a table whose screen-reader reader has
                      nothing to anchor on. The text is there for the reader
                      and invisible on the screen.
                    */}
                    <TableHead className="w-8 pl-5">
                      <span className="sr-only">Expand</span>
                    </TableHead>
                    <TableHead>Verdict</TableHead>
                    <TableHead>Left column</TableHead>
                    <TableHead>Right column</TableHead>
                    <TableHead>Direction</TableHead>
                    <TableHead className="pr-5">Why</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {list.length === 0 ? (
                    <EmptyRow
                      colSpan={6}
                      title="No pairs match these filters"
                      description={
                        matched > 0
                          ? `There are ${matched.toLocaleString()} pairs in this run, none with this verdict. Widen the filter.`
                          : "This project has no classified pairs yet — run a weave first."
                      }
                    />
                  ) : (
                    list.map((p) => {
                      const key = pairKey(p);
                      const open = expanded === key;
                      return (
                        <React.Fragment key={key}>
                          <TableRow
                            className={cn("cursor-pointer", open && "bg-accent/40")}
                            onClick={() => setExpanded(open ? null : key)}
                          >
                            <TableCell className="pl-5 pr-0">
                              <button
                                type="button"
                                aria-expanded={open}
                                aria-label={open ? "Collapse evidence" : "Expand evidence"}
                                className="rounded p-0.5 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setExpanded(open ? null : key);
                                }}
                              >
                                {open ? (
                                  <ChevronDown aria-hidden className="h-3.5 w-3.5" />
                                ) : (
                                  <ChevronRight aria-hidden className="h-3.5 w-3.5" />
                                )}
                              </button>
                            </TableCell>
                            <TableCell>
                              <Badge
                                size="sm"
                                variant={PROMO_TONE[p.promotion]}
                                title={PROMO_GLOSS[p.promotion]}
                              >
                                {p.promotion}
                              </Badge>
                            </TableCell>
                            <TableCell className="t-mono">
                              <span className="text-muted-foreground">{p.left.silo}</span>
                              <span className="mx-1 text-muted-foreground/50">·</span>
                              {p.left.column}
                            </TableCell>
                            <TableCell className="t-mono">
                              <span className="text-muted-foreground">{p.right.silo}</span>
                              <span className="mx-1 text-muted-foreground/50">·</span>
                              {p.right.column}
                            </TableCell>
                            <TableCell>
                              <DirectionCell pair={p} />
                            </TableCell>
                            <TableCell className="pr-5">
                              <EvidenceChips pair={p} />
                            </TableCell>
                          </TableRow>
                          {open && (
                            <TableRow className="bg-surface-1/60 hover:bg-surface-1/60">
                              <TableCell colSpan={6} className="p-0">
                                <PairDossier pair={p} />
                              </TableCell>
                            </TableRow>
                          )}
                        </React.Fragment>
                      );
                    })
                  )}
                </TableBody>
              </Table>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t px-4 py-2.5">
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setPage((v) => Math.max(0, v - 1));
                  setExpanded(null);
                }}
                disabled={page === 0 || res.loading}
              >
                ← Previous
              </Button>
              <span className="t-mono text-muted-foreground">
                {total === 0
                  ? "no rows"
                  : `${(page * PAGE_SIZE + 1).toLocaleString()}–${(
                    page * PAGE_SIZE + list.length
                  ).toLocaleString()} of ${total.toLocaleString()}`}
                {" · "}
                page {page + 1} / {pageCount}
              </span>
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setPage((v) => v + 1);
                  setExpanded(null);
                }}
                disabled={(page + 1) * PAGE_SIZE >= total || res.loading}
              >
                Next →
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
        <FileSearch aria-hidden className="mt-px h-3 w-3 shrink-0" />
        <span>
          The exports above cover the rows on this page. For the whole crosswalk,
          use a route exporter (<code className="t-mono">mesh_silos export --emit all</code>)
          — the artefacts in <code className="t-mono">out/</code> are complete and
          carry their own chain of custody.
        </span>
      </p>
    </PageShell>
  );
}

/** The evidence types that produced the verdict, as compact chips. */
function EvidenceChips({ pair }: { pair: CandidatePair }) {
  const { decisive, identifying } = React.useMemo(() => {
    const types = new Set<EvidenceType>((pair.evidence ?? []).map((e) => e.evidence_type));
    const all = [...types].sort();
    const explanation = explainPair(pair);
    const dec = explanation.decisive;
    return {
      decisive: dec,
      identifying: all.filter((t) => !dec.includes(t)),
    };
  }, [pair]);

  return (
    <div className="flex flex-wrap items-center gap-1">
      {decisive.map((t) => (
        <Badge
          key={t}
          size="sm"
          variant={EVIDENCE_PRESENTATION[t].tone}
          title={EVIDENCE_PRESENTATION[t].gloss}
        >
          {EVIDENCE_PRESENTATION[t].label}
        </Badge>
      ))}
      {identifying.length > 0 && (
        <span
          className="t-mono text-[10px] text-muted-foreground"
          title={identifying.map((t) => `${EVIDENCE_PRESENTATION[t].label}: ${EVIDENCE_PRESENTATION[t].gloss}`).join("\n")}
        >
          +{identifying.length} more
        </span>
      )}
    </div>
  );
}

/**
 * The expanded row: what each piece of evidence actually measured.
 *
 * This is the answer to the question the product exists to answer, so it shows
 * the numbers rather than repeating the type name — the Jaccard overlap, the
 * shared-value count, the identifier type detected on each side. The `rationale`
 * string comes from the worker that produced the evidence and is written for an
 * auditor, so it is shown verbatim.
 */
function PairDossier({ pair }: { pair: CandidatePair }) {
  const explanation = React.useMemo<PairExplanation>(() => explainPair(pair), [pair]);
  const disagreement = explanation.promotion !== pair.promotion;
  const evidence = pair.evidence ?? [];

  return (
    <div className="space-y-3 border-t border-hairline/60 px-5 py-4">
      <div className="flex flex-wrap items-start gap-2">
        <span className="t-label text-muted-foreground">Why</span>
        <p className="max-w-3xl text-sm text-foreground">{explanation.sentence}</p>
      </div>

      {explanation.governed && (
        <div className="flex items-start gap-2 rounded-md border border-hairline bg-surface-2 px-3 py-2">
          <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--attention-ink)]" />
          <p className="text-xs text-muted-foreground">
            A governance rule decided this pair, not the algorithm. It is listed
            here so the decision is visible rather than silent.
          </p>
        </div>
      )}

      {disagreement && (
        <div className="flex items-start gap-2 rounded-md border border-hairline bg-surface-2 px-3 py-2">
          <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--excluded)]" />
          <p className="text-xs text-muted-foreground">
            This screen reads the evidence as <strong>{explanation.promotion}</strong>{" "}
            while the API reported <strong>{pair.promotion}</strong>. One of the two
            is out of date — worth reporting, because they must agree.
          </p>
        </div>
      )}

      <div className="space-y-2">
        {evidence.map((e, i) => (
          <EvidenceCard key={`${e.evidence_type}-${i}`} evidence={e} />
        ))}
        {evidence.length === 0 && (
          <p className="text-xs text-muted-foreground">
            No evidence was recorded for this pair.
          </p>
        )}
      </div>
    </div>
  );
}

function EvidenceCard({ evidence }: { evidence: EvidenceRecord }) {
  const presentation = EVIDENCE_PRESENTATION[evidence.evidence_type];
  const extras = Object.entries(evidence.extras ?? {}).filter(
    ([, v]) => v !== null && v !== undefined && typeof v !== "object",
  );

  return (
    <div className="rounded-md border border-hairline bg-surface-2 px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge size="sm" variant={presentation.tone}>
          {presentation.label}
        </Badge>
        {/* `text-xs` here, not a bare `t-mono`: `.t-mono` sets size and family,
            but dropping the arbitrary px size instead of replacing it left
            these inheriting the browser default 16px -- larger than the
            rationale beneath them. The verifier caught it; lint, tsc, build
            and the budget script all passed with the regression in place. */}
        <span className="t-mono text-xs text-muted-foreground">
          {evidence.worker_id}
        </span>
        <span className="t-mono ml-auto text-xs text-muted-foreground">
          score {Number(evidence.score).toFixed(3)}
        </span>
      </div>
      <p className="mt-1.5 text-xs leading-relaxed text-foreground">
        {evidence.rationale}
      </p>
      {extras.length > 0 && (
        <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
          {extras.map(([k, v]) => (
            <div key={k} className="flex items-baseline gap-1.5">
              <dt className="t-mono uppercase tracking-wide text-muted-foreground">
                {k.replace(/_/g, " ")}
              </dt>
              <dd className="t-mono text-foreground">{String(v)}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}
