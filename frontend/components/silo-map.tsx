"use client";

/**
 * The silo map: **one cluster per database, three levels deep**.
 *
 * WHAT CHANGED, AND WHY
 * ---------------------
 * The previous drawing had a silo as a node joined to its own tables by
 * `CONTAINMENT` edges. That is a lie about the data model: a silo does not
 * connect to its tables, it *contains* them, and paying for that with ten
 * invented edges cost a layout that had to invent an empty hub node to hang
 * them on. Containment is a Cytoscape **compound parent**, which draws the
 * boundary and needs no edge at all. So the `silo:` nodes and the
 * `CONTAINMENT` edges are gone, and the count of containment edges is zero.
 *
 * THE TWO CLASSES OF EDGE, which is the question the screen exists to answer:
 *
 *   DIRECT       Two databases share an identifier and no table stands in the
 *                middle. They understand each other as they are.
 *   VIA A BRIDGE They share nothing directly. They connect because some table
 *                reaches into both. That table *is* the translation, and it is
 *                named on the edge.
 *
 * Both are derived from the payload, not invented: an edge crossing two silos
 * is DIRECT when neither endpoint table is `is_bridge`, and VIA A BRIDGE when
 * one is. `silos_reached` is what makes the bridge claim checkable.
 *
 * COLOUR AND SHAPE are the engine, resolved from tokens through the canvas
 * probe in `lib/token-colors.ts` (Cytoscape cannot read `oklch()` itself). The
 * shape is the redundant channel: it survives colour-blindness, greyscale and
 * fit-to-view zoom, where a four-pixel node has no colour left to read.
 */

import * as React from "react";
/**
 * The graph engine is loaded **on demand**.
 *
 * The types are imported as types only, so they cost nothing at runtime: the
 * engine and its layout extension are pulled with `import()` when the canvas
 * is about to be drawn.
 *
 * Why: measured, the engine is **163.7 KB gzipped** — 35 % of the heaviest
 * route in the product — and it is a *renderer*. The route's data, its
 * filters, its table and its export are all live before the engine arrives,
 * and the chunk is served from the same origin, so nothing goes over a
 * network. On an appliance that serves a directory off local disk, the cost of
 * the deferral is one local read; the cost of not deferring is 163.7 KB on
 * every visit to the map.
 */
import type cytoscape from "cytoscape";
import type { Core, EdgeSingular, LayoutOptions, NodeSingular } from "cytoscape";

import type { EngineRef } from "@/lib/engines";
import { engineFor } from "@/lib/engines";
import { clusterName } from "@/lib/naming";
import { useI18n } from "@/lib/i18n";
import type { Translate } from "@/lib/i18n";
import { useResolvedTokens } from "@/lib/token-colors";
import type { GraphNode, RelationshipGraph } from "@/lib/types";

/** The engine and its layout, loaded once and kept. */
type CytoscapeModule = typeof import("cytoscape");
let enginePromise: Promise<CytoscapeModule> | null = null;

function loadEngine(): Promise<CytoscapeModule> {
  if (!enginePromise) {
    enginePromise = (async () => {
      const [core, layout] = await Promise.all([
        import("cytoscape"),
        import("cytoscape-cose-bilkent"),
      ]);
      // `cytoscape` is published as CommonJS, so the namespace arrives with the
      // callable under `default`; the extension is the module itself.
      const cytoscape =
        (core as unknown as { default?: CytoscapeModule }).default ??
        (core as unknown as CytoscapeModule);
      try {
        cytoscape.use((layout as unknown as { default: never }).default);
      } catch {
        // ignore: extension already registered in dev (HMR)
      }
      return cytoscape;
    })();
  }
  return enginePromise;
}

/** The three levels. `db` is the one that opens, because it is the one that answers. */
export type MapLevel = "db" | "table" | "column";

export type EdgeClass = "direct" | "via-bridge";

/**
 * How many distinct bridge tables the canvas will draw as nodes at the database
 * level before it falls back to naming them on the line.
 *
 * Drawn, the map says `A —dni→ ◆clientes.csv —dni→ B`, which is the sentence a
 * steward needs. Past a couple of dozen the force layout stops separating the
 * diamonds from the clusters and the sentence is unreadable, so above this the
 * map draws the pair edge labelled with the bridge names **and says on screen
 * that it did** — a collapsed path that admits it is collapsed, never one that
 * pretends the pair connects directly.
 */
export const BRIDGE_NODE_CAP = 12;

/**
 * The smallest canvas the map will be laid out in.
 *
 * Below this the drawing is not a map: a node is 82 pixels wide with its
 * label under it, so a canvas shorter than this stacks the nodes on top of
 * each other whatever the layout does. The map waits for a canvas this size
 * rather than drawing something it cannot show.
 */
const MIN_CANVAS_W = 220;
const MIN_CANVAS_H = 160;

/**
 * One table's route from one database into another.
 *
 * `from` is the database the table reaches *out of*, `into` the one it reaches.
 * `tableSilo` is the database the table physically lives in, which is what makes
 * the claim checkable: a bridge that reached two others and lived in a third
 * would draw a line to a table that is not on screen.
 */
