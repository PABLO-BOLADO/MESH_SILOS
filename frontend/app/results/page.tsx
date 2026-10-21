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
 *
 * LANGUAGE
 * --------
 * The chrome of this screen — titles, headers, buttons, the empty states — is
 * translated. The prose the **engine** writes (the verdict sentence, the
 * worker's rationale) stays in English and is declared with `lang="en"`,
 * because it is written for an auditor and it is the engine's own wording.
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
import catalogue from "@/lib/i18n/routes/results.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";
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
import type {
  CandidatePair,
  Direction,
  EvidenceRecord,
  EvidenceType,
  Promotion,
} from "@/lib/types";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 50;

/**
 * The catalogue keys of the shared vocabularies this screen renders.
 *
 * The **verdict**, the **direction** and the **evidence type** are product
 * vocabulary: the codes themselves (MATCH, 1:1, IDENTIFIER) are values and
 * never change with the language, but their labels and their explanations do.
 * A vocabulary this build does not know falls back to the wording the
 * evidence library carries, which is English.
 */
const PROMO_KEY: Record<Promotion, string> = {
  MATCH: "match",
  CANDIDATE_LIKELY: "candidateLikely",
  REDUCED: "reduced",
  EXCLUDED: "excluded",
  NO: "no",
};

const DIRECTION_KEY: Record<Direction, string> = {
  "1:1": "oneToOne",
  "1:X": "oneToMany",
  "X:1": "manyToOne",
  "X:X": "manyToMany",
  "?": "unknown",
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
  return key ? t(`app.results.promoGloss.${key}`) : PROMO_GLOSS[promotion];
}

/** The direction's explanation, translated. */
function directionGloss(t: Translate, direction: Direction): string {
  const key = DIRECTION_KEY[direction];
  return key ? t(`app.results.directionGloss.${key}`) : DIRECTION_GLOSS[direction];
}

/** The evidence type's chip label, translated. */
function evidenceLabel(t: Translate, type: EvidenceType): string {
  const key = EVIDENCE_KEY[type];
  return key ? t(`app.results.evidence.label.${key}`) : EVIDENCE_PRESENTATION[type].label;
}

/** The evidence type's explanation, translated. */
function evidenceGloss(t: Translate, type: EvidenceType): string {
  const key = EVIDENCE_KEY[type];
  return key ? t(`app.results.evidence.gloss.${key}`) : EVIDENCE_PRESENTATION[type].gloss;
}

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
  const { t } = useI18n();
  const value = pair.direction ?? "?";
  const manual = pair.direction_source === "manual";
  return (
    <span className="inline-flex items-center gap-1.5">
      <Badge
        size="sm"
        variant={value === "?" ? "neutral" : "soft"}
        className="t-mono"
        title={directionGloss(t, value)}
      >
        {value}
      </Badge>
      {manual && (
        <span className="t-meta text-muted-foreground">{t("app.results.direction.manual")}</span>
      )}
    </span>
  );
}

registerCatalogue("results", catalogue);

