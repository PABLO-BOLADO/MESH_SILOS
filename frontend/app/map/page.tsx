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
import { ArrowLeft, ChevronRight, Database, GitMerge, RefreshCw } from "lucide-react";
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
import { clusterName } from "@/lib/naming";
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

  /**
   * The name of the open table.
   *
   * The graph identifies a table as `silo[.schema].asset`, and an asset name
   * may itself carry a dot — `clientes.csv` — so splitting the id on a dot
   * yields "csv" and the screen calls a table "csv". The name comes from the
   * graph node instead, which knows what the asset is called.
   */
  const focusAsset = React.useMemo(() => {
    if (!focusTable) return null;
    const node = (visibleGraph?.nodes ?? []).find((n) => n.id === focusTable);
    if (node) return node.asset;
    const asset = (assetsRes.data?.items ?? []).find((a) => {
      const id = `${a.silo}${a.schema ? `.${a.schema}` : ""}.${a.name}`;
      return id === focusTable || a.name === focusTable;
    });
    return asset?.name ?? null;
  }, [focusTable, visibleGraph, assetsRes.data]);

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

  /**
   * Escape goes back a level, **from wherever the focus is**.
   *
   * The canvas used to own the Escape key, which meant the way out only
   * existed while the reader happened to be inside the graph. A reader who
   * had tabbed to the filter, or to the panel, had no way back at all. The
   * key is the page's now.
   *
   * A popup that is open keeps its own Escape: closing a dropdown is not
   * "leave the database", and a reader who opens the engine filter and
   * presses Escape must not be teleported to the top of the map.
   */
  React.useEffect(() => {
    if (level === "db") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      const target = e.target as HTMLElement | null;
      if (
        target?.closest?.(
          '[role="listbox"], [role="dialog"], [role="menu"], [role="alertdialog"], [data-radix-popper-content-wrapper]',
        )
      ) {
        return;
      }
      e.preventDefault();
      setLevel("db");
      setFocusSilo(null);
      setFocusTable(null);
      setPickedLink(null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [level]);

  const pairs = React.useMemo(() => res.data?.items ?? [], [res.data]);
  const totalPairs = res.data?.total ?? 0;
  const truncated = totalPairs > pairs.length;

  const relatedPairs = React.useMemo(() => {
    if (!focusAsset) return [];
    return pairs.filter((p) => p.left.asset === focusAsset || p.right.asset === focusAsset);
  }, [pairs, focusAsset]);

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

        <LevelBar
          level={level}
          silo={focusSilo}
          table={focusAsset}
          onGo={onSelect}
        />
        <LevelAnnouncement level={level} silo={focusSilo} table={focusAsset} />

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
                  {/* The name as the operator wrote it, never rewritten, and
                      the second level under it: the engine and the count, or
                      only the count when the name already says the engine. */}
                  <CardTitle className="truncate" title={focusSilo}>
                    {focusSilo}
                  </CardTitle>
                  <p className="t-meta mt-0.5 text-muted-foreground">
                    {clusterName(
                      focusSilo,
                      engineFor(engines, focusSilo).label,
                      (visibleGraph?.nodes ?? []).filter((n) => n.silo === focusSilo).length,
                    ).subtitle}
                  </p>
                </CardHeader>
                <CardContent className="space-y-2">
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

/**
 * Where you are, and the one gesture that gets you out.
 *
 * The old breadcrumb was a row of `text-xs` between the filters, and it was
 * lost: a reader two levels down could not tell which level they were on, and
 * the only way back was the Escape key **inside the canvas**, which does
 * nothing if the focus is anywhere else.
 *
 * So this is a bar, not a crumb: the level is written in words, the way out is
 * a button with a name, and the change is announced. The key is handled at the
 * page level too, so Escape works from any focus.
 */
function LevelBar({
  level,
  silo,
  table,
  onGo,
}: {
  level: MapLevel;
  silo: string | null;
  table: string | null;
  onGo: (sel: SiloSelection) => void;
}) {
  const tableName = table ?? null;
  const where =
    level === "db"
      ? "All databases"
      : level === "table"
        ? `Tables in ${silo}`
        : `Columns of ${tableName} in ${silo}`;

  return (
    <nav
      aria-label="Map level"
      className="flex flex-wrap items-center gap-x-2 gap-y-2 rounded-lg border border-hairline bg-surface-1 px-3 py-2"
    >
      <span className="t-label shrink-0 text-muted-foreground">You are at</span>
      <span className="text-sm font-semibold">{where}</span>

      {level !== "db" && (
        <>
          <span aria-hidden className="hidden text-muted-foreground sm:inline">
            ·
          </span>
          <div className="flex flex-wrap items-center gap-1 text-sm">
            <LevelChip
              label="Databases"
              onClick={() => onGo({ level: "db" })}
            />
            {silo && (
              <>
                <ChevronRight aria-hidden className="h-3.5 w-3.5 text-muted-foreground" />
                <LevelChip
                  label={silo}
                  mono
                  active={level === "table"}
                  onClick={() => onGo({ level: "table", silo })}
                />
              </>
            )}
            {level === "column" && tableName && (
              <>
                <ChevronRight aria-hidden className="h-3.5 w-3.5 text-muted-foreground" />
                <span className="t-mono rounded-sm bg-surface-2 px-1.5 py-0.5">{tableName}</span>
              </>
            )}
          </div>
        </>
      )}

      {level !== "db" && (
        <Button
          variant="outline"
          size="sm"
          className="ml-auto"
          onClick={() => onGo({ level: "db" })}
        >
          <ArrowLeft aria-hidden className="h-3.5 w-3.5" />
          All databases
        </Button>
      )}
    </nav>
  );
}

function LevelChip({
  label,
  mono,
  active = false,
  onClick,
}: {
  label: string;
  mono?: boolean;
  active?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className={`${mono ? "t-mono" : ""} rounded-sm px-1.5 py-0.5 ${
        active
          ? "bg-surface-2 font-semibold"
          : "text-muted-foreground hover:text-foreground hover:bg-surface-2"
      }`}
    >
      {label}
    </button>
  );
}

/**
 * The level, announced.
 *
 * A screen reader that is told "the map changed" has learned nothing. This
 * says where the reader now is, in the same words the bar shows.
 */
function LevelAnnouncement({
  level,
  silo,
  table,
}: {
  level: MapLevel;
  silo: string | null;
  table: string | null;
}) {
  const tableName = table ?? null;
  const text =
    level === "db"
      ? "All databases. The whole mesh."
      : level === "table"
        ? `Tables in ${silo}.`
        : `Columns of ${tableName} in ${silo}.`;
  return (
    <p aria-live="polite" className="sr-only">
      {text}
    </p>
  );
}