export interface BridgePath {
  /** Graph node id of the bridge table, e.g. `src_csv.clientes.csv`. */
  tableId: string;
  /** Display name of the bridge table, e.g. `clientes.csv`. */
  table: string;
  /** The silo that owns the table. */
  tableSilo: string;
  /** The database the table reaches out of. */
  from: string;
  /** The database the table reaches into. */
  into: string;
  /** The identifier concept that joins the table to `from`. */
  conceptOut: string;
  /** The identifier concept that joins `into` to the table. */
  conceptIn: string;
}

/** One line between two databases. */
export interface DbLink {
  key: string;
  a: string;
  b: string;
  edgeClass: EdgeClass;
  /** The translation table, when `edgeClass` is `via-bridge`. */
  bridge: string | null;
  /** Identifier concepts that produced the link. */
  concepts: string[];
  /** Table-level links folded into this line. */
  links: number;
  /**
   * Every route through a bridge table that folded into this line.
   *
   * Empty for `direct`. Before this existed the bridge existed only as a comma
   * in `bridge`, which is a list, not a route: it cannot say which concept
   * takes a table into one database and which one takes it out into the other,
   * and it cannot be clicked. This is what the canvas draws and what the panel
   * reads.
   */
  paths: BridgePath[];
}

export interface LevelStat {
  nodes: number;
  edges: number;
}

export interface SiloSelection {
  level: MapLevel;
  silo?: string;
  table?: string;
  /**
   * The `DbLink` the reader picked, or `null` to clear the pick. Present only at
   * the database level, where a link is a claim about two databases; at the
   * table and column levels the tap opens a table instead.
   */
  edgeKey?: string | null;
}

const TOKENS = [
  "--match",
  "--candidate",
  "--reduced",
  "--excluded",
  "--neutral",
  "--border",
  "--attention",
  "--foreground",
  "--muted-foreground",
  "--surface-1",
  "--primary",
  "--primary-foreground",
  ...Array.from({ length: 6 }, (_, i) => `--engine-${i + 1}`),
] as const;

/**
 * Fold the table graph into links between databases.
 *
 * Exported because the acceptance numbers and the on-screen legend have to be
 * computed from the same function, or the count on screen can disagree with the
 * count in the report.
 */
export function deriveDbLinks(graph: RelationshipGraph): DbLink[] {
  const byId = new Map<string, GraphNode>();
  for (const n of graph.nodes) byId.set(n.id, n);

  const acc = new Map<string, DbLink>();
  for (const e of graph.edges) {
    const l = byId.get(e.left);
    const r = byId.get(e.right);
    if (!l || !r || l.silo === r.silo) continue;

    // A bridge endpoint is what makes this a translation rather than a
    // direct understanding. Named, because "through something" is not an
    // answer a steward can act on.
    const bridgeNode = l.is_bridge ? l : r.is_bridge ? r : null;
    const edgeClass: EdgeClass = bridgeNode ? "via-bridge" : "direct";
    const pair = [l.silo, r.silo].sort();
    const key = `${pair[0]}::${pair[1]}::${edgeClass}`;

    const found = acc.get(key);
    if (found) {
      found.links += 1;
      if (!found.concepts.includes(e.concept)) found.concepts.push(e.concept);
      if (bridgeNode) {
        if (found.bridge && !found.bridge.split(", ").includes(bridgeNode.asset)) {
          found.bridge = `${found.bridge}, ${bridgeNode.asset}`;
        }
        // One route per (table, concept). Two edges carrying the same concept
        // through the same table are one route with a count on it, not two
        // routes, and drawing it twice would put two diamonds on the canvas for
        // one table.
        if (!found.paths.some((p) => p.tableId === bridgeNode.id && p.conceptIn === e.concept)) {
          found.paths.push(bridgePath(bridgeNode, bridgeNode === l ? r : l, e.concept));
        }
      }
      continue;
    }
    acc.set(key, {
      key,
      a: pair[0],
      b: pair[1],
      edgeClass,
      bridge: bridgeNode ? bridgeNode.asset : null,
      concepts: [e.concept],
      links: 1,
      paths: bridgeNode ? [bridgePath(bridgeNode, bridgeNode === l ? r : l, e.concept)] : [],
    });
  }
  return [...acc.values()].sort(
    (x, y) =>
      x.edgeClass.localeCompare(y.edgeClass) ||
      y.links - x.links ||
      x.a.localeCompare(y.a) ||
      x.b.localeCompare(y.b),
  );
}

/**
 * The route one table-level edge describes, read as a path between two
 * databases. One concept, because one edge is one concept; a route with two
 * different concepts on its two hops is assembled by the caller from the edges
 * that share the table.
 */
function bridgePath(table: GraphNode, other: GraphNode, concept: string): BridgePath {
  return {
    tableId: table.id,
    table: table.asset,
    tableSilo: table.silo,
    from: table.silo,
    into: other.silo,
    conceptOut: concept,
    conceptIn: concept,
  };
}

/**
 * The distinct bridge tables a set of links routes through, with the databases
 * each one leaves. One entry per table, never one per route: `clientes.csv`
 * reaching two databases is one table on the map, not two.
 */
export function deriveBridgeTables(
  links: DbLink[],
): Map<string, { id: string; asset: string; silo: string; reaches: string[] }> {
  const out = new Map<string, { id: string; asset: string; silo: string; reaches: string[] }>();
  for (const l of links) {
    for (const p of l.paths) {
      const found = out.get(p.tableId);
      if (!found) {
        out.set(p.tableId, { id: p.tableId, asset: p.table, silo: p.tableSilo, reaches: [p.into] });
      } else if (!found.reaches.includes(p.into)) {
        found.reaches.push(p.into);
      }
    }
  }
  for (const t of out.values()) t.reaches.sort();
  return out;
}

