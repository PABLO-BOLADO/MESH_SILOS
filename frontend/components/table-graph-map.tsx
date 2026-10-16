"use client";

/**
 * The relationship graph as nodes: **tables**, not columns.
 *
 * `evidence-map.tsx` draws columns. That is the right view for "which column is
 * this?", and the wrong one for the question a steward actually asks of a
 * multi-source run: *"which table is standing between these silos?"* Over a
 * real warehouse the column view is thousands of nodes and the answer is
 * invisible in it.
 *
 * So this component draws the same promoted pairs collapsed to tables:
 *
 *   * a **node** is a table (``silo[.schema].asset``), filled and shaped by the
 *     **engine** of the silo it lives in;
 *   * an **edge** is an identifier concept shared between two tables;
 *   * a **silo hub** (the large ellipse) connects the tables that live in it, so
 *     a bridge reads as the table with lines leaving its own hub.
 *
 * THE BRIDGE IS A RING, NOT A FILL
 * --------------------------------
 * When colour meant "table", a bridge could take the whole fill and be
 * impossible to miss. Now colour means engine, so the bridge has to move. It is
 * a heavy `--attention` ring plus a marker in the label.
 *
 * The previous code objected that a stroke is unreadable at fit-to-view zoom,
 * which is true, and answered it by spending the fill. That trade bought
 * visibility and cost the channel. The ring keeps the channel and buys the
 * visibility back twice over: the label marker stays legible at any zoom because
 * it is text, and the text alternative lists bridges first. What is given up is
 * the fill-level pop of a single node at maximum zoom-out, which is exactly the
 * zoom level where the reader is reading the whole shape rather than one node.
 *
 * Palette note: as in `evidence-map.tsx`, there is no palette constant here.
 * Cytoscape cannot read `oklch()`, so the tokens are resolved through a canvas
 * probe at runtime (`lib/token-colors.ts`) and `globals.css` stays the only
 * place a colour is written down.
 */

import * as React from "react";
import cytoscape, { Core, LayoutOptions } from "cytoscape";
import coseBilkent from "cytoscape-cose-bilkent";
import { Network } from "lucide-react";

import type { GraphNode, RelationshipGraph } from "@/lib/types";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";

import { PROMOTION_DASH } from "@/components/graph-legend";
import type { EngineRef } from "@/lib/engines";
import { CYCLE_BORDER_STYLES, engineFor } from "@/lib/engines";
import { useResolvedTokens } from "@/lib/token-colors";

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

/** Every token this component needs, in one list so one lookup covers all. */
const TOKENS = [
    "--match",
    "--candidate",
    "--neutral",
    "--attention",
    "--foreground",
    "--surface-1",
    "--primary",
    "--primary-foreground",
    ...Array.from({ length: 6 }, (_, i) => `--engine-${i + 1}`),
] as const;

interface TableGraphMapProps {
    graph: RelationshipGraph;
    /** Silo name to engine. Absent means every node renders as unknown. */
    engines?: Map<string, EngineRef>;
    /** Dim everything outside this silo. */
    highlightSilo?: string;
    onSelect?: (tableId: string | null) => void;
    height?: number | string;
}

export interface TableGraphMapHandle {
    fit(): void;
}

