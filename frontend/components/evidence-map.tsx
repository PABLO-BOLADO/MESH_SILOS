"use client";

/**
 * Cytoscape evidence graph.
 *
 * Public API unchanged (`pairs`, `highlightSilo`, `onSelect`, `height`, plus the
 * imperative `fit` / `search` / `clearSearch` handle) — every existing caller
 * keeps working.
 *
 * Palette note: cytoscape 3.x parses colours with its own legacy parser and
 * CANNOT read `oklch()`. Reading the raw custom property handed it
 * `oklch(...)`, which it re-serialised as `lab(...)` and then rejected
 * ("The style property `background-color: lab(...)` is invalid"), silently
 * falling back to its default grey #999 in BOTH themes. The palette below is
 * therefore two explicit hex sets, one per theme, whose values are the measured
 * sRGB renderings of the matching globals.css tokens.
 *
 * Label note: the label glyph colour and the label halo colour are different
 * jobs. Both used to be `--foreground`, which paints every label as a solid ink
 * bar with ink glyphs on top — a measured 1.0:1.
 */

import * as React from "react";
import cytoscape, { Core, LayoutOptions } from "cytoscape";
import coseBilkent from "cytoscape-cose-bilkent";
import type { CandidatePair, Promotion } from "@/lib/types";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { Network } from "lucide-react";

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

interface EdgeStyle {
  width: number;
  dash?: number[];
  label: string;
}

const PROMOTION_STYLE: Record<Promotion, EdgeStyle> = {
  MATCH: { width: 2.5, label: "MATCH" },
  CANDIDATE_LIKELY: { width: 1.6, dash: [4, 3], label: "CANDIDATE_LIKELY" },
  NO: { width: 0.6, dash: [1, 4], label: "NO" },
  REDUCED: { width: 1.4, dash: [2, 2], label: "REDUCED" },
  EXCLUDED: { width: 2.2, dash: [6, 3], label: "EXCLUDED" },
};

interface Palette {
  match: string;
  candidate: string;
  reduced: string;
  excluded: string;
  neutral: string;
  node: string;
  nodeInk: string;
  silo: string;
  labelInk: string;
  labelHalo: string;
  highlight: string;
}

/**
 * Measured sRGB renderings of the globals.css tokens, one set per theme.
 * light: --layer-ops #006770 · --primary #006775 · --match #00663a ·
 *        --candidate #eab444 · --reduced #6444a1 · --excluded #b3241f ·
 *        --neutral #53595e · --foreground #111820 · --surface-1 #ecf1f4
 * dark : --layer-ops #56d3da · --primary #5aceda · --match #5ad791 ·
 *        --candidate #f8c153 · --reduced #bfa6ff · --excluded #ff8b7d ·
 *        --neutral #a2a9af · --foreground #edf1f2 · --surface-1 #0f161c
 */
const LIGHT_PALETTE: Palette = {
  match: "#00663a",
  candidate: "#eab444",
  reduced: "#6444a1",
  excluded: "#b3241f",
  neutral: "#53595e",
  node: "#006770",
  nodeInk: "#f9fdfd",
  silo: "#006775",
  labelInk: "#111820",
  labelHalo: "#ecf1f4",
  highlight: "#00663a",
};

const DARK_PALETTE: Palette = {
  match: "#5ad791",
  candidate: "#f8c153",
  reduced: "#bfa6ff",
  excluded: "#ff8b7d",
  neutral: "#a2a9af",
  node: "#56d3da",
  nodeInk: "#091018",
  silo: "#5aceda",
  labelInk: "#edf1f2",
  labelHalo: "#0f161c",
  highlight: "#5ad791",
};

/** next-themes puts `.dark` on <html>; that class is the only switch needed. */
function readPalette(): Palette {
  if (typeof window === "undefined") return LIGHT_PALETTE;
  return document.documentElement.classList.contains("dark")
    ? DARK_PALETTE
    : LIGHT_PALETTE;
}

function edgeColor(p: Palette, promotion: string): string {
  switch (promotion) {
    case "MATCH":
      return p.match;
    case "CANDIDATE_LIKELY":
      return p.candidate;
    case "REDUCED":
      return p.reduced;
    case "EXCLUDED":
      return p.excluded;
    default:
      return p.neutral;
  }
}