export default function ResultsPage() {
  const { t } = useI18n();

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
      {readFailed ? t("app.results.status.notRead") : t("app.results.status.unverified")}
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
    toast.success(
      t("app.results.toast.exported", {
        count: list.length,
        total: total.toLocaleString(),
      }),
      {
        description: filtersActive
          ? t("app.results.toast.exported.filtered")
          : t("app.results.toast.exported.all"),
      },
    );
  }, [list, total, promotion, page, filtersActive, csvFor, t]);

  const onCopyJson = React.useCallback(async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(list, null, 2));
      toast.success(t("app.results.toast.copied", { count: list.length }));
    } catch {
      toast.error(t("app.results.toast.clipboard.title"), {
        description: t("app.results.toast.clipboard.description"),
      });
    }
  }, [list, t]);

  return (
    <PageShell
      reads={["/api/pairs"]}
      eyebrow={t("app.results.eyebrow")}
      title={t("app.results.title")}
      subtitle={t("app.results.subtitle")}
      status={
        res.loading
          ? { label: t("app.results.status.loading"), tone: "neutral" }
          : readFailed
            ? { label: t("app.results.status.notRead"), tone: "neutral" }
            : unverified
              ? { label: t("app.results.status.unverified"), tone: "neutral" }
              : {
                  label: t("app.results.status.pairs", { count: total.toLocaleString() }),
                  tone: "match",
                }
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
                title={promoGloss(t, k)}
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
                  {selected ? t("app.results.facet.filtering") : t("app.results.facet.count")}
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
          <CardTitle className="text-base">{t("app.results.filters.title")}</CardTitle>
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
                {t("app.results.filters.clear")}
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={res.reload} disabled={res.loading}>
              <RefreshCw aria-hidden className={cn("h-3.5 w-3.5", res.loading && "animate-spin")} />
              {t("common.refresh")}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="space-y-1.5 lg:col-span-2">
            <label htmlFor="res-search" className="t-label block text-muted-foreground">
              {t("common.search")}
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
                placeholder={t("app.results.filters.searchPlaceholder")}
                className="t-mono pl-8"
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <label id="res-promo-label" className="t-label block text-muted-foreground">
              {t("app.results.filters.verdict")}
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
                  {quotable
                    ? t("app.results.filters.allWithCount", { count: matched.toLocaleString() })
                    : t("app.results.filters.all")}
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
              {t("app.results.filters.silo")}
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
                <SelectItem value="__all__">{t("app.results.filters.all")}</SelectItem>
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
          title={t("app.results.error.title")}
          message={
            <>
              <span lang="en">{res.error}</span> {t("app.results.error.note")}
            </>
          }
          retryLabel={t("common.retry")}
          onRetry={res.reload}
        />
      ) : (
        <Card>
          <CardHeader className="flex-row flex-wrap items-baseline justify-between gap-2 pb-3">
            <div>
              <CardTitle className="text-base">
                {quotable ? (
                  <>
                    {total === 1
                      ? t("app.results.table.pairsOne")
                      : t("app.results.table.pairs", { count: total.toLocaleString() })}
                    {filtersActive && (
                      <span className="ml-2 text-sm font-normal text-muted-foreground">
                        {t("app.results.table.ofCompared", { count: matched.toLocaleString() })}
                      </span>
                    )}
                  </>
                ) : (
                  unmeasured
                )}
              </CardTitle>
              <p className="t-meta mt-0.5 text-muted-foreground">
                {t("app.results.table.hint")}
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
                {t("app.results.action.copyJson")}
              </Button>
              <Button size="sm" onClick={onDownloadCsv} disabled={list.length === 0}>
                <Download aria-hidden className="h-3.5 w-3.5" />
                {t("app.results.action.downloadCsv")}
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
                      <span className="sr-only">{t("app.results.table.expand")}</span>
                    </TableHead>
                    <TableHead>{t("app.results.table.verdict")}</TableHead>
                    <TableHead>{t("app.results.table.leftColumn")}</TableHead>
                    <TableHead>{t("app.results.table.rightColumn")}</TableHead>
                    <TableHead>{t("app.results.table.direction")}</TableHead>
                    <TableHead className="pr-5">{t("app.results.table.why")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {list.length === 0 ? (
                    <EmptyRow
                      colSpan={6}
                      title={t("app.results.empty.title")}
                      description={
                        matched > 0
                          ? t("app.results.empty.withPairs", { count: matched.toLocaleString() })
                          : t("app.results.empty.noPairs")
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
                                aria-label={
                                  open
                                    ? t("app.results.expand.collapse")
                                    : t("app.results.expand.expand")
                                }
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
                                title={promoGloss(t, p.promotion)}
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
                {t("app.results.pagination.previous")}
              </Button>
              <span className="t-mono text-muted-foreground">
                {total === 0
                  ? t("app.results.pagination.noRows")
                  : t("app.results.pagination.range", {
                      from: (page * PAGE_SIZE + 1).toLocaleString(),
                      to: (page * PAGE_SIZE + list.length).toLocaleString(),
                      total: total.toLocaleString(),
                    })}
                {" · "}
                {t("app.results.pagination.page", { page: page + 1, pages: pageCount })}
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
                {t("app.results.pagination.next")}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
        <FileSearch aria-hidden className="mt-px h-3 w-3 shrink-0" />
        <span>
          {t("app.results.footer.note.lead")}
          <code className="t-mono">mesh_silos export --emit all</code>
          {t("app.results.footer.note.mid")}
          <code className="t-mono">out/</code>
          {t("app.results.footer.note.tail")}
        </span>
      </p>
    </PageShell>
  );
}

/** The evidence types that produced the verdict, as compact chips. */
function EvidenceChips({ pair }: { pair: CandidatePair }) {
  const { t } = useI18n();
  const { decisive, identifying } = React.useMemo(() => {
    const types = new Set<EvidenceType>((pair.evidence ?? []).map((e) => e.evidence_type));
    const all = [...types].sort();
    const explanation = explainPair(pair);
    const dec = explanation.decisive;
    return {
      decisive: dec,
      identifying: all.filter((type) => !dec.includes(type)),
    };
  }, [pair]);

  return (
    <div className="flex flex-wrap items-center gap-1">
      {decisive.map((type) => (
        <Badge
          key={type}
          size="sm"
          variant={EVIDENCE_PRESENTATION[type].tone}
          title={evidenceGloss(t, type)}
        >
          {evidenceLabel(t, type)}
        </Badge>
      ))}
      {identifying.length > 0 && (
        <span
          className="t-mono text-[10px] text-muted-foreground"
          title={identifying
            .map((type) => `${evidenceLabel(t, type)}: ${evidenceGloss(t, type)}`)
            .join("\n")}
        >
          {t("app.results.evidence.more", { count: identifying.length })}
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
 * auditor, so it is shown verbatim, in English, and declared as such.
 */
function PairDossier({ pair }: { pair: CandidatePair }) {
  const { t } = useI18n();
  const explanation = React.useMemo<PairExplanation>(() => explainPair(pair), [pair]);
  const disagreement = explanation.promotion !== pair.promotion;
  const evidence = pair.evidence ?? [];

  return (
    <div className="space-y-3 border-t border-hairline/60 px-5 py-4">
      <div className="flex flex-wrap items-start gap-2">
        <span className="t-label text-muted-foreground">{t("app.results.dossier.why")}</span>
        <p className="max-w-3xl text-sm text-foreground" lang="en">
          {explanation.sentence}
        </p>
      </div>

      {explanation.governed && (
        <div className="flex items-start gap-2 rounded-md border border-hairline bg-surface-2 px-3 py-2">
          <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--attention-ink)]" />
          <p className="text-xs text-muted-foreground">{t("app.results.dossier.governed")}</p>
        </div>
      )}

      {disagreement && (
        <div className="flex items-start gap-2 rounded-md border border-hairline bg-surface-2 px-3 py-2">
          <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--excluded)]" />
          <p className="text-xs text-muted-foreground">
            {t("app.results.dossier.disagreement.lead")}{" "}
            <strong>{explanation.promotion}</strong>{" "}
            {t("app.results.dossier.disagreement.mid")}{" "}
            <strong>{pair.promotion}</strong>{" "}
            {t("app.results.dossier.disagreement.tail")}
          </p>
        </div>
      )}

      <div className="space-y-2">
        {evidence.map((e, i) => (
          <EvidenceCard key={`${e.evidence_type}-${i}`} evidence={e} />
        ))}
        {evidence.length === 0 && (
          <p className="text-xs text-muted-foreground">{t("app.results.dossier.noEvidence")}</p>
        )}
      </div>
    </div>
  );
}

function EvidenceCard({ evidence }: { evidence: EvidenceRecord }) {
  const { t } = useI18n();
  const presentation = EVIDENCE_PRESENTATION[evidence.evidence_type];
  const extras = Object.entries(evidence.extras ?? {}).filter(
    ([, v]) => v !== null && v !== undefined && typeof v !== "object",
  );

  return (
    <div className="rounded-md border border-hairline bg-surface-2 px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge size="sm" variant={presentation.tone}>
          {evidenceLabel(t, evidence.evidence_type)}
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
          {t("app.results.evidence.score", { score: Number(evidence.score).toFixed(3) })}
        </span>
      </div>
      <p className="mt-1.5 text-xs leading-relaxed text-foreground" lang="en">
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