export const TableGraphMap = React.forwardRef<TableGraphMapHandle, TableGraphMapProps>(
    function TableGraphMap({ graph, engines, highlightSilo, onSelect, height = 600 }, ref) {
        const containerRef = React.useRef<HTMLDivElement>(null);
        const cyRef = React.useRef<Core | null>(null);
        const tokens = useResolvedTokens(TOKENS);
        const [stats, setStats] = React.useState({ nodes: 0, edges: 0 });
        const [focusIndex, setFocusIndex] = React.useState(0);
        const [announcement, setAnnouncement] = React.useState("");

        const token = React.useCallback(
            (name: string): string => tokens[name] ?? "#000000",
            [tokens],
        );

        React.useImperativeHandle(ref, () => ({
            fit() {
                const cy = cyRef.current;
                if (!cy) return;
                cy.animate(
                    { fit: { eles: cy.elements(), padding: 30 } },
                    { duration: 320, easing: "ease-out" },
                );
            },
        }), []);

        React.useEffect(() => {
            if (!containerRef.current) return;
            if (!tokens["--match"]) return;
            ensureRegistered();

            const cy = cytoscape({
                container: containerRef.current,
                wheelSensitivity: 0.2,
                style: [
                    {
                        selector: "node",
                        style: {
                            "background-color": "data(fill)",
                            // `data(shape)` maps a node data field onto the shape.
                            // Cytoscape resolves it at runtime; the bundled typings
                            // only admit a bare shape name, so the cast is
                            // deliberate and verified against the live DOM in the
                            // measurement pass, not assumed.
                            shape: "data(shape)" as never,
                            "border-color": token("--surface-1"),
                            "border-width": 1.5,
                            label: "data(label)",
                            color: token("--foreground"),
                            "font-size": 10,
                            "text-valign": "bottom",
                            "text-halign": "center",
                            "text-margin-y": 5,
                            "text-background-color": token("--surface-1"),
                            "text-background-opacity": 1,
                            "text-background-padding": "2px",
                            "text-background-shape": "roundrectangle",
                            width: "data(size)",
                            height: "data(size)",
                        },
                    },
                    {
                        selector: "node[bridge = 'yes']",
                        style: {
                            // Ring, not fill: the fill now carries the engine.
                            "border-color": token("--attention"),
                            "border-width": 4,
                            "font-size": 11,
                            "font-weight": 700,
                        },
                    },
                    ...Array.from({ length: 3 }, (_, i) => i + 1).map((cycle) => ({
                        selector: `node[cycle = '${cycle}']`,
                        style: {
                            "border-color": token("--foreground"),
                            "border-style": CYCLE_BORDER_STYLES[cycle],
                            "border-width": 2,
                        },
                    })),
                    {
                        selector: "node[kind = 'silo']",
                        style: {
                            shape: "ellipse",
                            "background-color": token("--primary"),
                            "border-color": token("--surface-1"),
                            label: "data(label)",
                            color: token("--primary-foreground"),
                            "text-background-color": token("--primary"),
                            "text-background-opacity": 1,
                            "font-size": 13,
                            "font-weight": 700,
                            width: "58px",
                            height: "58px",
                        },
                    },
                    {
                        selector: "node.highlight",
                        style: {
                            "border-color": token("--match"),
                            "border-width": 4,
                        },
                    },
                    { selector: "node.dim", style: { opacity: 0.25 } },
                    {
                        selector: "node.kb-focus",
                        style: {
                            "border-color": token("--foreground"),
                            "border-width": 3,
                            "underlay-color": token("--foreground"),
                            "underlay-padding": 6,
                            "underlay-opacity": 0.35,
                            "underlay-shape": "ellipse",
                        },
                    },
                    {
                        selector: "edge",
                        style: {
                            width: 1.6,
                            "line-color": "data(color)",
                            "curve-style": "bezier",
                            opacity: 0.9,
                        },
                    },
                    {
                        selector: "edge[promotion = 'CANDIDATE_LIKELY']",
                        style: { "line-style": "dashed" },
                    },
                    { selector: "edge.dim", style: { opacity: 0.12 } },
                ],
            });
            cyRef.current = cy;

            return () => {
                cy.destroy();
                cyRef.current = null;
            };
        }, [tokens, token]);

        React.useEffect(() => {
            const cy = cyRef.current;
            if (!cy || !tokens["--match"]) return;

            const elements: cytoscape.ElementDefinition[] = [];
            // Degree drives the node size: the hub of a join is worth finding first.
            const degree = new Map<string, number>();
            for (const n of graph.nodes) degree.set(n.id, 0);
            for (const e of graph.edges) {
                degree.set(e.left, (degree.get(e.left) ?? 0) + 1);
                degree.set(e.right, (degree.get(e.right) ?? 0) + 1);
            }

            const silos = new Set<string>();
            for (const n of graph.nodes) {
                silos.add(n.silo);
                const engine = engineFor(engines ?? new Map(), n.silo);
                elements.push({
                    group: "nodes" as const,
                    data: {
                        id: n.id,
                        // The marker rides in the label because a label is text,
                        // and text survives a zoom level a 4px ring does not.
                        label: n.is_bridge ? `◆ ${n.asset}` : n.asset,
                        kind: "table",
                        silo: n.silo,
                        schema: n.schema,
                        bridge: n.is_bridge ? "yes" : "no",
                        fill: token(engine.token),
                        shape: engine.shape,
                        cycle: String(engine.cycle),
                        engineLabel: engine.label,
                        size: `${Math.min(64, 26 + 5 * (degree.get(n.id) ?? 0))}px`,
                    },
                });
                elements.push({
                    group: "edges" as const,
                    data: {
                        id: `in:${n.silo}->${n.id}`,
                        source: `silo:${n.silo}`,
                        target: n.id,
                        color: token("--neutral"),
                        // Not a promotion: this is the containment edge that ties a table
                        // to its silo hub, so no promotion selector may match it.
                        promotion: "CONTAINMENT",
                    },
                });
            }

            const weakEdge = token("--candidate");
            for (const e of graph.edges) {
                elements.push({
                    group: "edges" as const,
                    data: {
                        // Concept is part of the id: two tables can be joined by two
                        // different keys, and drawing them as one line would invent a
                        // single relationship that does not exist.
                        id: `${e.left}->${e.right}::${e.concept}`,
                        source: e.left,
                        target: e.right,
                        color: e.promotion === "MATCH" ? token("--match") : weakEdge,
                        promotion: e.promotion,
                    },
                });
            }

            for (const s of silos) {
                elements.push({
                    group: "nodes" as const,
                    data: { id: `silo:${s}`, label: s, kind: "silo", silo: s },
                });
            }

            cy.elements().remove();
            if (elements.length === 0) {
                setStats({ nodes: 0, edges: 0 });
                return;
            }
            cy.add(elements);
            cy.layout({
                name: "cose-bilkent",
                animate: false,
                nodeRepulsion: 8000,
                idealEdgeLength: 110,
                edgeElasticity: 0.45,
                gravity: 0.25,
                numIter: 1500,
                fit: true,
                padding: 30,
            } as LayoutOptions).run();

            setStats({ nodes: cy.nodes().length, edges: cy.edges().length });
            setFocusIndex(0);
        }, [graph, engines, tokens, token]);

        React.useEffect(() => {
            const cy = cyRef.current;
            if (!cy) return;
            cy.nodes().removeClass("highlight dim");
            cy.edges().removeClass("dim");
            if (!highlightSilo) return;

            const safe = highlightSilo.replace(/["\\]/g, "\\$&");
            cy.nodes(`[silo = "${safe}"]`).addClass("highlight");
            cy.nodes().not(`[silo = "${safe}"]`).addClass("dim");
            const nodeIds = new Set(cy.nodes(`[silo = "${safe}"]`).map((n) => n.id()));
            cy.edges().forEach((e) => {
                const touchesHub = nodeIds.has(e.data("source") as string);
                if (!(touchesHub && nodeIds.has(e.data("target") as string))) e.addClass("dim");
            });
        }, [highlightSilo, graph]);

        /** Tables only: a silo hub is a container, not something to inspect. */
        const selectable = React.useMemo(
            () => graph.nodes.filter((n) => n.silo !== undefined).map((n) => n.id),
            [graph],
        );

        const paintFocus = React.useCallback(
            (index: number) => {
                const cy = cyRef.current;
                if (!cy) return;
                cy.nodes().removeClass("kb-focus");
                const id = selectable[index];
                if (!id) return;
                const node = cy.getElementById(id);
                if (node.nonempty()) node.addClass("kb-focus");
            },
            [selectable],
        );

        React.useEffect(() => {
            paintFocus(focusIndex);
        }, [focusIndex, paintFocus, stats]);

        const announce = React.useCallback(
            (index: number) => {
                const id = selectable[index];
                if (!id) return;
                const node = graph.nodes.find((n) => n.id === id);
                if (!node) return;
                const engine = engineFor(engines ?? new Map(), node.silo);
                const reach = node.silos_reached.filter((s) => s !== node.silo);
                setAnnouncement(
                    `${id}. Engine ${engine.label}. ${
                        node.is_bridge
                            ? `Bridge table reaching ${reach.length} other silos: ${reach.join(", ") || "none"}.`
                            : reach.length
                                ? `Reaches ${reach.join(", ")}.`
                                : "Reaches no other silo."
                    }`,
                );
            },
            [selectable, graph, engines],
        );

        const onKeyDown = React.useCallback(
            (e: React.KeyboardEvent<HTMLDivElement>) => {
                if (selectable.length === 0) return;
                let next = focusIndex;
                switch (e.key) {
                    case "ArrowRight":
                    case "ArrowDown":
                        next = (focusIndex + 1) % selectable.length;
                        break;
                    case "ArrowLeft":
                    case "ArrowUp":
                        next = (focusIndex - 1 + selectable.length) % selectable.length;
                        break;
                    case "Home":
                        next = 0;
                        break;
                    case "End":
                        next = selectable.length - 1;
                        break;
                    case "Enter":
                    case " ": {
                        const id = selectable[focusIndex];
                        if (id && onSelect) onSelect(id);
                        e.preventDefault();
                        return;
                    }
                    default:
                        return;
                }
                e.preventDefault();
                setFocusIndex(next);
                announce(next);
            },
            [focusIndex, selectable, announce, onSelect],
        );

        React.useEffect(() => {
            const cy = cyRef.current;
            if (!cy || !onSelect) return;
            cy.off("tap");
            cy.on("tap", "node", (evt) => {
                const d = evt.target.data();
                if (d.kind === "silo") return;
                const idx = selectable.indexOf(String(d.id));
                if (idx >= 0) setFocusIndex(idx);
                onSelect(String(d.id));
            });
            cy.on("tap", (evt) => {
                if (evt.target === cy) onSelect(null);
            });
        }, [onSelect, graph, selectable]);

        const bridges: GraphNode[] = graph.bridges;

        const enginesInUse = React.useMemo(() => {
            const unique = new Map<string, EngineRef>();
            for (const n of graph.nodes) {
                const e = engineFor(engines ?? new Map(), n.silo);
                unique.set(e.id, e);
            }
            return [...unique.values()].sort(
                (a, b) => a.slot - b.slot || a.cycle - b.cycle || a.id.localeCompare(b.id),
            );
        }, [graph, engines]);

        return (
            <div
                className="relative overflow-hidden rounded-lg border border-hairline bg-surface-2"
                style={{ height }}
            >
                {graph.nodes.length === 0 ? (
                    <div className="grid h-full place-items-center p-6">
                        <EmptyState
                            icon={Network}
                            title="No tables in the graph"
                            description="Run a weave to produce the table-level graph."
                            className="border-0 bg-transparent"
                        />
                    </div>
                ) : !tokens["--match"] ? (
                    /* First paint only: the tokens are read after mount. */
                    <div className="h-full w-full p-4">
                        <Skeleton variant="block" className="h-full" />
                    </div>
                ) : (
                    <>
                        <div
                            ref={containerRef}
                            className="cy-container"
                            role="img"
                            tabIndex={0}
                            aria-label={`Table graph: ${stats.nodes} nodes, ${stats.edges} edges, ${enginesInUse.length} engine${enginesInUse.length === 1 ? "" : "s"}, ${bridges.length} bridge table${bridges.length === 1 ? "" : "s"}. Arrow keys move between tables, Enter selects one, and the same data is in the text alternative below the graph.`}
                            onKeyDown={onKeyDown}
                        />

                        <p className="t-mono absolute bottom-2 right-2 rounded-md border border-hairline bg-background/90 px-2 py-0.5 text-muted-foreground">
                            {stats.nodes} nodes · {stats.edges} edges
                        </p>

                        <p aria-live="polite" className="sr-only">
                            {announcement}
                        </p>

                        <details className="absolute bottom-8 left-2 max-w-[min(30rem,calc(100%-1rem))] rounded-md border border-hairline bg-background/95 text-sm">
                            <summary className="cursor-pointer px-2 py-1 text-xs font-semibold">
                                Text alternative ({graph.edges.length} link
                                {graph.edges.length === 1 ? "" : "s"})
                            </summary>
                            <div className="max-h-56 overflow-auto border-t border-hairline">
                                <table className="w-full text-left">
                                    <caption className="sr-only">
                                        Every table-to-table link in the graph, the
                                        identifier concept that produced it, and its
                                        verdict. Bridges are listed first.
                                    </caption>
                                    <thead className="sticky top-0">
                                        <tr>
                                            <th scope="col" className="th-dense">Left table</th>
                                            <th scope="col" className="th-dense">Shared key</th>
                                            <th scope="col" className="th-dense">Right table</th>
                                            <th scope="col" className="th-dense">Verdict</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {[...graph.edges]
                                            .sort((a, b) => {
                                                const ab = bridges.some((n) => n.id === a.left);
                                                const bb = bridges.some((n) => n.id === b.left);
                                                return ab === bb ? 0 : ab ? -1 : 1;
                                            })
                                            .map((e, i) => {
                                                const left = graph.nodes.find((n) => n.id === e.left);
                                                const right = graph.nodes.find((n) => n.id === e.right);
                                                return (
                                                    <tr key={i}>
                                                        <td className="t-mono px-2 py-1">
                                                            {left?.is_bridge ? "◆ " : ""}
                                                            {e.left}
                                                        </td>
                                                        <td className="t-mono px-2 py-1">{e.concept}</td>
                                                        <td className="t-mono px-2 py-1">
                                                            {right?.is_bridge ? "◆ " : ""}
                                                            {e.right}
                                                        </td>
                                                        <td className="t-mono px-2 py-1">
                                                            <span
                                                                aria-hidden
                                                                className="mr-1.5 inline-block h-0 w-4 align-middle border-t-2"
                                                                style={{
                                                                    borderTopColor:
                                                                        e.promotion === "MATCH"
                                                                            ? tokens["--match"] ?? undefined
                                                                            : tokens["--candidate"] ?? undefined,
                                                                    borderTopStyle: PROMOTION_DASH[e.promotion]
                                                                        ? "dashed"
                                                                        : "solid",
                                                                }}
                                                            />
                                                            {e.promotion}
                                                        </td>
                                                    </tr>
                                                );
                                            })}
                                    </tbody>
                                </table>
                            </div>
                        </details>
                    </>
                )}
            </div>
        );
    },
);