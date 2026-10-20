"use client";

/**
 * The silo map.
 *
 * One cluster per database, three levels deep. The level that opens is the one
 * that answers the question this screen exists for: which databases connect to
 * which, and how. Tables and columns are one click further in, not a different
 * mode competing for the same toolbar.
 *
 * HONESTY, unchanged and deliberate:
 *   - the page says when the pair list is truncated, and by how much;
 *   - `RouteSignalNote` names a dead resource by route instead of letting the
 *     global `/overview` probe speak for a screen it is not showing;
 *   - the table graph is never replaced by a fixture when the backend is down.
 */

import * as React from "react";
import { ChevronRight, Database, GitMerge, RefreshCw } from "lucide-react";
import { toast } from "sonner";

import { PageShell } from "@/components/page-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { DataSourceCallout } from "@/components/data-source-notice";
import { BRIDGE_NODE_CAP, SiloMap, deriveBridgeTables, deriveDbLinks } from "@/components/silo-map";
import type { BridgePath, DbLink, MapLevel, SiloSelection } from "@/components/silo-map";
import { SiloMapAlt, SiloMapKey } from "@/components/silo-map-key";
import { useResource } from "@/components/use-resource";
import {
  getPairs,
  getRelationshipGraph,
  getSiloAssets,
  getSilos,
  submitReview,
} from "@/lib/api";
import { buildEngineMap, engineFor, withDeclaredEngines } from "@/lib/engines";
import type { EngineRef } from "@/lib/engines";
import { useResolvedTokens } from "@/lib/token-colors";

/** The largest page `/api/pairs` will serve; it caps `limit` at 1000. */
const MAP_LIMIT = 1000;

/** Its node and bridge lists are complete whatever this is. */
const GRAPH_MAX_EDGES = 5000;

/** Read the OS setting, and keep reading it: the user can change it mid-session. */
function useReducedMotion(): boolean {
  const [reduced, setReduced] = React.useState(false);
  React.useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setReduced(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);
  return reduced;
}

