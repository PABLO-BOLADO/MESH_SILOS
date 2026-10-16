"use client";

/**
 * Evidence map — step 3 of the OPERATIONS layer.
 *
 * Fixes a pre-existing build break: `getPairs()` returns
 * `{ items, total, offset, limit }` and the old file assigned it straight to a
 * `CandidatePair[]` state.
 *
 * Two levels of the same weave are drawn here, because they answer different
 * questions and the difference is not cosmetic:
 *
 *   * **Columns** — every classified pair, node by node. "Which column is
 *     this, and what did it match?"
 *   * **Tables** — the promoted pairs collapsed to `silo[.schema].asset`, with
 *     the tables that **bridge** two silos to the fore. "Which table is
 *     standing between these systems?"
 *
 * Before the second view existed, the only way to answer the bridging question
 * was to read the column graph and reconstruct the tables in your head — which
 * over a real warehouse is thousands of nodes and no answer. Selecting a table
 * now reports which silos it reaches and whether it bridges them.
 */

import * as React from "react";
import {
  GitMerge,
  Maximize2,
  Network,
  RefreshCw,
  Search,
  Table2,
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
import { TableGraphMap } from "@/components/table-graph-map";
import type { TableGraphMapHandle } from "@/components/table-graph-map";
import { DataSourceCallout } from "@/components/data-source-notice";
import { useResource } from "@/components/use-resource";
import { getPairs, getRelationshipGraph, getSilos, submitReview } from "@/lib/api";
import type { GraphNode } from "@/lib/types";

import { buildEngineMap, engineFor, withDeclaredEngines } from "@/lib/engines";
import type { EngineRef } from "@/lib/engines";
import { ConnectionPanel } from "@/components/connection-panel";
import { GraphLegend } from "@/components/graph-legend";
import { useResolvedTokens } from "@/lib/token-colors";
import type { Promotion } from "@/lib/types";
import { RouteSignalNote } from "@/components/route-signal-note";
import type { RouteSignal } from "@/components/route-signal-note";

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

/**
 * Largest edge list the table graph is asked for. Its node and bridge lists are
 * complete whatever this is, so a project whose edges overflow still shows every
 * bridge.
 */
const GRAPH_MAX_EDGES = 5000;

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
  const tableMapRef = React.useRef<TableGraphMapHandle>(null);

  /**
   * Which level is on screen. Kept in state rather than routed, because the two
   * views share the silo filter and the toolbar — and a silo filter that reset
   * when you switched level would make the views impossible to compare.
   */
  const [view, setView] = React.useState<"columns" | "tables">("columns");
  const [selectedTable, setSelectedTable] = React.useState<string | null>(null);

  const graphRes = useResource<Awaited<ReturnType<typeof getRelationshipGraph>>>(
    () => getRelationshipGraph({ maxEdges: GRAPH_MAX_EDGES }),
    [],
  );
  const graph = graphRes.data ?? null;

  /**
   * Engine identity per silo.
   *
   * `getSilos()` is the only route that carries a URI, so it is the only place
   * an engine can come from until the server reports one itself. When this
   * read fails, every node renders as "engine not reported", which is honest,
   * rather than the graph quietly dropping the channel it gained.
   */
  const siloRes = useResource<Awaited<ReturnType<typeof getSilos>>>(
    () => getSilos(),
    [],
  );
  const engines = React.useMemo(
    () =>
      // The graph declares an engine per node even when the silo summary does
      // not, so the declaration is layered on top of the derived map. Otherwise
      // the two levels of this page would name the same silo differently.
      withDeclaredEngines(
        buildEngineMap(siloRes.data?.items ?? []),
        graph?.nodes ?? [],
      ),
    [siloRes.data, graph],
  );
  const [engineFilter, setEngineFilter] = React.useState("__all__");

  const matchesEngine = React.useCallback(
    (name: string) =>
      engineFilter === "__all__" || engineFor(engines, name).id === engineFilter,
    [engineFilter, engines],
  );

  const tableNodes = React.useMemo(() => graph?.nodes ?? [], [graph]);
  const bridges = React.useMemo(() => graph?.bridges ?? [], [graph]);
  const selectedNode = React.useMemo(
    () => tableNodes.find((n) => n.id === selectedTable) ?? null,
    [tableNodes, selectedTable],
  );

  // Tables of the selected silo, so the table view honours the same filters the
  // column view does. Both filters narrow the node set first and then keep only
  // the edges whose two ends both survived, so the graph never draws a link to
  // a table that is not on screen.
  const visibleGraph = React.useMemo(() => {
    if (!graph) return null;
    if (silo === "__all__" && engineFilter === "__all__") return graph;
    const nodes = graph.nodes.filter(
      (n) =>
        (silo === "__all__" || n.silo === silo) && matchesEngine(n.silo),
    );
    const ids = new Set(nodes.map((n) => n.id));
    return {
      ...graph,
      nodes,
      // A bridge is only counted when its table is actually on screen. Counting
      // a filtered-out bridge would report a number the graph does not draw.
      bridges: graph.bridges.filter((b) => ids.has(b.id)),
      edges: graph.edges.filter((e) => ids.has(e.left) && ids.has(e.right)),
    };
  }, [graph, silo, engineFilter, matchesEngine]);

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

  /** Engines present in this graph, in scale order, for the filter. */
  const engineOptions = React.useMemo(() => {
    const map = new Map<string, EngineRef>();
    for (const e of engines.values()) map.set(e.id, e);
    return [...map.values()].sort(
      (a, b) => a.slot - b.slot || a.cycle - b.cycle || a.id.localeCompare(b.id),
    );
  }, [engines]);

  const visiblePairs = React.useMemo(
    () =>
      (silo === "__all__"
        ? pairs
        : pairs.filter((p) => p.left.silo === silo || p.right.silo === silo)
      ).filter(
        (p) => matchesEngine(p.left.silo) || matchesEngine(p.right.silo),
      ),
    [pairs, silo, matchesEngine],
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

  /**
   * The engines actually on screen, which is what the legend has to describe.
   *
   * The legend lives here rather than inside each graph component for two
   * reasons: one page gets one legend instead of one per canvas, and a legend
   * laid out in the page stops being an opaque box parked on top of the nodes
   * it is describing.
   */
  const enginesOnScreen = React.useMemo(() => {
    const seen = new Map<string, EngineRef>();
    if (view === "tables") {
      for (const n of visibleGraph?.nodes ?? []) {
        const e = engineFor(engines, n.silo);
        seen.set(e.id, e);
      }
    } else {
      for (const p of visiblePairs) {
        const l = engineFor(engines, p.left.silo);
        const r = engineFor(engines, p.right.silo);
        seen.set(l.id, l);
        seen.set(r.id, r);
      }
    }
    return [...seen.values()].sort(
      (a, b) => a.slot - b.slot || a.cycle - b.cycle || a.id.localeCompare(b.id),
    );
  }, [view, visibleGraph, visiblePairs, engines]);

  const legendTokens = useResolvedTokens([
    "--match",
    "--candidate",
    "--neutral",
    "--reduced",
    "--excluded",
    "--neutral",
    "--attention",
    ...Array.from({ length: 6 }, (_, i) => `--engine-${i + 1}`),
  ]);

  const legendEdgeColors = React.useMemo(() => {
    return {
      MATCH: legendTokens["--match"] ?? null,
      CANDIDATE_LIKELY: legendTokens["--candidate"] ?? null,
      NO: legendTokens["--neutral"] ?? null,
      REDUCED: legendTokens["--reduced"] ?? null,
      EXCLUDED: legendTokens["--excluded"] ?? null,
    } satisfies Record<Promotion, string | null>;
  }, [legendTokens]);

  /**
   * What this page is actually reading, per resource.
   *
   * `/overview` answering `connected` says nothing about any of these, which is
   * the defect C6 names: one probe standing in for a whole screen. Each line
   * below is a resource with its own state, and the note stays silent when they
   * are all serving real data.
   */
  const routeSignals = React.useMemo<RouteSignal[]>(() => {
    const out: RouteSignal[] = [];
    if (!graphRes.loading && graph === null) {
      out.push({
        label: "The table graph",
        source: "GET /api/graph",
        state: "unavailable",
        detail:
          "could not be read, so the Tables level has nothing to draw. The Columns level is unaffected.",
      });
    }
    return out;
  }, [graphRes.loading, graph]);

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
        <RouteSignalNote signals={routeSignals} />

        {/*
         * The level switch is first in the toolbar because it changes what every
         * control after it means: the silo filter and Fit act on the graph that
         * is on screen.
         */}
        <div
          role="group"
          aria-label="Graph level"
          className="flex w-fit items-center gap-1 rounded-md border border-hairline bg-surface-1 p-1"
        >
          <button
            type="button"
            aria-pressed={view === "columns"}
            onClick={() => setView("columns")}
            className={
              view === "columns"
                ? "t-mono flex items-center gap-1.5 rounded-sm bg-background px-2.5 py-1 text-xs"
                : "t-mono flex items-center gap-1.5 rounded-sm px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground"
            }
          >
            <Network aria-hidden className="h-3.5 w-3.5" />
            Columns
          </button>
          <button
            type="button"
            aria-pressed={view === "tables"}
            onClick={() => setView("tables")}
            className={
              view === "tables"
                ? "t-mono flex items-center gap-1.5 rounded-sm bg-background px-2.5 py-1 text-xs"
                : "t-mono flex items-center gap-1.5 rounded-sm px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground"
            }
          >
            <Table2 aria-hidden className="h-3.5 w-3.5" />
            Tables
            {bridges.length > 0 && (
              <span className="t-mono rounded-sm bg-attention px-1 text-[10px] text-on-attention">
                {bridges.length}
              </span>
            )}
          </button>
        </div>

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

          {engineOptions.length > 1 && (
            <Select value={engineFilter} onValueChange={setEngineFilter}>
              <SelectTrigger className="w-[13rem]" aria-label="Filter the graph by engine">
                <SelectValue placeholder="All engines" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">All engines</SelectItem>
                {engineOptions.map((e) => (
                  <SelectItem key={e.id} value={e.id} className="t-mono">
                    {e.label}
                    {e.source !== "declared" ? " (derived)" : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}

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
              placeholder={view === "tables" ? "Search is available on the column graph" : "Search nodes…"}
              className="t-mono"
              disabled={view === "tables"}
            />
            <Button
              variant="outline"
              size="sm"
              onClick={runSearch}
              disabled={view === "tables" || !search.trim()}
            >
              <Search aria-hidden className="h-3.5 w-3.5" />
              <span className="sr-only sm:not-sr-only">Find</span>
            </Button>
          </div>

          {view === "columns" && matchCount !== null && (
            <span className="t-mono text-muted-foreground" role="status">
              {matchCount} node{matchCount === 1 ? "" : "s"} matched
            </span>
          )}

          <Button
            variant="outline"
            size="sm"
            onClick={() =>
              view === "tables" ? tableMapRef.current?.fit() : mapRef.current?.fit()
            }
            disabled={view === "tables" ? !visibleGraph?.nodes.length : !visiblePairs.length}
          >
            <Maximize2 aria-hidden className="h-3.5 w-3.5" />
            Fit
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={view === "tables" ? graphRes.reload : res.reload}
            disabled={view === "tables" ? graphRes.loading : res.loading}
          >
            <RefreshCw aria-hidden className="h-3.5 w-3.5" />
            <span className="sr-only sm:not-sr-only">Refresh</span>
          </Button>
        </div>

        <GraphLegend
          engines={enginesOnScreen}
          colors={legendTokens}
          edgeColors={legendEdgeColors}
          bridges={visibleGraph?.bridges.length ?? 0}
          view={view}
          variant="panel"
        />

        <div className="grid min-h-0 grid-cols-1 gap-4 xl:h-[calc(100dvh-15rem)] xl:min-h-[28rem] xl:grid-cols-[minmax(0,1fr)_21rem]">
          <div className="min-h-[24rem] xl:min-h-0">
            {view === "tables" ? (
              graphRes.loading ? (
                <Skeleton variant="block" className="h-full min-h-[24rem]" />
              ) : graphRes.error ? (
                <ErrorState message={graphRes.error} onRetry={graphRes.reload} />
              ) : graph === null ? (
                /* Never a fixture. A bridge table that does not exist is a worse
                   outcome than an empty panel — see lib/api.ts. */
                <EmptyState
                  icon={GitMerge}
                  title="The table graph is unavailable"
                  description="The backend could not be reached, so there is no graph to read. This view is never filled with invented data."
                />
              ) : !visibleGraph || visibleGraph.nodes.length === 0 ? (
                <EmptyState
                  icon={Table2}
                  title="No tables to draw"
                  description={
                    silo === "__all__"
                      ? "Run a weave from the top bar to produce the table-level graph."
                      : "No table in the graph lives in this silo. Clear the filter to see the whole graph."
                  }
                />
              ) : (
                <TableGraphMap
                  ref={tableMapRef}
                  graph={visibleGraph}
                  engines={engines}
                  highlightSilo={silo === "__all__" ? undefined : silo}
                  onSelect={setSelectedTable}
                  height="100%"
                />
              )
            ) : res.error ? (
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
                engines={engines}
                highlightSilo={silo === "__all__" ? undefined : silo}
                onSelect={setSelected}
                height="100%"
              />
            )}
          </div>

          <aside aria-label="Selected node" className="space-y-4 xl:overflow-y-auto">
            {view === "tables" ? (
              <>
                <TableSelectionCard node={selectedNode} silos={silos} />
                <ConnectionPanel
                  edges={visibleGraph?.edges ?? []}
                  nodes={visibleGraph?.nodes ?? []}
                  engines={engines}
                />
              </>
            ) : (
              <>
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

                <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
                  <Waypoints aria-hidden className="mt-0.5 h-3 w-3 shrink-0" />
                  Edge thickness and colour encode the verdict, not the score:
                  the width comes from a fixed table per verdict class, so a thick
                  edge means &ldquo;promoted&rdquo;, never &ldquo;more
                  confident&rdquo;. Scores are on the Crosswalk, where they can be
                  read and compared.
                </p>
              </>
            )}
          </aside>
        </div>
      </div>
    </PageShell>
  );
}

/**
 * The table view's side panel.
 *
 * A bridge is stated as a **claim with its counts**, not as a chip: the silos
 * reached are listed as names, so a reader can check the claim against the
 * crosswalk instead of trusting a colour. When a table is not a bridge the
 * panel says which silo it does reach, because "not a bridge" and "no links"
 * are different facts and collapsing them would misreport the second.
 */
function TableSelectionCard({
  node,
  silos,
}: {
  node: GraphNode | null;
  silos: string[];
}) {
  if (!node) {
    return (
      <Card>
        <CardHeader className="pb-2">
          <CardTitle>Selection</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <p className="t-meta text-muted-foreground">
            Click any table node in the graph to see which silos it reaches and
            whether it bridges them.
          </p>
          <p className="t-meta text-muted-foreground">
            {silos.length} silo(s) in this graph. A <strong>bridge</strong> is a
            table reaching two or more silos other than its own.
          </p>
        </CardContent>
      </Card>
    );
  }

  const others = node.silos_reached.filter((s) => s !== node.silo);

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle>Table</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <dl className="space-y-1">
          <Row label="Silo" value={node.silo} />
          {node.schema ? <Row label="Schema" value={node.schema} /> : null}
          <Row label="Asset" value={node.asset} />
          <Row label="Columns" value={String(node.columns)} />
          <Row label="Concepts" value={String(node.concepts.length)} />
          <Row label="Rows" value={node.row_count < 0 ? "not reported" : node.row_count.toLocaleString()} />
        </dl>

        <div className="border-t pt-3">
          <p className="t-label mb-2 text-muted-foreground">
            {node.is_bridge ? "Bridges these silos" : "Reaches"}
          </p>
          {others.length === 0 ? (
            <p className="t-meta text-muted-foreground">
              Only its own silo ({node.silo}). Everything this table shares is
              within one source, so there is no other system to join here.
            </p>
          ) : (
            <ul className="space-y-1.5">
              {others.map((s) => (
                <li key={s} className="flex items-center justify-between gap-2 rounded-md bg-surface-1 p-2">
                  <code className="t-mono min-w-0 flex-1 truncate">{s}</code>
                  {node.is_bridge && (
                    <Badge size="sm" variant="attention">
                      bridge
                    </Badge>
                  )}
                </li>
              ))}
            </ul>
          )}
          {!node.is_bridge && others.length === 1 && (
            <p className="t-meta mt-2 text-muted-foreground">
              One other silo reached. Real, but <strong>not</strong> a bridge —
              nothing here is transitory between two systems.
            </p>
          )}
        </div>
      </CardContent>
    </Card>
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