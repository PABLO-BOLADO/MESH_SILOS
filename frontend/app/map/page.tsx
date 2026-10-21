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
import { ArrowLeft, ChevronRight, Database, Download, GitMerge, Package, RefreshCw } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { PageShell } from "@/components/page-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { DataSourceCallout } from "@/components/data-source-notice";
import { BRIDGE_NODE_CAP, SiloMap, deriveBridgeTables, deriveDbLinks } from "@/components/silo-map";
import type { DbLink, MapLevel, SiloSelection } from "@/components/silo-map";
import { SiloMapKey } from "@/components/silo-map-key";
import { ALL, EMPTY_FILTERS, MapFilterBar } from "@/components/map-filters";
import type { MapFilters } from "@/components/map-filters";
import { SortableTable, toCsv } from "@/components/map-table";
import type { TableColumn } from "@/components/map-table";
import { useResource } from "@/components/use-resource";
import {
  getPairs,
  getRelationshipGraph,
  getSiloAssets,
  getSilos,
  submitReview,
} from "@/lib/api";
import { getPairsVerified } from "@/lib/verified-api";
import { buildEngineMap, engineFor, withDeclaredEngines } from "@/lib/engines";
import type { EngineRef } from "@/lib/engines";
import { clusterName } from "@/lib/naming";
import catalogue from "@/lib/i18n/routes/map.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";
import { useResolvedTokens } from "@/lib/token-colors";

/** The largest page `/api/pairs` will serve; it caps `limit` at 1000. */
const MAP_LIMIT = 1000;

/**
 * One row of the table, whatever the level.
 *
 * A discriminated union rather than three shapes, so that the table component
 * is written once and the level only chooses the columns and the rows.
 */
type MapRow =
  | {
      kind: "route";
      key: string;
      from: string;
      to: string;
      cls: "direct" | "via-bridge";
      concept: string;
      bridge: string;
      links: number;
    }
  | {
      kind: "table";
      key: string;
      name: string;
      engine: string;
      columns: number;
      rows: number;
      bridge: boolean;
      reaches: string;
    }
  | {
      kind: "column";
      key: string;
      column: string;
      pairs: number;
      promotion: string;
      score: number | null;
      other: string;
    };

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

registerCatalogue("map", catalogue);

