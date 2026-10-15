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
 *   * a **node** is a table (``silo[.schema].asset``), labelled by asset and
 *     coloured by whether it is a **bridge** — a table reaching two or more
 *     silos other than its own;
 *   * an **edge** is an identifier concept shared between two tables;
 *   * a **silo hub** (the larger node) connects the tables that live in it, so
 *     a bridge reads as the table with lines leaving its own hub.
 *
 * Palette note: cytoscape 3.x parses colours with its own legacy parser and
 * cannot read ``oklch()``, so the palette is explicit sRGB hex — the measured
 * renderings of the matching ``globals.css`` tokens, same as
 * ``evidence-map.tsx``. Reading ``--attention`` at runtime would silently fall
 * back to grey for every bridge, i.e. hide exactly what this view exists to
 * show.
 */

import * as React from "react";
import cytoscape, { Core, LayoutOptions } from "cytoscape";
import coseBilkent from "cytoscape-cose-bilkent";
import { Network } from "lucide-react";

import type { GraphNode, RelationshipGraph } from "@/lib/types";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";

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

interface Palette {
    table: string;
    bridge: string;
    silo: string;
    nodeInk: string;
    edge: string;
    weakEdge: string;
    labelInk: string;
    labelHalo: string;
    highlight: string;
}

/**
 * light: --layer-ops #006770 · --attention #8a4b00 · --primary #006775 ·
 *        --match #00663a · --foreground #111820 · --surface-1 #ecf1f4
 * dark : --layer-ops #56d3da · --attention #f0b45e · --primary #5aceda ·
 *        --match #5ad791 · --foreground #edf1f2 · --surface-1 #0f161c
 */
const LIGHT_PALETTE: Palette = {
    table: "#006770",
    bridge: "#8a4b00",
    silo: "#006775",
    nodeInk: "#f9fdfd",
    edge: "#00663a",
    weakEdge: "#8a6d3b",
    labelInk: "#111820",
    labelHalo: "#ecf1f4",
    highlight: "#00663a",
};

const DARK_PALETTE: Palette = {
    table: "#56d3da",
    bridge: "#f0b45e",
    silo: "#5aceda",
    nodeInk: "#091018",
    edge: "#5ad791",
    weakEdge: "#c9a86a",
    labelInk: "#edf1f2",
    labelHalo: "#0f161c",
    highlight: "#5ad791",
};

function readPalette(): Palette {
    if (typeof window === "undefined") return LIGHT_PALETTE;
    return document.documentElement.classList.contains("dark") ? DARK_PALETTE : LIGHT_PALETTE;
}

interface TableGraphMapProps {
    graph: RelationshipGraph;
    /** Dim everything outside this silo. */
    highlightSilo?: string;
    onSelect?: (tableId: string | null) => void;
    height?: number | string;
}

export interface TableGraphMapHandle {
    fit(): void;
}