export default function MapPage() {
  const reducedMotion = useReducedMotion();

  const res = useResource<Awaited<ReturnType<typeof getPairs>>>(
    () => getPairs({ limit: MAP_LIMIT }),
    [],
  );
  const graphRes = useResource<Awaited<ReturnType<typeof getRelationshipGraph>>>(
    () => getRelationshipGraph({ maxEdges: GRAPH_MAX_EDGES }),
    [],
  );
  const graph = graphRes.data ?? null;

  const siloRes = useResource<Awaited<ReturnType<typeof getSilos>>>(() => getSilos(), []);
  const engines = React.useMemo(
    () => withDeclaredEngines(buildEngineMap(siloRes.data?.items ?? []), graph?.nodes ?? []),
    [siloRes.data, graph],
  );

  const [engineFilter, setEngineFilter] = React.useState("__all__");
  const [level, setLevel] = React.useState<MapLevel>("db");
  const [focusSilo, setFocusSilo] = React.useState<string | null>(null);
  const [focusTable, setFocusTable] = React.useState<string | null>(null);
  const [pickedLink, setPickedLink] = React.useState<string | null>(null);

  const matchesEngine = React.useCallback(
    (name: string) => engineFilter === "__all__" || engineFor(engines, name).id === engineFilter,
    [engineFilter, engines],
  );

  /** The silo filter is expressed through the level: picking one drills in. */
  const visibleGraph = React.useMemo(() => {
    if (!graph) return null;
    if (engineFilter === "__all__") return graph;
    const nodes = graph.nodes.filter((n) => matchesEngine(n.silo));
    const ids = new Set(nodes.map((n) => n.id));
    return {
      ...graph,
      nodes,
      bridges: graph.bridges.filter((b) => ids.has(b.id)),
      edges: graph.edges.filter((e) => ids.has(e.left) && ids.has(e.right)),
    };
  }, [graph, engineFilter, matchesEngine]);

  const links = React.useMemo(
    () => (visibleGraph ? deriveDbLinks(visibleGraph) : []),
    [visibleGraph],
  );

  const dbNames = React.useMemo(() => {
    const set = new Set<string>();
    for (const n of visibleGraph?.nodes ?? []) set.add(n.silo);
    return [...set].sort();
  }, [visibleGraph]);

  const engineOptions = React.useMemo(() => {
    const map = new Map<string, EngineRef>();
    for (const e of engines.values()) map.set(e.id, e);
    return [...map.values()].sort(
      (a, b) => a.slot - b.slot || a.cycle - b.cycle || a.id.localeCompare(b.id),
    );
  }, [engines]);

  /**
   * The asset catalogue for the open silo. Only read once a silo is actually
   * open: the graph payload counts a table's columns but never names them, so
   * the column level has nothing to draw without this.
   */
  const assetsRes = useResource<Awaited<ReturnType<typeof getSiloAssets>>>(
    () =>
      focusSilo
        ? getSiloAssets(focusSilo, { limit: 50 })
        : Promise.resolve({ items: [], total: 0, count: 0, offset: 0, limit: 50 }),
    [focusSilo],
  );

  const focusColumns = React.useMemo(() => {
    if (!focusSilo || !focusTable) return [];
    const asset = (assetsRes.data?.items ?? []).find((a) => {
      const id = `${a.silo}${a.schema ? `.${a.schema}` : ""}.${a.name}`;
      return id === focusTable || a.name === focusTable;
    });
    return asset?.columns ?? [];
  }, [focusSilo, focusTable, assetsRes.data]);

  const onSelect = React.useCallback((sel: SiloSelection) => {
    // Picking a line is not drilling in: it changes the panel, and the panel is
    // where the route is spelled out. Handled first so a tap on a line never
    // silently changes the level the reader is standing on.
    if (sel.edgeKey !== undefined) {
      setPickedLink(sel.edgeKey);
      return;
    }
    setPickedLink(null);
    if (sel.level === "db") {
      setLevel("db");
      setFocusSilo(null);
      setFocusTable(null);
      return;
    }
    if (sel.level === "table") {
      setLevel("table");
      setFocusSilo(sel.silo ?? null);
      setFocusTable(sel.table ?? null);
      return;
    }
    setLevel("column");
    setFocusSilo(sel.silo ?? null);
    setFocusTable(sel.table ?? null);
  }, []);

  const pairs = React.useMemo(() => res.data?.items ?? [], [res.data]);
  const totalPairs = res.data?.total ?? 0;
  const truncated = totalPairs > pairs.length;

  const relatedPairs = React.useMemo(() => {
    if (!focusTable) return [];
    const asset = focusTable.split(".").pop();
    return pairs.filter((p) => p.left.asset === asset || p.right.asset === asset);
  }, [pairs, focusTable]);

  const onDecide = React.useCallback(
    async (decision: "accept" | "reject" | "unsure") => {
      const p = relatedPairs[0];
      if (!p) return;
      const ref = (r: typeof p.left) =>
        [r.silo, r.schema, r.asset, r.column].filter(Boolean).join(".");
      try {
        await submitReview(`${ref(p.left)}<->${ref(p.right)}`, decision);
        toast.success(
          `Pair ${decision === "accept" ? "accepted" : decision === "reject" ? "rejected" : "flagged"}`,
          { description: `${p.left.column} ↔ ${p.right.column}, written to the audit log.` },
        );
      } catch (e) {
        toast.error("Review not submitted", {
          description: e instanceof Error ? e.message : String(e),
        });
      }
    },
    [relatedPairs],
  );

  const directCount = links.filter((l) => l.edgeClass === "direct").length;
  const viaCount = links.filter((l) => l.edgeClass === "via-bridge").length;

  /**
   * The route the reader picked on the canvas, and the bridge tables the canvas
   * drew. Both come from `deriveDbLinks`, the same function that produced the
   * pixels: a count on screen that a different function produced is a count that
   * can disagree with the picture next to it.
   */
  const bridgeTables = React.useMemo(() => deriveBridgeTables(links), [links]);
  const pathsCollapsed = bridgeTables.size > BRIDGE_NODE_CAP;
  const picked = pickedLink ? (links.find((l) => l.key === pickedLink) ?? null) : null;

  /**
   * `getRelationshipGraph` resolves to `null` on every failure and never
   * rejects, so `error` stays null and this is the only way to tell "the read
   * failed" from "the weave found no relationships". They are different screens:
   * one asks the operator to fix something, the other asks them to go and run a
   * weave. Printing the second when the first happened tells the operator their
   * graph is empty when nobody has read it.
   */
  const graphReadFailed = !graphRes.loading && graph === null;

  return (
    <PageShell
      reads={["/api/graph", "/api/pairs"]}
      title="Silo map"
      subtitle={
        truncated
          ? `The first ${pairs.length.toLocaleString()} of ${totalPairs.toLocaleString()} classified pairs. The graph is capped at ${MAP_LIMIT.toLocaleString()}.`
          : "Which databases connect to which, and how."
      }
      status={
        res.loading || graphRes.loading
          ? { label: "loading", tone: "neutral" }
          : {
              label: `${dbNames.length} databases · ${directCount} direct · ${viaCount} via a bridge`,
              tone: links.length ? "match" : "neutral",
            }
      }
      eyebrow="Evidence"
      padded={false}
    >
      <div className="flex flex-col gap-3 p-4 sm:p-6">
        <DataSourceCallout />

        <nav aria-label="Map level" className="flex items-center gap-1 text-xs">
          <Breadcrumb
            label="Databases"
            active={level === "db"}
            onClick={() => onSelect({ level: "db" })}
          />
          {focusSilo && (
            <>
              <ChevronRight aria-hidden className="h-3 w-3 text-muted-foreground" />
              <Breadcrumb
                label={focusSilo}
                mono
                active={level === "table"}
                onClick={() => onSelect({ level: "table", silo: focusSilo })}
              />
            </>
          )}
          {level === "column" && focusTable && (
            <>
              <ChevronRight aria-hidden className="h-3 w-3 text-muted-foreground" />
              <Breadcrumb label={focusTable.split(".").pop() ?? focusTable} mono active />
            </>
          )}
        </nav>

        <div className="flex flex-wrap items-center gap-2">
          <Select value={engineFilter} onValueChange={setEngineFilter}>
            <SelectTrigger className="w-[13rem]" aria-label="Filter the map by engine">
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

          <Button variant="outline" size="sm" onClick={graphRes.reload} disabled={graphRes.loading}>
            <RefreshCw aria-hidden className="h-3.5 w-3.5" />
            <span className="sr-only sm:not-sr-only">Refresh</span>
          </Button>
        </div>

        <div className="grid min-h-0 grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1fr)_21rem]">
          <div className="flex min-h-[24rem] flex-col gap-3 xl:h-[calc(100dvh-17rem)] xl:min-h-[28rem]">
            <div className="min-h-0 flex-1">
              {graphRes.loading ? (
                <Skeleton variant="block" className="h-full min-h-[24rem]" />
              ) : graphReadFailed ? (
                <EmptyState
                  icon={Database}
                  title="The relationship graph could not be read"
                  description="Nothing below has been loaded, so this map is not showing an empty mesh, it is showing nothing. The health report above names the reason when the backend can reach it."
                  action={
                    <Button variant="outline" size="sm" onClick={graphRes.reload}>
                      <RefreshCw aria-hidden className="h-3.5 w-3.5" />
                      Try again
                    </Button>
                  }
                />
              ) : !visibleGraph || visibleGraph.nodes.length === 0 ? (
                <EmptyState
                  icon={Database}
                  title="No relationships to map yet"
                  description="Run a weave from the top bar, or register two silos that share an identifier."
                />
              ) : (
                <SiloMap
                  graph={visibleGraph}
                  engines={engines}
                  level={level}
                  focusSilo={focusSilo}
                  focusColumns={focusColumns}
                  onSelect={onSelect}
                  selectedLink={pickedLink}
                  reducedMotion={reducedMotion}
                  height="100%"
                />
              )}
            </div>
            <SiloMapAlt
              level={level}
              links={links}
              nodes={
                level === "db"
                  ? []
                  : (visibleGraph?.nodes ?? []).filter((n) => n.silo === focusSilo)
              }
              engines={engines}
              siloCount={dbNames.length}
            />
          </div>

          <aside aria-label="Map detail" className="space-y-3 xl:overflow-y-auto">
            <RoutePanel
              links={links}
              picked={picked}
              bridgeTables={bridgeTables.size}
              collapsed={pathsCollapsed}
              onPick={setPickedLink}
              onOpenBridge={(silo, asset) => onSelect({ level: "table", silo, table: asset })}
            />

            <SiloMapKey
              level={level}
              engines={engines}
              colors={useResolvedTokens([
                "--match",
                "--candidate",
                "--border",
                "--attention",
                ...Array.from({ length: 6 }, (_, i) => `--engine-${i + 1}`),
              ])}
              links={links}
              defaultOpen={level !== "db"}
            />

            {level !== "db" && focusSilo && (
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle>{focusSilo}</CardTitle>
                </CardHeader>
                <CardContent className="space-y-2">
                  <dl className="space-y-1 text-xs">
                    <div className="flex justify-between gap-2">
                      <dt className="t-label text-muted-foreground">Engine</dt>
                      <dd className="t-mono">{engineFor(engines, focusSilo).label}</dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="t-label text-muted-foreground">Tables</dt>
                      <dd className="t-mono">
                        {(visibleGraph?.nodes ?? []).filter((n) => n.silo === focusSilo).length}
                      </dd>
                    </div>
                  </dl>
                  <p className="t-meta text-muted-foreground">
                    Open a table to see its columns and the evidence behind them.
                  </p>
                </CardContent>
              </Card>
            )}

            {level === "column" && focusTable && relatedPairs.length > 0 && (
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle>Evidence</CardTitle>
                </CardHeader>
                <CardContent className="space-y-2">
                  <p className="t-meta text-muted-foreground">
                    {relatedPairs.length} pair{relatedPairs.length === 1 ? "" : "s"} touch this table.
                  </p>
                  <ul className="space-y-1.5">
                    {relatedPairs.slice(0, 6).map((p, i) => (
                      <li key={i} className="rounded-md bg-surface-1 p-2">
                        <div className="flex items-center justify-between gap-2">
                          <code className="t-mono min-w-0 truncate">
                            {p.left.column} ↔ {p.right.column}
                          </code>
                          <Badge size="sm" variant={p.promotion === "MATCH" ? "match" : "candidate"}>
                            {p.promotion}
                          </Badge>
                        </div>
                      </li>
                    ))}
                  </ul>
                  <div className="flex flex-wrap gap-2 border-t pt-3">
                    <Button size="sm" onClick={() => onDecide("accept")}>Accept first</Button>
                    <Button size="sm" variant="outline" onClick={() => onDecide("reject")}>Reject first</Button>
                    <Button size="sm" variant="ghost" onClick={() => onDecide("unsure")}>
                      Needs review
                    </Button>
                  </div>
                </CardContent>
              </Card>
            )}

            {level !== "db" && (
              <p className="t-meta text-muted-foreground">
                <GitMerge aria-hidden className="mr-1 inline h-3 w-3" />
                A bridge is a table reaching two or more databases other than its
                own. It is the translation between them.
              </p>
            )}
          </aside>
        </div>
      </div>
    </PageShell>
  );
}

