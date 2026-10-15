"use client";

/**
 * Evidence map — step 3 of the OPERATIONS layer.
 *
 * Fixes a pre-existing build break: `getPairs()` returns
 * `{ items, total, offset, limit }` and the old file assigned it straight to a
 * `CandidatePair[]` state.
 */

import * as React from "react";
import {
  Maximize2,
  Network,
  RefreshCw,
  Search,
  Waypoints,
} from "lucide-react";
import { toast } from "sonner";

import { PageShell } from "@/components/page-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { EvidenceMap } from "@/components/evidence-map";
import type { EvidenceMapHandle } from "@/components/evidence-map";
import { DataSourceCallout } from "@/components/data-source-notice";
import { useResource } from "@/components/use-resource";
import { getPairs, submitReview } from "@/lib/api";

interface NodeKey {
  silo: string;
  asset: string;
  column: string;
  schema?: string;
}

/** ``silo[.schema].asset.column`` — the pair key both sides build. */
function endpoint(ref: NodeKey): string {
  return [ref.silo, ref.schema, ref.asset, ref.column].filter(Boolean).join(".");
}

/** The largest page `/api/pairs` will serve; it caps `limit` at 1000. */
const MAP_LIMIT = 1000;

export default function MapPage() {
  // The endpoint defaults to `limit=100`, and this page used to call it with no
  // arguments — so the graph headed "Every match decision the orchestrator
  // produced" was drawing the first 100 of 335 pairs and labelling the count as
  // if it were the whole set. `MAP_LIMIT` asks for the largest page the API
  // allows (it caps at 1000) and `truncated` below says so when a project is
  // bigger than one page, rather than quietly showing a fraction.
  const res = useResource<Awaited<ReturnType<typeof getPairs>>>(
    () => getPairs({ limit: MAP_LIMIT }),
    [],
  );
  const [silo, setSilo] = React.useState("__all__");
  const [selected, setSelected] = React.useState<NodeKey | null>(null);
  const [search, setSearch] = React.useState("");
  const [matchCount, setMatchCount] = React.useState<number | null>(null);
  const mapRef = React.useRef<EvidenceMapHandle>(null);

  const pairs = React.useMemo(() => res.data?.items ?? [], [res.data]);

  // How many pairs exist in total, versus how many this page could hold.
  const totalPairs = res.data?.total ?? 0;
  const truncated = totalPairs > pairs.length;

  const silos = React.useMemo(() => {
    const set = new Set<string>();
    for (const p of pairs) {
      set.add(p.left.silo);
      set.add(p.right.silo);
    }
    return [...set].sort();
  }, [pairs]);

  const visiblePairs = React.useMemo(
    () =>
      silo === "__all__"
        ? pairs
        : pairs.filter((p) => p.left.silo === silo || p.right.silo === silo),
    [pairs, silo],
  );

  const relatedPairs = React.useMemo(() => {
    if (!selected) return [];
    const same = (r: { silo: string; asset: string; column: string; schema?: string }) =>
      r.silo === selected.silo &&
      (r.schema ?? "") === (selected.schema ?? "") &&
      r.asset === selected.asset &&
      r.column === selected.column;
    return pairs.filter((p) => same(p.left) || same(p.right));
  }, [pairs, selected]);

  const runSearch = React.useCallback(() => {
    const q = search.trim();
    if (!q) {
      mapRef.current?.clearSearch();
      setMatchCount(null);
      return;
    }
    setMatchCount(mapRef.current?.search(q) ?? 0);
  }, [search]);

  const onDecide = React.useCallback(
    async (decision: "accept" | "reject" | "unsure") => {
      const p = relatedPairs[0];
      if (!p) return;
      try {
        await submitReview(
          `${endpoint(p.left)}<->${endpoint(p.right)}`,
          decision,
        );
        toast.success(`Pair ${decision === "accept" ? "accepted" : decision === "reject" ? "rejected" : "flagged"}`, {
          description: `${p.left.column} ↔ ${p.right.column} — written to the audit log.`,
        });
      } catch (e) {
        toast.error("Review not submitted", {
          description: e instanceof Error ? e.message : String(e),
        });
      }
    },
    [relatedPairs],
  );

  const hasSelection = !!selected && relatedPairs.length > 0;

  return (
    <PageShell
      title="Evidence map"
      subtitle={
        truncated
          ? `The first ${pairs.length.toLocaleString()} of ${totalPairs.toLocaleString()} classified pairs — the graph is capped at ${MAP_LIMIT.toLocaleString()} nodes' worth of edges.`
          : "Every pair the orchestrator classified, as a graph you can interrogate."
      }
      status={
        res.loading
          ? { label: "loading", tone: "neutral" }
          : {
            // The badge must name the set it counted. With a silo selected and
            // a project larger than one page, "12 of 1500 edges" was the
            // silo-filtered count inside the loaded page over the *unfiltered*
            // total — two different scopes in one sentence.
            label:
              silo === "__all__"
                ? truncated
                  ? `${visiblePairs.length} of ${totalPairs.toLocaleString()} edges`
                  : `${visiblePairs.length} edges`
                : truncated
                  ? `${visiblePairs.length} edges in ${silo}`
                  : `${visiblePairs.length} of ${totalPairs.toLocaleString()} edges in ${silo}`,
            tone: visiblePairs.length ? "match" : "neutral",
          }
      }
      eyebrow="Evidence"
      padded={false}
    >
      <div className="flex flex-col gap-4 p-4 sm:p-6">
        <DataSourceCallout />

        <div className="flex flex-wrap items-center gap-2">
          <Select value={silo} onValueChange={setSilo}>
            <SelectTrigger className="w-[13rem]" aria-label="Filter the graph by silo">
              <SelectValue placeholder="All silos" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="__all__">All silos</SelectItem>
              {silos.map((s) => (
                <SelectItem key={s} value={s} className="t-mono">
                  {s}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <div className="flex min-w-[12rem] flex-1 items-center gap-2">
            <label htmlFor="map-search" className="sr-only">
              Search nodes in the graph
            </label>
            <Input
              id="map-search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") runSearch();
              }}
              placeholder="Search nodes…"
              className="t-mono"
            />
            <Button variant="outline" size="sm" onClick={runSearch} disabled={!search.trim()}>
              <Search aria-hidden className="h-3.5 w-3.5" />
              <span className="sr-only sm:not-sr-only">Find</span>
            </Button>
          </div>

          {matchCount !== null && (
            <span className="t-mono text-muted-foreground" role="status">
              {matchCount} node{matchCount === 1 ? "" : "s"} matched
            </span>
          )}

          <Button
            variant="outline"
            size="sm"
            onClick={() => mapRef.current?.fit()}
            disabled={!visiblePairs.length}
          >
            <Maximize2 aria-hidden className="h-3.5 w-3.5" />
            Fit
          </Button>
          <Button variant="outline" size="sm" onClick={res.reload} disabled={res.loading}>
            <RefreshCw aria-hidden className="h-3.5 w-3.5" />
            <span className="sr-only sm:not-sr-only">Refresh</span>
          </Button>
        </div>

        <div className="grid min-h-0 grid-cols-1 gap-4 xl:h-[calc(100dvh-15rem)] xl:min-h-[28rem] xl:grid-cols-[minmax(0,1fr)_21rem]">
          <div className="min-h-[24rem] xl:min-h-0">
            {res.error ? (
              <ErrorState message={res.error} onRetry={res.reload} />
            ) : res.loading ? (
              <Skeleton variant="block" className="h-full min-h-[24rem]" />
            ) : visiblePairs.length === 0 ? (
              <EmptyState
                icon={Network}
                title="Nothing to draw yet"
                description={
                  silo === "__all__"
                    ? "Run a weave from the top bar to produce evidence, or register a silo first."
                    : "No evidence touches this silo. Clear the filter to see the whole graph."
                }
              />
            ) : (
              <EvidenceMap
                ref={mapRef}
                pairs={visiblePairs}
                highlightSilo={silo === "__all__" ? undefined : silo}
                onSelect={setSelected}
                height="100%"
              />
            )}
          </div>

          <aside aria-label="Selected node" className="space-y-4 xl:overflow-y-auto">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle>Selection</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2">
                {!selected ? (
                  <p className="t-meta text-muted-foreground">
                    Click any column node in the graph to see the pairs it took
                    part in.
                  </p>
                ) : (
                  <>
                    <dl className="space-y-1">
                      <Row label="Silo" value={selected.silo} />
                      <Row label="Asset" value={selected.asset} />
                      <Row label="Column" value={selected.column} />
                    </dl>
                    <div className="border-t pt-3">
                      <p className="t-label mb-2 text-muted-foreground">
                        Matches ({relatedPairs.length})
                      </p>
                      {relatedPairs.length === 0 ? (
                        <p className="t-meta text-muted-foreground">
                          This column produced no matches.
                        </p>
                      ) : (
                        <ul className="space-y-1.5">
                          {relatedPairs.map((p, i) => {
                            const other =
                              p.left.silo === selected.silo &&
                                p.left.column === selected.column
                                ? p.right
                                : p.left;
                            return (
                              <li
                                key={i}
                                className="rounded-md bg-surface-1 p-2"
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <code className="t-mono min-w-0 flex-1 truncate">
                                    {other.silo}.{other.asset}.{other.column}
                                  </code>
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
                                </div>
                                <p className="t-meta mt-1 line-clamp-2 text-muted-foreground">
                                  {p.evidence[0]?.rationale || "—"}
                                </p>
                              </li>
                            );
                          })}
                        </ul>
                      )}
                    </div>
                  </>
                )}
              </CardContent>
            </Card>

            <Card tone="well">
              <CardHeader className="pb-2">
                <CardTitle>Promote / reject</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2">
                <Button
                  className="w-full"
                  size="sm"
                  disabled={!hasSelection}
                  onClick={() => onDecide("accept")}
                >
                  Accept selected
                </Button>
                <Button
                  variant="outline"
                  className="w-full"
                  size="sm"
                  disabled={!hasSelection}
                  onClick={() => onDecide("reject")}
                >
                  Reject selected
                </Button>
                <Button
                  variant="ghost"
                  className="w-full"
                  size="sm"
                  disabled={!hasSelection}
                  onClick={() => onDecide("unsure")}
                >
                  Mark needs-review
                </Button>
                <p className="t-mono pt-1 text-muted-foreground">
                  Written to the signed audit log.
                </p>
              </CardContent>
            </Card>

            <p className="flex items-start gap-1.5 text-[11px] text-muted-foreground">
              <Waypoints aria-hidden className="mt-0.5 h-3 w-3 shrink-0" />
              Edge thickness and colour encode the verdict, not the score:
              the width comes from a fixed table per verdict class, so a thick
              edge means &ldquo;promoted&rdquo;, never &ldquo;more
              confident&rdquo;. Scores are on the Crosswalk, where they can be
              read and compared.
            </p>
          </aside>
        </div>
      </div>
    </PageShell>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="t-label shrink-0 text-muted-foreground">{label}</dt>
      <dd className="t-mono min-w-0 truncate text-right">{value}</dd>
    </div>
  );
}