export const TableGraphMap = React.forwardRef<TableGraphMapHandle, TableGraphMapProps>(
    function TableGraphMap({ graph, highlightSilo, onSelect, height = 600 }, ref) {
        const containerRef = React.useRef<HTMLDivElement>(null);
        const cyRef = React.useRef<Core | null>(null);
        const [palette, setPalette] = React.useState<Palette | null>(null);
        const [stats, setStats] = React.useState({ nodes: 0, edges: 0 });

        React.useEffect(() => {
            const sync = () => setPalette(readPalette());
            sync();
            const observer = new MutationObserver(sync);
            observer.observe(document.documentElement, {
                attributes: true,
                attributeFilter: ["class", "style"],
            });
            return () => observer.disconnect();
        }, []);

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
            if (!palette || !containerRef.current) return;
            ensureRegistered();

            const cy = cytoscape({
                container: containerRef.current,
                wheelSensitivity: 0.2,
                style: [
                    {
                        selector: "node",
                        style: {
                            "background-color": palette.table,
                            "border-color": palette.labelHalo,
                            "border-width": 1.5,
                            label: "data(label)",
                            color: palette.labelInk,
                            "font-size": 10,
                            "text-valign": "bottom",
                            "text-halign": "center",
                            "text-margin-y": 5,
                            "text-background-color": palette.labelHalo,
                            "text-background-opacity": 1,
                            "text-background-padding": "2px",
                            "text-background-shape": "roundrectangle",
                            width: "data(size)",
                            height: "data(size)",
                        },
                    },
                    {
                        // The bridge is the point of the screen, so it gets a colour of its
                        // own rather than a stroke: a stroke is unreadable at fit-to-view
                        // zoom, which is how this graph is actually read.
                        selector: "node[bridge = 'yes']",
                        style: {
                            "background-color": palette.bridge,
                            "border-width": 3,
                            "font-size": 11,
                            "font-weight": 700,
                        },
                    },
                    {
                        selector: "node[kind = 'silo']",
                        style: {
                            "background-color": palette.silo,
                            label: "data(label)",
                            color: palette.nodeInk,
                            "text-background-color": palette.silo,
                            "text-background-opacity": 1,
                            "font-size": 13,
                            "font-weight": 700,
                            width: "58px",
                            height: "58px",
                        },
                    },
                    {
                        selector: "node.highlight",
                        style: { "border-color": palette.highlight, "border-width": 4 },
                    },
                    { selector: "node.dim", style: { opacity: 0.25 } },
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
        }, [palette]);

        React.useEffect(() => {
            const cy = cyRef.current;
            if (!cy || !palette) return;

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
                elements.push({
                    group: "nodes" as const,
                    data: {
                        id: n.id,
                        label: n.asset,
                        kind: "table",
                        silo: n.silo,
                        schema: n.schema,
                        bridge: n.is_bridge ? "yes" : "no",
                        size: `${Math.min(64, 26 + 5 * (degree.get(n.id) ?? 0))}px`,
                    },
                });
                elements.push({
                    group: "edges" as const,
                    data: {
                        id: `in:${n.silo}->${n.id}`,
                        source: `silo:${n.silo}`,
                        target: n.id,
                        color: palette.table,
                        // Not a promotion: this is the containment edge that ties a table
                        // to its silo hub, so no promotion selector may match it.
                        promotion: "CONTAINMENT",
                    },
                });
            }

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
                        color: e.promotion === "MATCH" ? palette.edge : palette.weakEdge,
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
        }, [graph, palette]);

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

        React.useEffect(() => {
            const cy = cyRef.current;
            if (!cy || !onSelect) return;
            cy.off("tap");
            cy.on("tap", "node", (evt) => {
                const d = evt.target.data();
                if (d.kind === "silo") return;
                onSelect(String(d.id));
            });
            cy.on("tap", (evt) => {
                if (evt.target === cy) onSelect(null);
            });
        }, [onSelect, graph]);

        const bridges: GraphNode[] = graph.bridges;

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
                ) : !palette ? (
                    /* First paint only: the palette is read after mount. */
                    <div className="h-full w-full p-4">
                        <Skeleton variant="block" className="h-full" />
                    </div>
                ) : (
                    <>
                        <div
                            ref={containerRef}
                            className="cy-container"
                            role="application"
                            aria-label={`Table graph: ${stats.nodes} nodes and ${stats.edges} edges, including ${bridges.length} bridge table(s).`}
                        />

                        <ul className="absolute left-2 top-2 flex flex-wrap gap-1.5" aria-label="Legend">
                            <li className="flex items-center gap-1.5 rounded-md border border-hairline bg-background/90 px-1.5 py-0.5">
                                <span
                                    aria-hidden
                                    className="inline-block h-2.5 w-2.5 rounded-full"
                                    style={{ backgroundColor: palette.table }}
                                />
                                <span className="t-mono text-[10px]">table</span>
                            </li>
                            <li className="flex items-center gap-1.5 rounded-md border border-hairline bg-background/90 px-1.5 py-0.5">
                                <span
                                    aria-hidden
                                    className="inline-block h-2.5 w-2.5 rounded-full"
                                    style={{ backgroundColor: palette.bridge }}
                                />
                                <span className="t-mono text-[10px]">bridge ({bridges.length})</span>
                            </li>
                            <li className="flex items-center gap-1.5 rounded-md border border-hairline bg-background/90 px-1.5 py-0.5">
                                <span
                                    aria-hidden
                                    className="inline-block h-0 w-4 border-t-2"
                                    style={{ borderTopColor: palette.edge }}
                                />
                                <span className="t-mono text-[10px]">MATCH</span>
                            </li>
                            <li className="flex items-center gap-1.5 rounded-md border border-hairline bg-background/90 px-1.5 py-0.5">
                                <span
                                    aria-hidden
                                    className="inline-block h-0 w-4 border-t-2 border-dashed"
                                    style={{ borderTopColor: palette.weakEdge }}
                                />
                                <span className="t-mono text-[10px]">CANDIDATE_LIKELY</span>
                            </li>
                        </ul>

                        <p className="t-mono absolute bottom-2 right-2 rounded-md border border-hairline bg-background/90 px-2 py-0.5 text-muted-foreground">
                            {stats.nodes} nodes · {stats.edges} edges
                        </p>
                    </>
                )}
            </div>
        );
    },
);