export default function MapPage() {
  const reducedMotion = useReducedMotion();
  const { t } = useI18n();

  const res = useResource<Awaited<ReturnType<typeof getPairs>>>(
    () => getPairsVerified({ limit: MAP_LIMIT }),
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

  const [filters, setFilters] = React.useState<MapFilters>(EMPTY_FILTERS);
  const [level, setLevel] = React.useState<MapLevel>("db");
  const [focusSilo, setFocusSilo] = React.useState<string | null>(null);
  const [focusTable, setFocusTable] = React.useState<string | null>(null);
  const [pickedLink, setPickedLink] = React.useState<string | null>(null);

  const matchesEngine = React.useCallback(
    (name: string) => filters.engine === ALL || engineFor(engines, name).id === filters.engine,
    [filters.engine, engines],
  );

  /**
   * The graph under the filters.
   *
   * The engine and the database filters AND together, and they are applied to
   * the **nodes**: a node whose silo is filtered out takes its edges with it,
   * because an edge to a database that is not on the screen is a line to
   * nowhere. The class filter does not live here: a class is a property of a
   * *route*, and a route is not a node.
   */
  const visibleGraph = React.useMemo(() => {
    if (!graph) return null;
    if (filters.engine === ALL && !filters.silo) return graph;
    const nodes = graph.nodes.filter(
      (n) => matchesEngine(n.silo) && (!filters.silo || n.silo === filters.silo),
    );
    const ids = new Set(nodes.map((n) => n.id));
    return {
      ...graph,
      nodes,
      bridges: graph.bridges.filter((b) => ids.has(b.id)),
      edges: graph.edges.filter((e) => ids.has(e.left) && ids.has(e.right)),
    };
  }, [graph, filters.engine, filters.silo, matchesEngine]);

  /**
   * The routes on screen.
   *
   * The class filter is applied **here as well as in the canvas**. The canvas
   * derives its own links from the graph, and if the table did not apply the
   * same filter the two would disagree about what is on screen — the table
   * listing four routes the canvas is not drawing, with no way for the reader
   * to tell which of the two is lying.
   */
  const links = React.useMemo(() => {
    const all = visibleGraph ? deriveDbLinks(visibleGraph) : [];
    if (filters.class === "all") return all;
    return all.filter((l) => l.edgeClass === filters.class);
  }, [visibleGraph, filters.class]);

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
  /**
   * A failed pair read is not an empty crosswalk.
   *
   * `res.error` was declared here and never read, so a read that failed left
   * the map showing "no routes" — which is a claim about the data, and a false
   * one: the routes were not counted, they were never read. The banner says
   * the data is unverified; this says the count is unknown.
   */
  const pairsReadFailed = Boolean(res.error);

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
          decision === "accept"
            ? t("app.map.toast.pairAccepted")
            : decision === "reject"
              ? t("app.map.toast.pairRejected")
              : t("app.map.toast.pairFlagged"),
          {
            description: t("app.map.toast.pairDescription", {
              left: p.left.column,
              right: p.right.column,
            }),
          },
        );
      } catch (e) {
        toast.error(t("app.map.toast.reviewFailed"), {
          description: e instanceof Error ? e.message : String(e),
        });
      }
    },
    [relatedPairs, t],
  );

  /**
   * The rows of the table, per level.
   *
   * Three projections of the same data the canvas draws, so that the table is
   * never a second source of truth: the routes at the database level, the
   * tables at the table level, the columns and their evidence at the column
   * level. Every row is built from the payload the canvas is built from.
   */
  const rows = React.useMemo<MapRow[]>(() => {
    if (level === "db") {
      return links.flatMap((l): MapRow[] =>
        l.edgeClass === "direct"
          ? [
              {
                kind: "route",
                key: l.key,
                from: l.a,
                to: l.b,
                cls: "direct",
                concept: l.concepts.join(", "),
                bridge: "",
                links: l.links,
              },
            ]
          : l.paths.map((p) => ({
              kind: "route",
              key: `${l.key}:${p.tableId}:${p.conceptIn}`,
              from: l.a,
              to: l.b,
              cls: "via-bridge",
              concept: p.conceptIn,
              bridge: p.table,
              links: l.links,
            })),
      );
    }
    if (level === "table" && focusSilo) {
      return (visibleGraph?.nodes ?? [])
        .filter((n) => n.silo === focusSilo)
        .map((n) => {
          const asset = (assetsRes.data?.items ?? []).find((a) => {
            const id = `${a.silo}${a.schema ? `.${a.schema}` : ""}.${a.name}`;
            return id === n.id || a.name === n.asset;
          });
          return {
            kind: "table" as const,
            key: n.id,
            name: n.asset,
            engine: engineFor(engines, focusSilo).label,
            columns: asset?.columns.length ?? n.columns,
            rows: n.row_count,
            bridge: n.is_bridge,
            reaches: n.silos_reached.filter((s) => s !== n.silo).join(", ") || "none",
          };
        });
    }
    if (level === "column") {
      return focusColumns.map((c) => {
        const touching = relatedPairs.filter((p) => p.left.column === c || p.right.column === c);
        const best = touching[0];
        const other = best
          ? best.left.column === c
            ? `${best.right.silo}.${best.right.asset}.${best.right.column}`
            : `${best.left.silo}.${best.left.asset}.${best.left.column}`
          : "";
        return {
          kind: "column" as const,
          key: c,
          column: c,
          pairs: touching.length,
          promotion: best?.promotion ?? "NO EVIDENCE",
          score: best?.best_score ?? null,
          other,
        };
      });
    }
    return [];
  }, [level, links, focusSilo, visibleGraph, assetsRes.data, engines, focusColumns, relatedPairs]);

  /** The columns of the table, per level. The shape is the same every time. */
  const columns = React.useMemo<TableColumn<MapRow>[]>(() => {
    /**
     * The level decides the kind of row, so the narrowing is safe — and it
     * has to be a narrowing, because one table component is written once for
     * three shapes.
     */
    const asRoute = (r: MapRow) => r as Extract<MapRow, { kind: "route" }>;
    const asTable = (r: MapRow) => r as Extract<MapRow, { kind: "table" }>;
    const asColumn = (r: MapRow) => r as Extract<MapRow, { kind: "column" }>;

    if (level === "db") {
      return [
        { key: "from", header: t("app.table.column.from"), value: (r) => asRoute(r).from, mono: true, clip: "max-w-[5.5rem]" },
        { key: "to", header: t("app.table.column.to"), value: (r) => asRoute(r).to, mono: true, clip: "max-w-[5.5rem]" },
        {
          key: "cls",
          header: t("app.table.column.how"),
          value: (r) => asRoute(r).cls,
          render: (r) => (
            /* The short word: the panel and the legend carry the full phrase,
               and a column of "VIA A BRIDGE" is a column of two lines. */
            <Badge size="sm" variant={asRoute(r).cls === "direct" ? "match" : "candidate"}>
              {asRoute(r).cls === "direct" ? t("app.map.badge.direct") : t("app.map.badge.bridge")}
            </Badge>
          ),
        },
        {
          key: "bridge",
          header: t("app.table.column.bridge"),
          value: (r) => asRoute(r).bridge,
          mono: true,
          clip: "max-w-[5.5rem]",
          render: (r) =>
            asRoute(r).bridge ? (
              <span className="block truncate max-w-[5.5rem]" title={asRoute(r).bridge}>
                {asRoute(r).bridge}
              </span>
            ) : (
              <span className="text-muted-foreground">—</span>
            ),
        },
        {
          key: "concept",
          header: t("app.table.column.key"),
          value: (r) => asRoute(r).concept,
          mono: true,
          clip: "max-w-[4.5rem]",
          render: (r) => {
            const parts = asRoute(r).concept.split(", ");
            return (
              <span
                className="block truncate max-w-[4.5rem]"
                title={asRoute(r).concept}
              >
                {parts[0]}
                {parts.length > 1 ? ` +${parts.length - 1}` : ""}
              </span>
            );
          },
        },
      ];
    }
    if (level === "table") {
      return [
        { key: "name", header: t("app.table.column.name"), value: (r) => asTable(r).name, mono: true, clip: "max-w-[5.5rem]" },
        { key: "engine", header: t("app.table.column.engine"), value: (r) => asTable(r).engine, mono: true },
        { key: "columns", header: t("app.table.column.columns"), value: (r) => asTable(r).columns, numeric: true },
        { key: "rows", header: t("app.table.column.rows"), value: (r) => asTable(r).rows, numeric: true },
        {
          key: "bridge",
          header: t("app.table.column.bridge"),
          value: (r) => (asTable(r).bridge ? "yes" : "no"),
          render: (r) =>
            asTable(r).bridge ? (
              <Badge size="sm" variant="attention">
                {t("app.map.badge.isBridge")}
              </Badge>
            ) : (
              <span className="text-muted-foreground">—</span>
            ),
        },
        {
          key: "reaches",
          header: t("app.table.column.reaches"),
          value: (r) => asTable(r).reaches,
          mono: true,
          clip: "max-w-[5rem]",
        },
      ];
    }
    return [
      { key: "column", header: t("app.table.column.column"), value: (r) => asColumn(r).column, mono: true, clip: "max-w-[5.5rem]" },
      { key: "pairs", header: t("app.table.column.pairs"), value: (r) => asColumn(r).pairs, numeric: true },
      {
        key: "promotion",
        header: t("app.table.column.verdict"),
        value: (r) => asColumn(r).promotion,
        render: (r) => (
          <Badge
            size="sm"
            variant={
              asColumn(r).promotion === "MATCH"
                ? "match"
                : asColumn(r).promotion === "NO EVIDENCE"
                  ? "neutral"
                  : "candidate"
            }
          >
            {asColumn(r).promotion}
          </Badge>
        ),
      },
      { key: "score", header: t("app.table.column.score"), value: (r) => asColumn(r).score ?? 0, numeric: true },
      {
        key: "other",
        header: t("app.table.column.matchedWith"),
        value: (r) => asColumn(r).other,
        mono: true,
        clip: "max-w-[6rem]",
      },
    ];
  }, [level, t]);

  /** The search narrows the **table**, and only the table. */
  const visibleRows = React.useMemo(() => {
    const q = filters.search.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter((r) =>
      Object.values(r as Record<string, unknown>).some((v) =>
        String(v).toLowerCase().includes(q),
      ),
    );
  }, [rows, filters.search]);

  const rowsNoun =
    level === "db"
      ? t("app.filter.routes")
      : level === "table"
        ? t("app.filter.tables")
        : t("app.filter.columns");


  const tableCaption =
    level === "db"
      ? t("app.table.routes")
      : level === "table"
        ? t("app.table.tables", { silo: focusSilo ?? "" })
        : t("app.table.columns", { table: focusAsset ?? "" });

  /**
   * Take the rows you are looking at away with you.
   *
   * The steward sees five routes and wants the five in a file. Making them
   * walk to `/artifacts` to find them is the defect this button removes. The
   * CSV is built **from the rows on screen** — the same columns, the same
   * values, the same order — so the file is the view, and the toast says so:
   * it is not the whole crosswalk, and a reader who wants the whole crosswalk
   * has to ask for it.
   *
   * It is built in the browser, from data the browser already has. Nothing is
   * invented and nothing is fetched.
   */
  const downloadView = React.useCallback(() => {
    if (visibleRows.length === 0) return;
    const csv = toCsv(columns, visibleRows);
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `silos-${level}-view.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast.success(t("app.download.done", { rows: visibleRows.length, noun: rowsNoun }), {
      description: t("app.download.description"),
    });
  }, [visibleRows, columns, level, rowsNoun, t]);

  const directCount = links.filter((l) => l.edgeClass === "direct").length;  const viaCount = links.filter((l) => l.edgeClass === "via-bridge").length;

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
      title={t("app.title")}
      subtitle={
        pairsReadFailed
          ? t("app.map.subtitle.pairsUnreadable")
          : truncated
            ? t("app.map.subtitle.truncated", {
                shown: pairs.length.toLocaleString(),
                total: totalPairs.toLocaleString(),
                limit: MAP_LIMIT.toLocaleString(),
              })
            : t("app.subtitle")
      }
      status={
        res.loading || graphRes.loading
          ? { label: t("app.map.status.loading"), tone: "neutral" }
          : {
              label: `${dbNames.length} ${dbNames.length === 1 ? t("app.filter.databaseWordOne") : t("app.filter.databaseWord")} · ${directCount} ${t("app.legend.direct").toLowerCase()} · ${viaCount} ${t("app.legend.bridge").toLowerCase()}`,
              tone: links.length ? "match" : "neutral",
            }
      }
      eyebrow={t("app.map.evidence")}
      padded={false}
    >
      {/*
        The column fills the window, so the canvas and the rows are both on
        screen. A page that scrolls to reach the rows it is showing is a page
        where the rows and the picture are never visible at the same time, and
        a reader who cannot see both cannot check one against the other.
      */}
      <div className="flex flex-col gap-3 p-4 sm:p-6 xl:h-[calc(100dvh-15rem)] xl:min-h-0">
        <DataSourceCallout />

        <LevelBar
          level={level}
          silo={focusSilo}
          table={focusAsset}
          onGo={onSelect}
        />
        <LevelAnnouncement level={level} silo={focusSilo} table={focusAsset} />

        <div className="flex flex-wrap items-start justify-between gap-2">
          <MapFilterBar
            filters={filters}
            onChange={setFilters}
            engines={engineOptions}
            silos={dbNames}
            databases={dbNames.length}
            rows={visibleRows.length}
            rowsNoun={rowsNoun}
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={downloadView}
              disabled={visibleRows.length === 0}
              title={t("app.map.download.title", {
                rows: visibleRows.length,
                noun: rowsNoun,
              })}
            >
              <Download aria-hidden className="h-3.5 w-3.5" />
              <span className="sr-only sm:not-sr-only">{t("app.download")}</span>
            </Button>
            <Button variant="outline" size="sm" onClick={graphRes.reload} disabled={graphRes.loading}>
              <RefreshCw aria-hidden className="h-3.5 w-3.5" />
              <span className="sr-only sm:not-sr-only">{t("common.refresh")}</span>
            </Button>
          </div>
        </div>

        <div className="grid min-h-0 grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1fr)_32rem] xl:shrink-0">
          {/*
            The canvas on the left, the rows on the right.

            Side by side, not stacked: a canvas of 280 pixels cannot show
            seven labelled nodes at a zoom where the labels can be read, and a
            map whose node names are illegible is not a dense map, it is a
            small one. The rows take the column they need and scroll inside
            it; the canvas keeps the height its labels do.
          */}
          <div className="flex min-h-[22rem] flex-col gap-3 xl:h-[calc(100dvh-17rem)] xl:min-h-0">
            <div className="min-h-0 flex-1">
              {graphRes.loading ? (
                <Skeleton variant="block" className="h-full min-h-[22rem]" />
              ) : graphReadFailed ? (
                <EmptyState
                  icon={Database}
                  title={t("app.map.graphUnreadable")}
                  description={t("app.map.graphUnreadable.description")}
                  action={
                    <Button variant="outline" size="sm" onClick={graphRes.reload}>
                      <RefreshCw aria-hidden className="h-3.5 w-3.5" />
                      {t("common.retry")}
                    </Button>
                  }
                />
              ) : !visibleGraph || visibleGraph.nodes.length === 0 ? (
                <EmptyState
                  icon={Database}
                  title={t("app.map.noRelationships")}
                  description={t("app.map.noRelationships.description")}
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
                  classFilter={filters.class}
                  reducedMotion={reducedMotion}
                  height="100%"
                />
              )}
            </div>
          </div>

          <aside
            aria-label={t("app.map.detail.label")}
            className="flex min-h-0 flex-col gap-3 xl:overflow-y-auto"
          >
            <RoutePanel
              links={links}
              picked={picked}
              bridgeTables={bridgeTables.size}
              collapsed={pathsCollapsed}
              onOpenBridge={(silo, asset) => onSelect({ level: "table", silo, table: asset })}
            />

            {/*
              The table, always.

              It is not a `<details>` and it is not a fallback: it is the grid a
              steward works in, sortable and searchable, and it is the thing
              that has to sit beside the canvas. A picture that answers one
              question and leaves the reader with nothing to inspect is the
              defect this band exists to fix.
            */}
            <SortableTable
              columns={columns}
              rows={visibleRows}
              rowKey={(r) => r.key}
              caption={tableCaption}
              pickedKey={pickedLink}
              onPick={
                level === "db"
                  ? (r) => {
                      if (r.kind !== "route") return;
                      const link = links.find((l) => r.key.startsWith(l.key));
                      setPickedLink(link?.key ?? null);
                    }
                  : undefined
              }
              empty={
                level === "db"
                  ? pairsReadFailed
                    ? t("app.map.empty.pairsUnreadable")
                    : t("app.table.empty.routes")
                  : t("app.table.empty.other")
              }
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
                    {t("app.map.openATable")}
                  </p>
                </CardContent>
              </Card>
            )}

            {level === "column" && focusTable && relatedPairs.length > 0 && (
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle>{t("app.map.evidence")}</CardTitle>
                </CardHeader>
                <CardContent className="space-y-2">
                  <p className="t-meta text-muted-foreground">
                    {relatedPairs.length === 1
                      ? t("app.map.evidence.pairs.one", { count: relatedPairs.length })
                      : t("app.map.evidence.pairs.many", { count: relatedPairs.length })}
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
                    <Button size="sm" onClick={() => onDecide("accept")}>
                      {t("app.map.acceptFirst")}
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => onDecide("reject")}>
                      {t("app.map.rejectFirst")}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => onDecide("unsure")}>
                      {t("app.map.needsReview")}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            )}

            {level !== "db" && (
              <p className="t-meta text-muted-foreground">
                <GitMerge aria-hidden className="mr-1 inline h-3 w-3" />
                {t("app.map.bridgeDefinition")}
              </p>
            )}

            {/*
              The translation tables, named.

              A run that classifies a column as an enum or a code writes a
              translation table per concept: the mapping that turns one
              system's codes into another's. Those tables live in the artefacts
              list, not on this screen, so the screen that draws the mesh says
              where they are — a steward looking at a bridge needs to know that
              the mapping is written down somewhere and how to get it.
            */}
            <Card>
              <CardHeader className="pb-2">
                <CardTitle>{t("app.translations.title")}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2">
                <p className="t-meta text-muted-foreground">
                  {t("app.translations.body")}
                </p>
                <Button variant="outline" size="sm" asChild>
                  <Link href="/artifacts">
                    <Package aria-hidden className="h-3.5 w-3.5" />
                    {t("app.translations.open")}
                  </Link>
                </Button>
              </CardContent>
            </Card>
          </aside>
        </div>
      </div>
    </PageShell>
  );
}

/**
 * The route the reader picked, in words.
 *
 * The canvas draws the path and the table lists the routes; this card is the
 * one that **spells the path out**, because a drawing is a claim and a
 * sentence is a claim you can check. It is one route, not a list: the list is
 * the table's job, and a list here would be the same rows twice.
 *
 * The bridge table inside the route is a link into the database that owns it,
 * which is the "a steward can reach the bridge table in one click" of the
 * brief.
 */
function RoutePanel({
  links,
  picked,
  bridgeTables,
  collapsed,
  onOpenBridge,
}: {
  links: DbLink[];
  picked: DbLink | null;
  bridgeTables: number;
  collapsed: boolean;
  onOpenBridge: (silo: string, asset: string) => void;
}) {
  const direct = links.filter((l) => l.edgeClass === "direct").length;
  const via = links.length - direct;
  const { t } = useI18n();

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle>{t("app.route.title")}</CardTitle>
        <p className="t-meta mt-0.5 text-muted-foreground">
          {t("app.route.counts", { direct, via })}
        </p>
      </CardHeader>
      <CardContent className="space-y-2">
        {collapsed && (
          <p className="t-meta text-attention-ink">
            {t("app.route.collapsed", { count: bridgeTables })}
          </p>
        )}
        {!picked ? (
          <p className="t-meta text-muted-foreground">
            {links.length === 0 ? t("app.route.none") : t("app.route.pick")}
          </p>
        ) : picked.edgeClass === "direct" ? (
          <p className="text-xs">
            {t("app.route.direct", {
              a: picked.a,
              b: picked.b,
              key: picked.concepts.join(", "),
            })}
          </p>
        ) : (
          <ul className="space-y-1.5">
            {picked.paths.map((path) => (
              <li key={`${path.tableId}:${path.conceptIn}`} className="text-xs">
                {t("app.route.via", {
                  from: path.from,
                  conceptOut: path.conceptOut,
                  table: path.table,
                  conceptIn: path.conceptIn,
                  into: path.into,
                })}
                <span className="mt-0.5 block text-muted-foreground">
                  {t("app.route.livesIn", { table: path.table, silo: path.tableSilo })}{" "}
                  <Button
                    variant="link"
                    size="sm"
                    className="h-auto p-0 align-baseline"
                    onClick={() => onOpenBridge(path.tableSilo, path.table)}
                  >
                    {path.tableSilo}
                  </Button>
                </span>
              </li>
            ))}
          </ul>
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
  const { t } = useI18n();
  const where =
    level === "db"
      ? t("app.level.databases")
      : level === "table"
        ? t("app.level.tables", { silo: silo ?? "" })
        : t("app.level.columns", {
            table: tableName ?? "",
            silo: silo ?? "",
          });

  return (
    <nav
      aria-label={t("app.map.level.label")}
      className="flex flex-wrap items-center gap-x-2 gap-y-2 rounded-lg border border-hairline bg-surface-1 px-3 py-2"
    >
      <span className="t-label shrink-0 text-muted-foreground">{t("app.level.label")}</span>
      <span className="text-sm font-semibold">{where}</span>

      {level !== "db" && (
        <>
          <span aria-hidden className="hidden text-muted-foreground sm:inline">
            ·
          </span>
          <div className="flex flex-wrap items-center gap-1 text-sm">
            <LevelChip
              label={t("app.map.silosLabel")}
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
          {t("app.map.allSilos")}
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
  const { t } = useI18n();
  const text =
    level === "db"
      ? t("app.level.databases")
      : level === "table"
        ? t("app.level.tables", { silo: silo ?? "" })
        : t("app.level.columns", {
            table: tableName ?? "",
            silo: silo ?? "",
          });
  return (
    <p aria-live="polite" className="sr-only">
      {text}
    </p>
  );
}