/**
 * The reading of one node, for the live region and the text alternative.
 *
 * The translator is a parameter: this sentence is what a screen reader says
 * out loud, so it is prose, and prose has to be in the reader's language.
 */
function describeNode(
  d: cytoscape.NodeSingular["data"] & Record<string, unknown>,
  t: Translate,
): string {
  if (d.kind === "db") {
    /* The whole name, engine and count, the way it is written in the panel.
       A truncated canvas label is never what a screen reader gets. */
    return String(d.fullName ?? `${d.silo}, ${d.engineLabel}, ${d.tableCount} table(s)`);
  }
  if (d.kind === "bridge") {
    return t("app.map.node.bridge", {
      asset: String(d.asset),
      silo: String(d.silo),
      reaches: String(d.reaches),
    });
  }
  if (d.kind === "table") {
    return d.isBridge === "yes"
      ? t("app.map.node.tableBridge", {
          id: String(d.id),
          reaches: String(d.reaches),
        })
      : t("app.map.node.table", { id: String(d.id) });
  }
  return t("app.map.node.column", {
    id: String(d.id),
    table: String(d.tableLabel),
  });
}

export interface SiloMapProps {
  graph: RelationshipGraph;
  engines: Map<string, EngineRef>;
  level: MapLevel;
  focusSilo: string | null;
  /** Column names of the focused table, for the column level. */
  focusColumns: string[];
  onSelect: (sel: SiloSelection) => void;
  /** Honours the OS setting; the page reads it and passes it down. */
  reducedMotion: boolean;
  onStats?: (s: LevelStat) => void;
  /**
   * The route the reader has picked, as the `DbLink` key. `null` clears it.
   *
   * Selection is lifted to the page because the panel that spells the route out
   * lives there: the canvas can mark a line, but only the page can say what the
   * line means in words and offer the click into the bridge table.
   */
  selectedLink?: string | null;
  /**
   * The class of route on screen. `all`, `direct` or `via-bridge`.
   *
   * The filter lives here because the canvas and the table are two
   * projections of one thing: if the table narrows to the direct routes and
   * the canvas still shows the bridges, the two disagree about what is on
   * screen, and the reader has no way to tell which one is lying.
   */
  classFilter?: "all" | "direct" | "via-bridge";
  height: number | string;
}

export interface SiloMapHandle {
  fit(): void;
}