interface EvidenceMapProps {
  pairs: CandidatePair[];
  highlightSilo?: string;
  onSelect?: (key: { silo: string; asset: string; column: string; schema?: string } | null) => void;
  height?: number | string;
}

export interface EvidenceMapHandle {
  fit(): void;
  /** Returns the count of matching nodes. */
  search(query: string): number;
  clearSearch(): void;
}

interface NodeKey {
  silo: string;
  asset: string;
  column: string;
  /** Physical namespace, so ``ventas.orders`` and ``staging.orders`` are two nodes. */
  schema?: string;
}

function nodeId(k: NodeKey): string {
  return `${k.silo}::${k.schema ?? ""}::${k.asset}::${k.column}`;
}

export const EvidenceMap = React.forwardRef<EvidenceMapHandle, EvidenceMapProps>(
  function EvidenceMap({ pairs, highlightSilo, onSelect, height = 600 }: EvidenceMapProps, ref) {
    const containerRef = React.useRef<HTMLDivElement>(null);
    const cyRef = React.useRef<Core | null>(null);
    const [palette, setPalette] = React.useState<Palette | null>(null);
    const [stats, setStats] = React.useState({ nodes: 0, edges: 0 });

    // Palette follows the theme.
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

    // Expose imperative API to parent (Fit / Search).
    React.useImperativeHandle(ref, () => ({
      fit() {
        const cy = cyRef.current;
        if (!cy) return;
        cy.animate(
          { fit: { eles: cy.elements(), padding: 30 } },
          { duration: 320, easing: "ease-out" },
        );
      },
      search(query: string) {
        const cy = cyRef.current;
        if (!cy) return 0;
        const q = query.trim().toLowerCase();
        cy.nodes().removeClass("highlight dim");
        if (!q) return 0;
        const matches = cy.nodes().filter((n) => {
          const data: { label?: string; silo?: string } = n.data();
          return (
            (data.label ?? "").toLowerCase().includes(q) ||
            (data.silo ?? "").toLowerCase().includes(q)
          );
        });
        cy.nodes().difference(matches).addClass("dim");
        matches.addClass("highlight");
        if (matches.length > 0) {
          cy.animate(
            { fit: { eles: matches, padding: 50 } },
            { duration: 280, easing: "ease-out" },
          );
        }
        return matches.length;
      },
      clearSearch() {
        cyRef.current?.nodes().removeClass("highlight dim");
      },
    }), []);

    // Mount Cytoscape once per palette.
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
              "background-color": palette.node,
              "border-color": palette.labelHalo,
              "border-width": 1.5,
              label: "data(label)",
              // Glyph colour vs. halo colour are separate: the halo is the
              // surface the label sits on, the glyph is the ink on top of it.
              // Measured 15.70:1 light / 16.03:1 dark.
              color: palette.labelInk,
              "font-size": 10,
              "text-valign": "bottom",
              "text-halign": "center",
              "text-margin-y": 5,
              "text-background-color": palette.labelHalo,
              "text-background-opacity": 1,
              "text-background-padding": "2px",
              "text-background-shape": "roundrectangle",
              width: "34px",
              height: "34px",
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
            style: {
              "border-color": palette.highlight,
              "border-width": 4,
            },
          },
          {
            selector: "node.dim",
            style: { opacity: 0.25 },
          },
          {
            selector: "edge",
            style: {
              width: "data(width)",
              "line-color": "data(color)",
              "line-style": "solid",
              "curve-style": "bezier",
              opacity: 0.9,
            },
          },
          {
            selector:
              "edge[promotion = 'CANDIDATE_LIKELY'], edge[promotion = 'NO'], edge[promotion = 'REDUCED'], edge[promotion = 'EXCLUDED']",
            style: { "line-style": "dashed" },
          },
          {
            selector: "edge.dim",
            style: { opacity: 0.12 },
          },
        ],
      });
      cyRef.current = cy;

      return () => {
        cy.destroy();
        cyRef.current = null;
      };
    }, [palette]);

    // Update data on pair changes.
    React.useEffect(() => {
      const cy = cyRef.current;
      if (!cy) return;

      const silos = new Set<string>();
      const nodeMap = new Map<string, NodeKey>();
      const elements: cytoscape.ElementDefinition[] = [];

      for (const p of pairs) {
        silos.add(p.left.silo);
        silos.add(p.right.silo);
        const ln = nodeId(p.left);
        const rn = nodeId(p.right);
        if (!nodeMap.has(ln)) {
          nodeMap.set(ln, p.left);
          elements.push({
            group: "nodes" as const,
            data: {
              id: ln,
              label: p.left.column,
              kind: "column",
              silo: p.left.silo,
              schema: p.left.schema,
              asset: p.left.asset,
              column: p.left.column,
            },
          });
        }
        if (!nodeMap.has(rn)) {
          nodeMap.set(rn, p.right);
          elements.push({
            group: "nodes" as const,
            data: {
              id: rn,
              label: p.right.column,
              kind: "column",
              silo: p.right.silo,
              schema: p.right.schema,
              asset: p.right.asset,
              column: p.right.column,
            },
          });
        }
        const style = PROMOTION_STYLE[p.promotion] ?? PROMOTION_STYLE.NO;
        elements.push({
          group: "edges" as const,
          data: {
            id: `${ln}->${rn}`,
            source: ln,
            target: rn,
            color: edgeColor(palette ?? LIGHT_PALETTE, p.promotion),
            width: style.width,
            promotion: p.promotion,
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
    }, [pairs, palette]);

    // Highlight silo filter.
    React.useEffect(() => {
      const cy = cyRef.current;
      if (!cy) return;
      cy.nodes().removeClass("highlight dim");
      cy.edges().removeClass("dim");
      if (!highlightSilo) return;

      // Escape quotes/backslashes so a hostile silo name cannot inject a selector.
      const safe = highlightSilo.replace(/["\\]/g, "\\$&");
      cy.nodes(`[silo = "${safe}"]`).addClass("highlight");
      cy.nodes().not(`[silo = "${safe}"]`).addClass("dim");
      const nodeIds = new Set(cy.nodes(`[silo = "${safe}"]`).map((n) => n.id()));
      cy.edges().forEach((e) => {
        if (
          !(
            nodeIds.has(e.data("source") as string) &&
            nodeIds.has(e.data("target") as string)
          )
        ) {
          e.addClass("dim");
        }
      });
    }, [highlightSilo, pairs]);

    // Click → select handler.
    React.useEffect(() => {
      const cy = cyRef.current;
      if (!cy || !onSelect) return;
      cy.off("tap");
      cy.on("tap", "node", (evt) => {
        const d = evt.target.data();
        if (d.kind === "silo") return;
        onSelect({
          silo: d.silo,
          schema: d.schema,
          asset: d.asset,
          column: d.column,
        });
      });
      cy.on("tap", (evt) => {
        if (evt.target === cy) onSelect(null);
      });
    }, [onSelect, pairs]);

    const legend = React.useMemo(
      () =>
        (Object.keys(PROMOTION_STYLE) as Promotion[]).map((k) => ({
          key: k,
          color: edgeColor(palette ?? LIGHT_PALETTE, k),
          dash: PROMOTION_STYLE[k].dash,
        })),
      [palette],
    );

    return (
      <div
        className="relative overflow-hidden rounded-lg border border-hairline bg-surface-2"
        style={{ height }}
      >
        {pairs.length === 0 ? (
          <div className="grid h-full place-items-center p-6">
            <EmptyState
              icon={Network}
              title="No evidence to display"
              description="Run a weave to produce the graph."
              className="border-0 bg-transparent"
            />
          </div>
        ) : !palette ? (
          /* First paint only: the palette is read after mount. Showing the
             "no evidence" empty state here would be a lie for one frame. */
          <div className="h-full w-full p-4">
            <Skeleton variant="block" className="h-full" />
          </div>
        ) : (
          <>
            <div
              ref={containerRef}
              className="cy-container"
              role="application"
              aria-label={`Evidence graph: ${stats.nodes} nodes and ${stats.edges} edges. Use the silo filter and the search box to narrow it.`}
            />

            <ul className="absolute left-2 top-2 flex flex-wrap gap-1.5" aria-label="Edge legend">
              {legend.map((l) => (
                <li
                  key={l.key}
                  className="flex items-center gap-1.5 rounded-md border border-hairline bg-background/90 px-1.5 py-0.5"
                >
                  <span
                    aria-hidden
                    className="inline-block h-0 w-4 border-t-2"
                    style={{
                      borderTopColor: l.color,
                      borderTopStyle: l.dash ? "dashed" : "solid",
                    }}
                  />
                  <span className="t-mono text-[10px]">{l.key}</span>
                </li>
              ))}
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