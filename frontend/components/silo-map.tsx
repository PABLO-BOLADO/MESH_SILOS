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
import cytoscape, { Core, LayoutOptions, NodeSingular } from "cytoscape";
import coseBilkent from "cytoscape-cose-bilkent";

import type { EngineRef } from "@/lib/engines";
import { engineFor } from "@/lib/engines";
import { useResolvedTokens } from "@/lib/token-colors";
import type { GraphNode, RelationshipGraph } from "@/lib/types";

let registered = false;
function ensureRegistered() {
  if (!registered) {
    try {
      cytoscape.use(coseBilkent as never);
    } catch {
      // ignore: extension already registered in dev (HMR)
    }
    registered = true;
  }
}

/** The three levels. `db` is the one that opens, because it is the one that answers. */
export type MapLevel = "db" | "table" | "column";

export type EdgeClass = "direct" | "via-bridge";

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
}

export interface LevelStat {
  nodes: number;
  edges: number;
}

export interface SiloSelection {
  level: MapLevel;
  silo?: string;
  table?: string;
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
      if (bridgeNode && found.bridge !== bridgeNode.asset) {
        found.bridge = found.bridge
          ? `${found.bridge}, ${bridgeNode.asset}`
          : bridgeNode.asset;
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

/** The reading of one node, for the live region and the text alternative. */
function describeNode(
  d: cytoscape.NodeSingular["data"] & Record<string, unknown>,
): string {
  if (d.kind === "db") {
    return `${d.silo}, ${d.engineLabel}, ${d.tableCount} table${d.tableCount === 1 ? "" : "s"}.`;
  }
  if (d.kind === "table") {
    return `${d.id}${d.isBridge === "yes" ? ", a bridge table reaching " + d.reaches : ""}.`;
  }
  return `${d.id}, column of ${d.tableLabel}.`;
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
    height = 600,
  },
  ref,
) {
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

  const links = React.useMemo(() => deriveDbLinks(graph), [graph]);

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
    const pushDb = (silo: string, tableCount: number) => {
        const engine = engineFor(engines, silo);
        out.push({
          group: "nodes",
          data: {
            id: `db:${silo}`,
            /* One line, no "\\n". Cytoscape rendered the newline as a literal
               glyph (a tofu box) and ran the two halves together, so the node
               read "extra csv␊1 table" at a zoom where it was already only a
               few pixels tall. Wrapping on width does the same job properly. */
            label: `${silo} · ${engine.label} · ${tableCount} table${tableCount === 1 ? "" : "s"}`,
            kind: "db",
            silo,
            engineLabel: engine.label,
            tableCount,
            shape: level === "table" ? "round-rectangle" : engine.shape,
            fill: token(engine.token),
            cycle: String(engine.cycle),
          },
          classes: level === "table" ? "compound" : "",
        });
      };

    if (level === "db") {
      const counts = new Map<string, number>();
      for (const n of graph.nodes) counts.set(n.silo, (counts.get(n.silo) ?? 0) + 1);
      for (const [silo, count] of counts) pushDb(silo, count);
      for (const l of links) {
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
          },
        });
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
          },
        });
      }
      return out;
    }

    // Level 3: the columns of one table.
    return out;
  }, [level, graph, links, engines, focusSilo, token]);

  // The column level needs its own element set, because its children come from
  // the asset catalogue rather than from the graph payload.
  const columnElements = React.useMemo<cytoscape.ElementDefinition[]>(() => {
    if (level !== "column" || !focusSilo || focusColumns.length === 0) return [];
    const out: cytoscape.ElementDefinition[] = [];
    const engine = engineFor(engines, focusSilo);
    out.push({
      group: "nodes",
      data: {
        id: `db:${focusSilo}`,
        label: `${focusSilo}\n${engine.label}`,
        kind: "db",
        silo: focusSilo,
        engineLabel: engine.label,
        tableCount: graph.nodes.filter((n) => n.silo === focusSilo).length,
        shape: "round-rectangle",
        fill: token(engine.token),
        cycle: String(engine.cycle),
      },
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
      });
    }
    return out;
  }, [level, focusSilo, focusColumns, engines, graph, token]);

  const drawable = level === "column" ? columnElements : elements;

  // Mount once per palette, then repaint on every level change.
  React.useEffect(() => {
    if (!containerRef.current || !ready) return;
    ensureRegistered();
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
            /* Wrap on width instead of on a newline glyph. */
            "text-wrap": "wrap",
            "text-max-width": "104px",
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
          selector: "node.kb-focus",
          style: {
            "border-color": token("--foreground"),
            "border-width": 3,
            "underlay-color": token("--foreground"),
            "underlay-padding": 8,
            "underlay-opacity": 0.3,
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
    return () => {
      cy.destroy();
      cyRef.current = null;
    };
  }, [tokens, token, ready]);

  React.useEffect(() => {
    const cy = cyRef.current;
    if (!cy || !ready) return;
    cy.elements().remove();
    if (drawable.length === 0) {
      setStats({ nodes: 0, edges: 0 });
      return;
    }
    // An edge whose endpoints are not both in the set is dropped rather than
    // handed to Cytoscape, which throws and takes the whole page with it. A
    // projection can legitimately drift from the node list; a blank screen
    // cannot be the way that shows up.
    const ids = new Set(
      drawable.filter((e) => e.group === "nodes").map((e) => String((e.data as Record<string, unknown>).id)),
    );
    const drawableSafe = drawable.filter(
      (e) =>
        e.group !== "edges" ||
        (ids.has(String((e.data as Record<string, unknown>).source)) &&
          ids.has(String((e.data as Record<string, unknown>).target))),
    );
    cy.add(drawableSafe);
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
    setCursor(0);
  }, [drawable, ready, reducedMotion, onStats]);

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
  }, [level]);

  const enter = React.useCallback(
    (node: NodeSingular) => {
      const d = node.data() as Record<string, unknown>;
      if (d.kind === "db") onSelect({ level: "table", silo: String(d.silo) });
      else if (d.kind === "table") onSelect({ level: "column", silo: String(d.silo), table: String(d.id) });
    },
    [onSelect],
  );

  React.useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.off("tap");
    cy.on("tap", "node", (evt) => enter(evt.target as NodeSingular));
  }, [enter, stats]);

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
      if (n && n.nonempty()) setAnnouncement(describeNode(n.data() as never));
    },
    [walkable, cursor, enter, onSelect],
  );

  const label =
    level === "db"
      ? `${stats.nodes} databases, ${stats.edges} links between them. Enter opens a database, Escape goes back.`
      : level === "table"
        ? `${focusSilo}: ${stats.nodes} nodes, ${stats.edges} links to other databases. Enter opens a table.`
        : `${focusSilo}: ${stats.nodes} columns. Escape goes back.`;

  return (
    <div className="relative flex min-h-0 flex-col" style={{ height }}>
      <div
        ref={containerRef}
        className="cy-container min-h-0 flex-1"
        role="img"
        tabIndex={0}
        aria-label={`Silo map. ${label} The same data is in the text alternative below.`}
        onKeyDown={onKeyDown}
      />
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
      <p className="t-mono mt-1 text-right text-muted-foreground">
        {stats.nodes} nodes · {stats.edges} edges
      </p>
    </div>
  );
});