export const SiloMap = React.forwardRef<SiloMapHandle, SiloMapProps>(function SiloMap(
  {
    graph,
    engines,
    level,
    focusSilo,
    focusColumns,
    onSelect,
    reducedMotion,
    onStats,
    selectedLink = null,
    classFilter = "all",
    height = 600,
  },
  ref,
) {
  const { t } = useI18n();
  const containerRef = React.useRef<HTMLDivElement>(null);
  const cyRef = React.useRef<Core | null>(null);
  const tokens = useResolvedTokens(TOKENS);
  const [stats, setStats] = React.useState<LevelStat>({ nodes: 0, edges: 0 });
  const [cursor, setCursor] = React.useState(0);
  const [announcement, setAnnouncement] = React.useState("");

  const token = React.useCallback(
    (name: string): string => tokens[name] ?? "#000000",
    [tokens],
  );
  const ready = Boolean(tokens["--match"]);

  const links = React.useMemo(() => {
    const all = deriveDbLinks(graph);
    if (classFilter === "all") return all;
    return all.filter((l) => l.edgeClass === classFilter);
  }, [graph, classFilter]);

  React.useImperativeHandle(ref, () => ({
    fit() {
      const cy = cyRef.current;
      if (!cy) return;
      const done = () => cy.fit(cy.elements(), 30);
      if (reducedMotion) done();
      else cy.animate({ fit: { eles: cy.elements(), padding: 30 } }, { duration: 420, easing: "ease-out" });
    },
  }), [reducedMotion]);

  /**
   * The elements for the level on screen.
   *
   * Containment is expressed with `parent`, never with an edge. That is the
   * whole reason the silo is a container here and a lie in the old drawing.
   */
  const elements = React.useMemo<cytoscape.ElementDefinition[]>(() => {
    const out: cytoscape.ElementDefinition[] = [];
    /**
     * Every node starts on a ring rather than on the origin.
     *
     * A node added to Cytoscape lands at (0, 0) unless it is given a position,
     * so an animated layout starts with the whole graph in one point and drags
     * it apart. That is not only ugly: the browser logs "the source node and
     * the target node overlap" while it happens, which is a warning about the
     * map that is not about the data. A ring is a starting position, not a
     * result — the layout still decides where everything ends up.
     */
    let placed = 0;
    const startOn = () => {
      const angle = (placed++ * 2 * Math.PI) / 7;
      return { x: Math.round(Math.cos(angle) * 90), y: Math.round(Math.sin(angle) * 90) };
    };
    const pushDb = (silo: string, tableCount: number) => {
        const engine = engineFor(engines, silo);
        const name = clusterName(silo, engine.label, tableCount, t);
        out.push({
          group: "nodes",
          data: {
            id: `db:${silo}`,
            /* The name the operator gave it, and the one fact the shape cannot
               carry. The engine is on this node already, as hue and as shape,
               so saying it here in words would be a third copy of a fact the
               legend already names. See `lib/naming.ts` for the rule. */
            label: name.label,
            kind: "db",
            silo,
            engineLabel: engine.label,
            tableCount,
            /* The whole name, for a hover and for a screen reader. A name cut
               to fit is still a name. */
            fullName: name.full,
            shape: level === "table" ? "round-rectangle" : engine.shape,
            fill: token(engine.token),
            cycle: String(engine.cycle),
          },
          position: startOn(),
          classes: level === "table" ? "compound" : "",
        });
      };

    if (level === "db") {
      const counts = new Map<string, number>();
      for (const n of graph.nodes) counts.set(n.silo, (counts.get(n.silo) ?? 0) + 1);
      for (const [silo, count] of counts) pushDb(silo, count);

      /**
       * THE TRANSITION, DRAWN.
       *
       * A via-bridge line used to be one arrow between two clusters, with the
       * table's name buried in the panel. That is the one claim on this screen
       * a steward cannot check by looking: "they do not talk to each other,
       * they are joined by this table". So the table is drawn where the claim
       * happens — between them — as a node of its own kind, and the single
       * line becomes two hops, each labelled with the concept that carries it.
       * What the reader gets is the sentence, in the drawing:
       *
       *     src_csv ─dni→ ◆ clientes.csv ─dni→ src_parquet
       *
       * The short line from the owning database to its own table is drawn
       * `owns`, solid and quiet, because that is what it is: the table starts
       * inside one database and leaves it. Leaving out ownership would leave a
       * diamond floating with nothing saying whose table it is.
       */
      const tables = deriveBridgeTables(links);
      const drawn = tables.size <= BRIDGE_NODE_CAP;
      for (const t of tables.values()) {
        if (!drawn) break;
        out.push({
          group: "nodes",
          data: {
            id: `bt:${t.id}`,
            label: t.asset,
            kind: "bridge",
            silo: t.silo,
            asset: t.asset,
            /* The graph's own id for this table, so opening the bridge lands
               on the same table a click on the table level would open. */
            tableId: t.id,
            reaches: t.reaches.join(", "),
            shape: "diamond",
            fill: token("--surface-1"),
            cycle: "0",
          },
          position: startOn(),
          classes: "bridge",
        });
      }

      // Half-edges are keyed by endpoint pair + concept so that one table
      // reaching two databases produces one ownership line and two reach lines,
      // never two diamonds or a doubled arrow.
      const seen = new Set<string>();
      for (const l of links) {
        if (l.edgeClass === "direct" || !drawn) {
          out.push({
            group: "edges",
            data: {
              id: l.key,
              source: `db:${l.a}`,
              target: `db:${l.b}`,
              cls: l.edgeClass,
              bridge: l.bridge ?? "",
              concepts: l.concepts.join(", "),
              links: l.links,
              label: l.bridge ?? "",
              link: l.key,
            },
          });
          continue;
        }
        for (const p of l.paths) {
          const mine = `bt:${p.tableId}`;
          const far = `db:${p.into}`;
          const owns = [`${mine}::${p.conceptOut}`, `db:${p.tableSilo}::${p.conceptOut}`];
          const reach = [`${mine}::${p.conceptIn}`, `${far}::${p.conceptIn}`];
          if (!seen.has(owns.join("|"))) {
            seen.add(owns.join("|"));
            out.push({
              group: "edges",
              data: {
                id: `owns:${mine}:${p.tableSilo}:${p.conceptOut}`,
                source: `db:${p.tableSilo}`,
                target: mine,
                cls: "owns",
                concept: p.conceptOut,
                label: p.conceptOut,
                links: 1,
                link: l.key,
              },
            });
          }
          if (!seen.has(reach.join("|"))) {
            seen.add(reach.join("|"));
            out.push({
              group: "edges",
              data: {
                id: `reach:${mine}:${p.into}:${p.conceptIn}`,
                source: mine,
                target: far,
                cls: "via-bridge",
                concept: p.conceptIn,
                label: p.conceptIn,
                links: 1,
                link: l.key,
              },
            });
          }
        }
      }
      return out;
    }

    // Level 2 and 3 both live inside one database, named by `focusSilo`.
    if (!focusSilo) return out;
    const tables = graph.nodes.filter((n) => n.silo === focusSilo);
    pushDb(focusSilo, tables.length);

    if (level === "table") {
      for (const t of tables) {
        out.push({
          group: "nodes",
          data: {
            id: t.id,
            label: t.is_bridge ? `◆ ${t.asset}` : t.asset,
            kind: "table",
            silo: t.silo,
            parent: `db:${focusSilo}`,
            isBridge: t.is_bridge ? "yes" : "no",
            reaches: t.silos_reached.filter((s) => s !== t.silo).join(", "),
            shape: "round-rectangle",
            fill: token("--surface-1"),
            cycle: "0",
          },
          position: startOn(),
          classes: t.is_bridge ? "bridge" : "",
        });
      }
      // The neighbouring databases are drawn too, collapsed to a single node
      // each. An arrow to a node that is not on screen is a lie about what the
      // map contains, and a reader cannot see what they connect to.
      const drawn = new Set<string>([focusSilo]);
      for (const l of links) {
        if (l.a !== focusSilo && l.b !== focusSilo) continue;
        const other = l.a === focusSilo ? l.b : l.a;
        if (!drawn.has(other)) {
          drawn.add(other);
          const count = graph.nodes.filter((n) => n.silo === other).length;
          pushDb(other, count);
        }
        out.push({
          group: "edges",
          data: {
            id: `${focusSilo}->${l.key}`,
            source: `db:${focusSilo}`,
            target: `db:${other}`,
            cls: l.edgeClass,
            bridge: l.bridge ?? "",
            concepts: l.concepts.join(", "),
            links: l.links,
            /* The concept travels on the line here too. The style maps
               `label` on every edge, and an edge without the field makes
               Cytoscape log a mapping warning that is about the drawing and
               not about the data. */
            label: l.concepts.join(", "),
            link: l.key,
          },
        });
      }
      return out;
    }

    // Level 3: the columns of one table.
    return out;
  }, [level, graph, links, engines, focusSilo, token, t]);

  // The column level needs its own element set, because its children come from
  // the asset catalogue rather than from the graph payload.
  const columnElements = React.useMemo<cytoscape.ElementDefinition[]>(() => {
    if (level !== "column" || !focusSilo || focusColumns.length === 0) return [];
    const out: cytoscape.ElementDefinition[] = [];
    const engine = engineFor(engines, focusSilo);
    const name = clusterName(
      focusSilo,
      engine.label,
      graph.nodes.filter((n) => n.silo === focusSilo).length,
      t,
    );
    out.push({
      group: "nodes",
      data: {
        id: `db:${focusSilo}`,
        /* One line, no newline glyph: Cytoscape drew "\\n" as a literal tofu
           box and ran the two halves together. The name rule keeps it to one
           line anyway. */
        label: name.label,
        kind: "db",
        silo: focusSilo,
        engineLabel: engine.label,
        fullName: name.full,
        tableCount: graph.nodes.filter((n) => n.silo === focusSilo).length,
        shape: "round-rectangle",
        fill: token(engine.token),
        cycle: String(engine.cycle),
      },
      position: { x: 0, y: 0 },
      classes: "compound",
    });
    for (const c of focusColumns) {
      out.push({
        group: "nodes",
        data: {
          id: `col:${c}`,
          label: c,
          kind: "column",
          silo: focusSilo,
          parent: `db:${focusSilo}`,
          tableLabel: focusSilo,
          shape: "round-rectangle",
          fill: token("--surface-1"),
          cycle: "0",
        },
        position: {
          x: Math.round(Math.cos((out.length * 2 * Math.PI) / 8) * 80),
          y: Math.round(Math.sin((out.length * 2 * Math.PI) / 8) * 80),
        },
      });
    }
    return out;
  }, [level, focusSilo, focusColumns, engines, graph, token, t]);

  const drawable = level === "column" ? columnElements : elements;

  /** The elements waiting for a canvas with a size. */
  const drawableRef = React.useRef<cytoscape.ElementDefinition[]>([]);
  React.useEffect(() => {
    drawableRef.current = drawable;
  }, [drawable]);

  /**
   * Whether the reader has taken the viewport into their own hands. Once they
   * have panned or zoomed, a resize is not a reason to fit the graph for them.
   */
  const movedRef = React.useRef(false);

  /**
   * The canvas the current drawing was made for, as `width x height`. A
   * drawing belongs to the box it was computed in: when the canvas is no
   * longer that box, the graph is laid out again for the one it is in.
   */
  const laidOutFor = React.useRef("");

  /**
   * The latest layout function.
   *
   * The engine arrives **after** this component has mounted, so the moment
   * it lands there is nobody left to draw the graph: the layout effect ran
   * while there was still no engine to lay it out with. A ref is how the two
   * meet — the engine callback asks for the current drawing, and the drawing
   * is made with the function as it is now, not as it was when the effect was
   * declared.
   */
  const renderGraphRef = React.useRef<
    (elements: cytoscape.ElementDefinition[]) => boolean
  >(() => false);

  // Mount once per palette, then repaint on every level change.
  React.useEffect(() => {
    const container = containerRef.current;
    if (!container || !ready) return;
    let disposed = false;
    void loadEngine().then((cytoscape) => {
      if (disposed) return;
      const cy = cytoscape({
        container: containerRef.current,
        wheelSensitivity: 0.2,
        layout: { name: "preset" },
        style: [
          {
            selector: "node",
            style: {
              "background-color": "data(fill)",
              shape: "data(shape)" as never,
              label: "data(label)",
              color: token("--foreground"),
              "font-size": 10,
              "text-valign": "bottom",
              "text-halign": "center",
              "text-margin-y": 6,
              "text-background-color": token("--surface-1"),
              "text-background-opacity": 1,
            },
          },
          {
            /* The label is the only thing that tells a reader this node is a
               database and what is inside it, so it has to be readable.
               Measured in the browser at the fit-to-view zoom this layout uses:
               --foreground directly on the engine fill gives 3.23:1 (engine-1)
               through 4.19:1 (engine-3) — all six engine tokens FAIL WCAG AA
               4.5:1 for normal text. Drawing the label inside the node was
               therefore illegible and non-compliant at the same time.
               Fix: let the base `node` style draw the label under the node on a
               --surface-1 chip, which measures 15.73:1. The node keeps its full
               colour, and the fill-versus-surface requirement (>= 3:1, measured
               3.75:1 to 4.87:1) is untouched. */
            selector: "node[kind = 'db']",
            style: {
              "font-size": 13,
              "font-weight": 700,
              /* Wrap on width instead of on a newline glyph. Wide enough for
                 "src_sqlite · 2 tables" on one line: a label that breaks after
                 the count reads as two facts, and this is one. */
              "text-wrap": "wrap",
              "text-max-width": "150px",
              width: "82px",
              height: "82px",
            },
          },
          // The compound boundary. Drawn as a background pad rather than a border
          // so it survives a zoom level where a 1px line would not.
          {
            selector: "node.compound",
            style: {
              "background-opacity": 0.12,
              "background-blacken": 0,
              "border-color": token("--primary"),
              "border-width": 2,
              "border-style": "double",
              padding: "18px",
            },
          },
          {
            selector: "node.bridge",
            style: {
              "border-color": token("--attention"),
              "border-width": 4,
              "font-weight": 700,
            },
          },
          {
            /* The bridge table on the database level: a diamond, not an engine
               shape, so it can never be mistaken for a database. The amber ring
               is the one the table level already uses for a bridge, which is what
               makes the two levels say the same word with the same mark. */
            selector: "node[kind = 'bridge']",
            style: {
              "font-size": 10,
              "font-weight": 600,
              "text-wrap": "wrap",
              "text-max-width": "76px",
              width: "40px",
              height: "40px",
            },
          },
          {
            /* Selected: a route the reader picked, thick and amber, with the
               rest of the canvas dimmed rather than restyled. */
            selector: "edge.sel",
            style: {
              width: 4,
              "line-color": token("--attention"),
              "target-arrow-color": token("--attention"),
              opacity: 1,
              "z-index": 30,
            },
          },
          {
            selector: "node.sel",
            style: {
              "border-color": token("--attention"),
              "border-width": 4,
            },
          },
          {
            /**
             * The keyboard cursor, and the selected node, on **different
             * channels**.
             *
             * They used to share the border: the cursor painted a 3 px ring in
             * the foreground colour and the selection painted a 4 px ring in
             * amber, so a node that was both selected *and* under the cursor
             * showed whichever rule came last, and the reader could not tell
             * "the keyboard is here" from "this is what I picked". A ring means
             * "selected"; a halo means "the keyboard is here". One channel, one
             * meaning, and both are visible at once.
             */
            selector: "node.kb-focus",
            style: {
              "underlay-color": token("--foreground"),
              "underlay-padding": 8,
              "underlay-opacity": 0.35,
              "underlay-shape": "round-rectangle",
            },
          },
          {
            selector: "edge",
            style: {
              width: "data(links)",
              "line-color": token("--primary"),
              "curve-style": "bezier",
              "target-arrow-shape": "triangle",
              "target-arrow-color": token("--primary"),
              opacity: 0.85,
              /* The concept travels with the line. On a half-edge this is the
                 whole claim — which key takes the table out of one database and
                 into the other — so it is drawn, on a surface chip, because a
                 line with no name on it is the claim without its evidence. */
              label: "data(label)",
              "font-size": 10,
              color: token("--foreground"),
              "text-background-color": token("--surface-1"),
              "text-background-opacity": 1,
              "text-background-padding": "2px",
            },
          },
          {
            /* Ownership: the table is in this database. Solid, quiet, and
               arrowless — an arrow here would claim the table *goes* to the
               database it already belongs to. */
            selector: "edge[cls = 'owns']",
            style: {
              width: 1.5,
              "line-color": token("--muted-foreground"),
              "target-arrow-shape": "none",
              "line-style": "solid",
              opacity: 0.65,
            },
          },
          {
            selector: "edge[cls = 'direct']",
            style: {
              "line-color": token("--match"),
              "target-arrow-color": token("--match"),
              "line-style": "solid",
            },
          },
          {
            // The translation case is dashed, so the two classes are separable at
            // a glance and in greyscale.
            selector: "edge[cls = 'via-bridge']",
            style: {
              "line-color": token("--candidate"),
              "target-arrow-color": token("--candidate"),
              "line-style": "dashed",
            },
          },
        ],
      });
      cyRef.current = cy;
      /**
       * Whether the **reader** has taken the viewport into their own hands.
       *
       * `originalEvent` is the discriminator: Cytoscape fires `pan` and `zoom`
       * for the layout's own `fit` as well, so without it the very first
       * fitting would mark the viewport as the reader's and every later resize
       * would be refused — which is how a map ends up drawn at the size of a
       * stamp in the middle of a canvas that could show the whole mesh.
       */
      cy.on("pan", (evt) => {
        if (evt.originalEvent) movedRef.current = true;
      });
      cy.on("zoom", (evt) => {
        if (evt.originalEvent) movedRef.current = true;
      });
      /**
       * The engine has arrived and nobody has drawn anything yet: the layout
       * effect ran while there was still no engine to lay the graph out with.
       */
      renderGraphRef.current(drawableRef.current);
    });
    return () => {
      disposed = true;
      cyRef.current?.destroy();
      cyRef.current = null;
    };
  }, [tokens, token, ready]);

  /**
   * Lay the graph out, **once the canvas has a size to lay it out in**.
   *
   * Cytoscape does not know how big its container is until the browser has
   * laid the page out, and on this page that happens after the data arrives:
   * the map sits in a flex column whose height comes from the viewport, and
   * the first paint of the canvas can be a few pixels tall. A force layout
   * that runs into a 780x20 canvas lays every node out in a band twenty
   * pixels high — the console says so out loud, "the source node and the
   * target node overlap" — and the result is a drawing the size of a stamp in
   * the corner of a canvas that could have shown the whole mesh.
   *
   * So the drawing waits for a canvas with a usable size, and it is redrawn
   * whenever the box it was laid out for is not the box it is in. A force
   * layout is a function of the canvas, not of the graph alone: the same
   * graph laid out for a short box is a different drawing.
   */
  const renderGraph = React.useCallback(
    (elements: cytoscape.ElementDefinition[]) => {
      const cy = cyRef.current;
      const el = containerRef.current;
      if (!cy || !el || elements.length === 0) return false;
      if (el.clientWidth < MIN_CANVAS_W || el.clientHeight < MIN_CANVAS_H) return false;

      cy.resize();
      cy.elements().remove();

      // An edge whose endpoints are not both in the set is dropped rather than
      // handed to Cytoscape, which throws and takes the whole page with it. A
      // projection can legitimately drift from the node list; a blank screen
      // cannot be the way that shows up.
      const ids = new Set(
        elements
          .filter((e) => e.group === "nodes")
          .map((e) => String((e.data as Record<string, unknown>).id)),
      );
      const safe = elements.filter(
        (e) =>
          e.group !== "edges" ||
          (ids.has(String((e.data as Record<string, unknown>).source)) &&
            ids.has(String((e.data as Record<string, unknown>).target))),
      );
      cy.add(safe);
      cy.layout({
        name: "cose-bilkent",
        animate: !reducedMotion,
        animationDuration: 600,
        nodeRepulsion: 9000,
        idealEdgeLength: 140,
        edgeElasticity: 0.45,
        gravity: 0.2,
        numIter: 1500,
        fit: true,
        padding: 40,
      } as LayoutOptions).run();
      setStats({ nodes: cy.nodes().length, edges: cy.edges().length });
      onStats?.({ nodes: cy.nodes().length, edges: cy.edges().length });
      laidOutFor.current = `${el.clientWidth}x${el.clientHeight}`;
      return true;
    },
    [reducedMotion, onStats],
  );

  React.useEffect(() => {
    renderGraphRef.current = renderGraph;
  }, [renderGraph]);

  React.useEffect(() => {
    const cy = cyRef.current;
    if (!cy || !ready) return;
    if (drawable.length === 0) {
      cy.elements().remove();
      setStats({ nodes: 0, edges: 0 });
      return;
    }
    const drawn = renderGraph(drawable);
    if (drawn) setCursor(0);
  }, [drawable, ready, renderGraph]);

  /**
   * The canvas that was too small when the data arrived gets drawn as soon as
   * it has a size. This is the difference between a map and a stamp.
   *
   * The rule is one sentence: **the drawing belongs to the box it was made
   * for.** `laidOutFor` records that box, and whenever the canvas is not in
   * it any more the graph is laid out again for the box it is in now.
   *
   * Three situations reach that rule, and each one has bitten before:
   *
   *   - the graph is **not drawn at all** and the canvas now has a size: a
   *     resize handler that only compares against the size it remembers sees
   *     "no change" and does nothing, and the graph stays undrawn for ever.
   *   - the canvas was **too small** to lay out in: a force layout in a
   *     780x20 box lays every node out in a band twenty pixels high, and a
   *     re-fit only magnifies that band.
   *   - the canvas was **resized**: the positions were computed for the old
   *     box, so they are computed again for the new one. A node that fell
   *     outside the canvas is a drawing that lies about what it contains.
   *
   * None of it happens once the reader has panned or zoomed: after that, the
   * viewport is theirs and a resize is not a reason to take it back.
   */
  React.useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const observer = new ResizeObserver(() => {
      const cy = cyRef.current;
      if (!cy) return;
      cy.resize();
      if (movedRef.current) return;
      const box = `${el.clientWidth}x${el.clientHeight}`;
      if (box === laidOutFor.current) return;
      if (drawableRef.current.length === 0) return;
      renderGraph(drawableRef.current);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [renderGraph, ready]);

  /**
   * The belt to the braces: if the canvas is still unmeasured when the data
   * arrives, the drawing waits for the next frame instead of giving up. A
   * browser that never resizes the element would leave the map blank, so the
   * wait is bounded.
   */
  React.useEffect(() => {
    let frames = 0;
    let handle = 0;
    const tick = () => {
      const el = containerRef.current;
      const cy = cyRef.current;
      if (!el || !cy) return;
      if (el.clientWidth >= MIN_CANVAS_W && el.clientHeight >= MIN_CANVAS_H) {
        if (cy.nodes().length === 0 && drawableRef.current.length > 0) {
          renderGraph(drawableRef.current);
        }
        return;
      }
      if (frames++ > 180) return;
      handle = requestAnimationFrame(tick);
    };
    handle = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(handle);
  }, [renderGraph, drawable, ready]);

  /** Only real nodes are walkable; a compound parent is drilled into, not read. */
  const walkable = React.useMemo(
    () =>
      drawable
        .filter((e) => e.group === "nodes")
        .map((e) => String((e.data as Record<string, unknown>).id)),
    [drawable],
  );

  const paintCursor = React.useCallback(
    (index: number) => {
      const cy = cyRef.current;
      if (!cy) return;
      cy.nodes().removeClass("kb-focus");
      const id = walkable[index];
      if (!id) return;
      const n = cy.getElementById(id);
      if (n.nonempty()) n.addClass("kb-focus");
    },
    [walkable],
  );

  React.useEffect(() => {
    paintCursor(cursor);
  }, [cursor, paintCursor, stats]);

  /**
   * Drilling in re-renders the canvas, and Cytoscape takes focus with it, which
   * strands a keyboard reader on `<body>`: they pressed Enter to open a
   * database and now Escape does nothing, because the key goes nowhere. The
   * level change was their own keystroke, so the focus belongs back here.
   */
  const wasLevel = React.useRef(level);
  React.useEffect(() => {
    if (wasLevel.current === level) return;
    wasLevel.current = level;
    containerRef.current?.focus();
    /**
     * The level changed, and the live region is the only thing that can say
     * so.
     *
     * The canvas's `aria-label` is the level's *state* ("4 silos, 7 links"),
     * and a state that changes silently is not an announcement: a screen
     * reader that is told nothing about the drill-down hears the same
     * sentence before and after, and cannot tell that the keys did anything.
     * So the change gets its own sentence, in the reader's language.
     */
    setAnnouncement(
      level === "db"
        ? t("app.map.announce.db")
        : level === "table"
          ? t("app.map.announce.table", { silo: focusSilo ?? "" })
          : t("app.map.announce.column", { silo: focusSilo ?? "" }),
    );
  }, [level, focusSilo, t]);

  const enter = React.useCallback(
    (node: NodeSingular) => {
      const d = node.data() as Record<string, unknown>;
      if (d.kind === "db") onSelect({ level: "table", silo: String(d.silo) });
      else if (d.kind === "bridge")
        onSelect({
          level: "table",
          silo: String(d.silo),
          table: String(d.tableId ?? d.asset),
        });
      else if (d.kind === "table") onSelect({ level: "column", silo: String(d.silo), table: String(d.id) });
    },
    [onSelect],
  );

  React.useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.off("tap");
    cy.on("tap", "node", (evt) => enter(evt.target as NodeSingular));
    /**
     * A line is a claim, so it is selectable. Tapping the canvas background
     * clears the pick: a reader who taps away from the line has said they are
     * no longer interested in it, and leaving it highlighted would claim they
     * are.
     */
    cy.on("tap", (evt) => {
      if (evt.target === cy) onSelect({ level, edgeKey: null });
    });
    cy.on("tap", "edge", (evt) => {
      const link = String((evt.target as EdgeSingular).data("link") ?? "");
      if (link) onSelect({ level, edgeKey: link });
    });
  }, [enter, stats, level, onSelect]);

  /**
   * The picked route, marked on the canvas.
   *
   * Every half-edge of the route is marked, not just one: the route is two
   * lines and a table, and lighting one of them would make the map disagree
   * with the panel, which spells out the whole path.
   */
  React.useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.elements().removeClass("sel");
    if (!selectedLink) return;
    cy.edges(`[link = '${CSS.escape(selectedLink)}']`).addClass("sel");
    cy.nodes().forEach((n) => {
      const linked = n
        .connectedEdges(`[link = '${CSS.escape(selectedLink)}']`)
        .length;
      if (linked > 0) n.addClass("sel");
    });
  }, [selectedLink, stats]);

  const onKeyDown = React.useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (walkable.length === 0) return;
      const cy = cyRef.current;
      if (e.key === "Escape") {
        e.preventDefault();
        onSelect({ level: "db" });
        return;
      }
      if (e.key === "Enter" || e.key === " ") {
        const id = walkable[cursor];
        const n = id ? cy?.getElementById(id) : null;
        if (n && n.nonempty()) {
          e.preventDefault();
          enter(n as NodeSingular);
          return;
        }
      }
      let next = cursor;
      if (e.key === "ArrowRight" || e.key === "ArrowDown") next = (cursor + 1) % walkable.length;
      else if (e.key === "ArrowLeft" || e.key === "ArrowUp") next = (cursor - 1 + walkable.length) % walkable.length;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = walkable.length - 1;
      else return;
      e.preventDefault();
      setCursor(next);
      const id = walkable[next];
      const n = id ? cy?.getElementById(id) : null;
      if (n && n.nonempty()) setAnnouncement(describeNode(n.data() as never, t));
    },
    [walkable, cursor, enter, onSelect, t],
  );

  const label =
    level === "db"
      ? t("app.map.aria.db", { nodes: stats.nodes, edges: stats.edges })
      : level === "table"
        ? t("app.map.aria.table", {
            silo: focusSilo ?? "",
            nodes: stats.nodes,
            edges: stats.edges,
          })
        : t("app.map.aria.column", { silo: focusSilo ?? "", nodes: stats.nodes });

  return (
    <div className="relative flex min-h-0 flex-col" style={{ height }}>
      <div
        ref={containerRef}
        className="cy-container min-h-0 flex-1"
        role="img"
        tabIndex={0}
        aria-label={t("app.map.aria.label", { label })}
        onKeyDown={onKeyDown}
      />
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
      <p className="t-mono mt-1 text-right text-muted-foreground">
        {t("app.map.stats", { nodes: stats.nodes, edges: stats.edges })}
      </p>
    </div>
  );
});