/**
 * The routes between databases, in words.
 *
 * The canvas draws the path; this is the same path written out, because a
 * drawing is a claim and a sentence is a claim you can check. Every row is a
 * button, so the whole map is reachable with Tab and Enter without a pointer,
 * and the bridge table inside a route is a link into the database that owns it.
 *
 * It is deliberately a list and not a table of every field: this panel answers
 * "how do these two talk to each other", which is the question the screen is
 * for. The full projection — every link with its counts, sortable and
 * filterable — sits in the table beside the canvas.
 */
function RoutePanel({
  links,
  picked,
  bridgeTables,
  collapsed,
  onPick,
  onOpenBridge,
}: {
  links: DbLink[];
  picked: DbLink | null;
  bridgeTables: number;
  collapsed: boolean;
  onPick: (key: string | null) => void;
  onOpenBridge: (silo: string, asset: string) => void;
}) {
  const routes = links.flatMap((l): { link: DbLink; path: BridgePath | null }[] =>
    l.edgeClass === "direct"
      ? [{ link: l, path: null }]
      : l.paths.map((path) => ({ link: l, path })),
  );

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle>How these databases connect</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        {routes.length === 0 ? (
          <p className="t-meta text-muted-foreground">
            No database reaches another. Register two silos that share an
            identifier, or run a weave.
          </p>
        ) : (
          <>
            {collapsed && (
              <p className="t-meta text-attention-ink">
                {bridgeTables} bridge tables reach across this map. That is more
                than the canvas draws one by one, so the names are on the lines
                instead. The list below is complete.
              </p>
            )}
            <ul className="space-y-1">
              {routes.map(({ link, path }) => {
                const on = picked?.key === link.key;
                const head = `${link.a} and ${link.b}`;
                return (
                  <li key={`${link.key}:${path?.tableId ?? "direct"}`}>
                    <button
                      type="button"
                      aria-pressed={on}
                      onClick={() => onPick(on ? null : link.key)}
                      className={`w-full rounded-md border px-2 py-1.5 text-left text-xs ${
                        on
                          ? "border-[var(--attention)] bg-surface-1"
                          : "border-transparent hover:bg-surface-1"
                      }`}
                    >
                      <span className="flex items-baseline gap-1.5">
                        <Badge size="sm" variant={link.edgeClass === "direct" ? "match" : "candidate"}>
                          {link.edgeClass === "direct" ? "DIRECT" : "VIA A BRIDGE"}
                        </Badge>
                        <span className="t-mono min-w-0 truncate">{head}</span>
                      </span>
                      <span className="t-meta mt-0.5 block text-muted-foreground">
                        {path
                          ? `${path.from} carries ${path.conceptOut} into ${path.table}, and ${path.table} carries ${path.conceptIn} into ${path.into}.`
                          : `${link.a} and ${link.b} share ${link.concepts.join(", ")} with no table in between.`}
                      </span>
                    </button>

                    {on &&
                      path &&
                      bridgeTables > 0 && (
                        <p className="mt-1 pl-2 text-xs">
                          <span className="t-label text-muted-foreground">
                            {path.table} lives in{" "}
                          </span>
                          <Button
                            variant="link"
                            size="sm"
                            className="h-auto p-0 align-baseline"
                            onClick={() => onOpenBridge(path.tableSilo, path.table)}
                          >
                            {path.tableSilo}
                          </Button>
                        </p>
                      )}
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </CardContent>
    </Card>
  );
}

function Breadcrumb({
  label,
  mono,
  active,
  onClick,
}: {
  label: string;
  mono?: boolean;
  active: boolean;
  onClick?: () => void;
}) {
  const cls = mono ? "t-mono" : "";
  if (!onClick) {
    return (
      <span aria-current={active ? "page" : undefined} className={`${cls} px-1.5 py-0.5 font-semibold`}>
        {label}
      </span>
    );
  }
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className={`${cls} rounded-sm px-1.5 py-0.5 ${active ? "font-semibold" : "text-muted-foreground hover:text-foreground"}`}
    >
      {label}
    </button>
  );
}