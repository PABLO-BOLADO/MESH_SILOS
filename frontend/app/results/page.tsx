"use client";

/**
 * Results — the promoted crosswalk. Step 4 of the OPERATIONS layer and the
 * page a steward actually exports from.
 *
 * Fixes a pre-existing build break: the old file referenced `page`, `total`,
 * `setPage` and `setTotal` without ever declaring them, and consumed
 * `getPairs()` as if it returned an array when it returns
 * `{ items, total, offset, limit }`.
 */

import * as React from "react";
import { motion } from "framer-motion";
import {
  Copy,
  Download,
  FileSearch,
  RefreshCw,
  Search,
  Waypoints,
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
import { useResource } from "@/components/use-resource";
import {
  aggregateByPromotion,
  getPairs,
  uniqueSilosFromPairs,
} from "@/lib/api";
import type { CandidatePair, Promotion } from "@/lib/types";

const PAGE_SIZE = 50;
const PROMOTIONS: Promotion[] = [
  "MATCH",
  "CANDIDATE_LIKELY",
  "NO",
  "EXCLUDED",
  "REDUCED",
];

type PromoVariant = "match" | "candidate" | "neutral" | "excluded" | "reduced";

const PROMO_TONE: Record<Promotion, PromoVariant> = {
  MATCH: "match",
  CANDIDATE_LIKELY: "candidate",
  NO: "neutral",
  EXCLUDED: "excluded",
  REDUCED: "reduced",
};

export default function ResultsPage() {
  const [page, setPage] = React.useState(0);
  const [promotion, setPromotion] = React.useState<Promotion | "__all__">("__all__");
  const [search, setSearch] = React.useState("");
  const [silo, setSilo] = React.useState("__all__");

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

  const res = useResource<
    Awaited<ReturnType<typeof getPairs>>
  >(() => getPairs({
    promotion: promotion === "__all__" ? undefined : promotion,
    search: search || undefined,
    offset: page * PAGE_SIZE,
    limit: PAGE_SIZE,
  }), [promotion, search, page]);

  const list = React.useMemo<CandidatePair[]>(
    () => res.data?.items ?? [],
    [res.data],
  );
  const total = res.data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const counts = React.useMemo(() => aggregateByPromotion(list), [list]);
  const silos = React.useMemo(() => uniqueSilosFromPairs(list), [list]);

  // `silo` is a purely client-side refinement: the endpoint pages first, then
  // we narrow within the page we already have.
  const visible = React.useMemo(
    () =>
      list.filter(
        (p) =>
          silo === "__all__" || p.left.silo === silo || p.right.silo === silo,
      ),
    [list, silo],
  );

  const onDownloadCsv = React.useCallback(() => {
    const csv = [
      [
        "promotion",
        "left_silo",
        "left_asset",
        "left_column",
        "right_silo",
        "right_asset",
        "right_column",
        "score",
      ].join(","),
      ...visible.map((p) =>
        [
          p.promotion,
          p.left.silo,
          p.left.asset,
          p.left.column,
          p.right.silo,
          p.right.asset,
          p.right.column,
          (p.best_score ?? 0).toFixed(3),
        ]
          .map((v) => `"${String(v).replace(/"/g, '""')}"`)
          .join(","),
      ),
    ].join("\n");

    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `crosswalk-${promotion === "__all__" ? "all" : promotion}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success(`Exported ${visible.length} rows`, {
      description: "Only the rows currently on screen are exported.",
    });
  }, [visible, promotion]);

  const onCopyJson = React.useCallback(async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(visible, null, 2));
      toast.success(`Copied ${visible.length} pairs to the clipboard`);
    } catch {
      toast.error("Clipboard unavailable", {
        description: "The browser refused clipboard access.",
      });
    }
  }, [visible]);

  return (
    <PageShell
      title="Promoted crosswalk"
      subtitle="Every pair the orchestrator has classified, with the score that produced the decision."
      status={
        res.loading
          ? { label: "loading", tone: "neutral" }
          : { label: `${total.toLocaleString()} pairs`, tone: "match" }
      }
      eyebrow="Results"
    >
      <DataSourceCallout />

      <motion.div
        variants={staggerContainer}
        initial="hidden"
        animate="show"
        className="grid grid-cols-2 gap-3 lg:grid-cols-5"
      >
        {PROMOTIONS.map((k) => (
          <motion.div key={k} variants={staggerItem}>
            <button
              type="button"
              onClick={() => {
                setPromotion(promotion === k ? "__all__" : k);
                setPage(0);
              }}
              aria-pressed={promotion === k}
              className="flex w-full flex-col items-start gap-1 rounded-lg border border-hairline bg-surface-2 px-3 py-2.5 text-left transition-colors hover:bg-surface-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
            >
              <Badge size="sm" variant={PROMO_TONE[k]} className="t-mono">
                {k}
              </Badge>
              <span className="text-xl font-semibold leading-none tabular-nums">
                {(counts[k] ?? 0).toLocaleString()}
              </span>
              <span className="t-mono text-muted-foreground">on this page</span>
            </button>
          </motion.div>
        ))}
      </motion.div>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle>Filters</CardTitle>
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
            <label className="t-label block text-muted-foreground">Promotion</label>
            <Select
              value={promotion}
              onValueChange={(v) => {
                setPromotion(v as Promotion | "__all__");
                setPage(0);
              }}
            >
              <SelectTrigger aria-label="Filter by promotion">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">All</SelectItem>
                {PROMOTIONS.map((p) => (
                  <SelectItem key={p} value={p} className="t-mono">
                    {p}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1.5">
            <label className="t-label block text-muted-foreground">Silo</label>
            <Select
              value={silo}
              onValueChange={(v) => {
                setSilo(v);
                setPage(0);
              }}
            >
              <SelectTrigger aria-label="Filter by silo">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">All</SelectItem>
                {silos.map((s) => (
                  <SelectItem key={s} value={s} className="t-mono">
                    {s}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </CardContent>
      </Card>

      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="outline" size="sm" onClick={res.reload} disabled={res.loading}>
          <RefreshCw aria-hidden className="h-3.5 w-3.5" />
          Refresh
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={onCopyJson}
          disabled={visible.length === 0}
        >
          <Copy aria-hidden className="h-3.5 w-3.5" />
          Copy JSON
        </Button>
        <Button size="sm" onClick={onDownloadCsv} disabled={visible.length === 0}>
          <Download aria-hidden className="h-3.5 w-3.5" />
          Download CSV
        </Button>
      </div>

      {res.error ? (
        <ErrorState message={res.error} onRetry={res.reload} />
      ) : (
        <Card>
          <CardHeader className="flex-row flex-wrap items-baseline justify-between gap-2 pb-3">
            <CardTitle>Crosswalk</CardTitle>
            <p className="t-mono text-muted-foreground">
              {total.toLocaleString()} pairs total · page {page + 1} / {pageCount}
            </p>
          </CardHeader>
          <CardContent className="px-0 pb-0 pt-0">
            {res.loading ? (
              <div className="px-5 pb-5">
                <SkeletonTable rows={10} cols={6} />
              </div>
            ) : (
              <Table density="compact">
                <TableHeader>
                  <TableRow>
                    <TableHead className="pl-5">Promotion</TableHead>
                    <TableHead>Left silo</TableHead>
                    <TableHead>Left asset.column</TableHead>
                    <TableHead>Right silo</TableHead>
                    <TableHead>Right asset.column</TableHead>
                    <TableHead className="pr-5 text-right">Score</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {visible.length === 0 ? (
                    <EmptyRow
                      colSpan={6}
                      title="No pairs match these filters"
                      description="Widen the promotion filter or clear the search box."
                    />
                  ) : (
                    visible.map((p) => (
                      <TableRow
                        key={`${p.left.silo}.${p.left.asset}.${p.left.column}<->${p.right.silo}.${p.right.asset}.${p.right.column}`}
                      >
                        <TableCell className="pl-5">
                          <Badge size="sm" variant={PROMO_TONE[p.promotion]}>
                            {p.promotion}
                          </Badge>
                        </TableCell>
                        <TableCell className="t-mono">{p.left.silo}</TableCell>
                        <TableCell className="t-mono">
                          {p.left.asset}.{p.left.column}
                        </TableCell>
                        <TableCell className="t-mono">{p.right.silo}</TableCell>
                        <TableCell className="t-mono">
                          {p.right.asset}.{p.right.column}
                        </TableCell>
                        <TableCell className="t-mono pr-5 text-right">
                          {(p.best_score ?? 0).toFixed(3)}
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            )}

            <div className="flex items-center justify-between gap-3 border-t px-4 py-2.5">
              <Button
                size="sm"
                variant="outline"
                onClick={() => setPage((p) => Math.max(0, p - 1))}
                disabled={page === 0 || res.loading}
              >
                ← Previous
              </Button>
              <span className="t-mono text-muted-foreground">
                {list.length.toLocaleString()} loaded on this page
              </span>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setPage((p) => p + 1)}
                disabled={(page + 1) * PAGE_SIZE >= total || res.loading}
              >
                Next →
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {visible.length > 0 && (
        <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
          <Waypoints aria-hidden className="h-3 w-3" />
          Exports contain only the rows on the current page — narrow with the
          filters above, or page through, before you hand a crosswalk to BI.
          <FileSearch aria-hidden className="ml-1 h-3 w-3" />
        </p>
      )}
    </PageShell>
  );
}