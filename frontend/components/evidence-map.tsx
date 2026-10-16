"use client";

/**
 * Cytoscape evidence graph, at column level.
 *
 * Public API unchanged in spirit (`pairs`, `highlightSilo`, `onSelect`, `height`,
 * plus the imperative `fit` / `search` / `clearSearch` handle), plus the engine
 * map that decides what a node's colour means.
 *
 * WHY THERE IS NO PALETTE CONSTANT IN THIS FILE
 * --------------------------------------------
 * Cytoscape 3.x parses colours with its own legacy parser and cannot read
 * `oklch()`. Handed the raw custom property it re-serialises as `lab(...)`,
 * rejects it, and silently falls back to its default grey `#999` in BOTH
 * themes. The previous fix was two hand-written hex palettes, one per theme,
 * copied from `globals.css` by hand: the token file stopped being the source of
 * truth and the colours could drift from it without anything failing.
 *
 * A browser has no such limit, so the tokens are resolved at runtime through a
 * 1x1 canvas probe (`lib/token-colors.ts`). One lookup, one cache, no literal
 * colour left in this component. The tokens in `globals.css` are the only place
 * a colour is written down.
 *
 * WHAT A NODE MEANS NOW
 * ---------------------
 * A column node is filled and shaped by the **engine** of the silo it lives in,
 * not by its silo. Before, every column node was the same teal and the only
 * thing colour distinguished was the silo hub. A silo is now the large ellipse
 * that holds its columns, which is the relationship the layout already encoded.
 *
 * `role="application"` is gone on purpose: it switches a screen reader out of
 * browse mode for a container that implements no application-level commands.
 * The canvas is an image (`role="img"`) with a real text equivalent below it and
 * a working keyboard path over the nodes.
 */

import * as React from "react";
import cytoscape, { Core, LayoutOptions } from "cytoscape";
import coseBilkent from "cytoscape-cose-bilkent";
import type { CandidatePair, Promotion } from "@/lib/types";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { Network } from "lucide-react";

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

/** Every token this component needs, in one list so one lookup covers all. */
const TOKENS = [
  "--match",
  "--candidate",
  "--reduced",
  "--excluded",
  "--neutral",
  "--border",
  "--foreground",
  "--surface-1",
  "--primary",
  "--primary-foreground",
  ...Array.from({ length: 6 }, (_, i) => `--engine-${i + 1}`),
] as const;

interface EvidenceMapProps {
  pairs: CandidatePair[];
  /** Silo name to engine. Absent means every node renders as unknown. */
  engines?: Map<string, EngineRef>;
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
  function EvidenceMap(
    { pairs, engines, highlightSilo, onSelect, height = 600 },
    ref,
  ) {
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

    const edgeColor = React.useCallback(
      (promotion: string): string => {
        switch (promotion) {
          case "MATCH":
            return token("--match");
          case "CANDIDATE_LIKELY":
            return token("--candidate");
          case "REDUCED":
            return token("--reduced");
          case "EXCLUDED":
            return token("--excluded");
          default:
            return token("--neutral");
        }
      },
      [token],
    );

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
      if (!containerRef.current) return;
      if (!tokens["--match"]) return; // tokens not resolved yet
      ensureRegistered();

      const cy = cytoscape({
        container: containerRef.current,
        wheelSensitivity: 0.2,
        style: [
          {
            selector: "node",
            style: {
              "background-color": "data(fill)",
              // `data(shape)` maps a node data field onto the shape. Cytoscape
              // resolves it at runtime; the bundled typings only admit a bare
              // shape name, so the cast is deliberate and is verified against
              // the live DOM in the measurement pass, not assumed.
              shape: "data(shape)" as never,
              "border-color": token("--surface-1"),
              "border-width": 1.5,
              label: "data(label)",
              // Glyph colour vs. halo colour are separate: the halo is the
              // surface the label sits on, the glyph is the ink on top of it.
              color: token("--foreground"),
              "font-size": 10,
              "text-valign": "bottom",
              "text-halign": "center",
              "text-margin-y": 5,
              "text-background-color": token("--surface-1"),
              "text-background-opacity": 1,
              "text-background-padding": "2px",
              "text-background-shape": "roundrectangle",
              width: "34px",
              height: "34px",
            },
          },
          {
            // A silo is the hub that holds its columns. Ellipse, always, at a
            // size nothing else uses, so the three node classes stay separable
            // at any zoom.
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
          // Engines past the scale width repeat the hue, so they repeat the
          // shape too. The ring is what makes that repeat readable instead of
          // silent: each pass through the scale gets its own ring style.
          ...[1, 2, 3].map((cycle) => ({
            selector: `node[cycle = '${cycle}']`,
            style: {
              "border-color": token("--foreground"),
              "border-style": CYCLE_BORDER_STYLES[cycle],
              "border-width": 2,
            },
          })),
          {
            selector: "node.highlight",
            style: {
              "border-color": token("--match"),
              "border-width": 4,
            },
          },
          {
            selector: "node.dim",
            style: { opacity: 0.25 },
          },
          {
            // Keyboard focus. An underlay reads at fit-to-view zoom, where a
            // 1.5px border does not.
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
    }, [tokens, token]);

    // Update data on pair changes.
    React.useEffect(() => {
      const cy = cyRef.current;
      if (!cy) return;

      const silos = new Set<string>();
      const columnsBySilo = new Map<string, string[]>();
      const nodeMap = new Map<string, NodeKey>();
      const elements: cytoscape.ElementDefinition[] = [];

      const pushColumn = (key: NodeKey) => {
        const id = nodeId(key);
        if (nodeMap.has(id)) return;
        nodeMap.set(id, key);
        const engine = engineFor(engines ?? new Map(), key.silo);
        elements.push({
          group: "nodes" as const,
          data: {
            id,
            label: key.column,
            kind: "column",
            silo: key.silo,
            schema: key.schema,
            asset: key.asset,
            column: key.column,
            fill: token(engine.token),
            shape: engine.shape,
            cycle: String(engine.cycle),
            engineLabel: engine.label,
          },
        });
        const list = columnsBySilo.get(key.silo);
        if (list) list.push(id);
        else columnsBySilo.set(key.silo, [id]);
      };

      for (const p of pairs) {
        silos.add(p.left.silo);
        silos.add(p.right.silo);
        const ln = nodeId(p.left);
        const rn = nodeId(p.right);
        pushColumn(p.left);
        pushColumn(p.right);
        const style = PROMOTION_STYLE[p.promotion] ?? PROMOTION_STYLE.NO;
        elements.push({
          group: "edges" as const,
          data: {
            id: `${ln}->${rn}`,
            source: ln,
            target: rn,
            color: edgeColor(p.promotion),
            width: style.width,
            promotion: p.promotion,
          },
        });
      }

      for (const s of silos) {
        elements.push({
          group: "nodes" as const,
          data: {
            id: `silo:${s}`,
            label: s,
            kind: "silo",
            silo: s,
            fill: token("--primary"),
            shape: "ellipse",
            cycle: "0",
            engineLabel: "silo",
          },
        });
        // Containment. Without these the silo hub is an orphan node: the layout
        // throws it to the edge of the canvas, it groups nothing, and the
        // legend's claim that a silo "holds" its columns is not true of the
        // picture. Thin and neutral, so it never reads as evidence.
        for (const col of columnsBySilo.get(s) ?? []) {
          elements.push({
            group: "edges" as const,
            data: {
              id: `in:${s}->${col}`,
              source: `silo:${s}`,
              target: col,
              color: token("--border"),
              width: 1,
              // No promotion value, so no verdict selector can match it.
              promotion: "CONTAINMENT",
            },
          });
        }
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
    }, [pairs, engines, token, edgeColor]);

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

    /** Columns only: a silo hub is a container, not something to inspect. */
    const selectable = React.useMemo(
      () =>
        pairs
          .flatMap((p) => [p.left, p.right])
          .filter((ref, i, all) => all.findIndex((o) => nodeId(o) === nodeId(ref)) === i),
      [pairs],
    );

    /** Paint the keyboard focus onto exactly one node. */
    const paintFocus = React.useCallback((index: number) => {
      const cy = cyRef.current;
      if (!cy) return;
      cy.nodes().removeClass("kb-focus");
      const key = selectable[index];
      if (!key) return;
      const node = cy.getElementById(nodeId(key));
      if (node.nonempty()) node.addClass("kb-focus");
    }, [selectable]);

    React.useEffect(() => {
      paintFocus(focusIndex);
    }, [focusIndex, paintFocus, stats]);

    const announce = React.useCallback((index: number) => {
      const key = selectable[index];
      if (!key) return;
      const engine = engineFor(engines ?? new Map(), key.silo);
      const where = [key.silo, key.schema, key.asset, key.column].filter(Boolean).join(".");
      setAnnouncement(`${where}. Engine ${engine.label}.`);
    }, [selectable, engines]);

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
            const key = selectable[focusIndex];
            if (key && onSelect) {
              onSelect({
                silo: key.silo,
                schema: key.schema,
                asset: key.asset,
                column: key.column,
              });
            }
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

    // Click → select handler.
    React.useEffect(() => {
      const cy = cyRef.current;
      if (!cy || !onSelect) return;
      cy.off("tap");
      cy.on("tap", "node", (evt) => {
        const d = evt.target.data();
        if (d.kind === "silo") return;
        // Keep the keyboard cursor where the mouse went, so the two never
        // disagree about which node is "current".
        const idx = selectable.findIndex(
          (k) => nodeId(k) === evt.target.id(),
        );
        if (idx >= 0) setFocusIndex(idx);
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
    }, [onSelect, pairs, selectable]);

    const enginesInUse = React.useMemo(() => {
      const unique = new Map<string, EngineRef>();
      for (const p of pairs) {
        const e = engineFor(engines ?? new Map(), p.left.silo);
        unique.set(e.id, e);
      }
      for (const p of pairs) {
        const e = engineFor(engines ?? new Map(), p.right.silo);
        unique.set(e.id, e);
      }
      return [...unique.values()].sort(
        (a, b) => a.slot - b.slot || a.cycle - b.cycle || a.id.localeCompare(b.id),
      );
    }, [pairs, engines]);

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
        ) : !tokens["--match"] ? (
          /* First paint only: the tokens are read after mount. Showing the
             "no evidence" empty state here would be a lie for one frame. */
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
              aria-label={`Column graph: ${stats.nodes} nodes, ${stats.edges} edges, ${enginesInUse.length} engine${enginesInUse.length === 1 ? "" : "s"}. Arrow keys move between columns, Enter selects one, and the same data is in the text alternative below the graph.`}
              onKeyDown={onKeyDown}
            />

            <p className="t-mono absolute bottom-2 right-2 rounded-md border border-hairline bg-background/90 px-2 py-0.5 text-muted-foreground">
              {stats.nodes} nodes · {stats.edges} edges
            </p>

            {/* Announced to assistive tech as the keyboard cursor moves. */}
            <p aria-live="polite" className="sr-only">
              {announcement}
            </p>

            <details className="absolute bottom-8 left-2 max-w-[min(28rem,calc(100%-1rem))] rounded-md border border-hairline bg-background/95 text-sm">
              <summary className="cursor-pointer px-2 py-1 text-xs font-semibold">
                Text alternative ({pairs.length} pair{pairs.length === 1 ? "" : "s"})
              </summary>
              <div className="max-h-56 overflow-auto border-t border-hairline">
                <table className="w-full text-left">
                  <caption className="sr-only">
                    Every classified column pair in the graph, with its verdict.
                  </caption>
                  <thead className="sticky top-0">
                    <tr>
                      <th scope="col" className="th-dense">Left column</th>
                      <th scope="col" className="th-dense">Right column</th>
                      <th scope="col" className="th-dense">Verdict</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pairs.map((p, i) => (
                      <tr key={i}>
                        <td className="t-mono px-2 py-1">
                          {[p.left.silo, p.left.schema, p.left.asset, p.left.column]
                            .filter(Boolean)
                            .join(".")}
                        </td>
                        <td className="t-mono px-2 py-1">
                          {[p.right.silo, p.right.schema, p.right.asset, p.right.column]
                            .filter(Boolean)
                            .join(".")}
                        </td>
                        <td className="t-mono px-2 py-1">
                          <span
                            aria-hidden
                            className="mr-1.5 inline-block h-0 w-4 align-middle border-t-2"
                            style={{
                              borderTopColor: edgeColor(p.promotion),
                              borderTopStyle: PROMOTION_DASH[p.promotion] ? "dashed" : "solid",
                            }}
                          />
                          {p.promotion}
                        </td>
                      </tr>
                    ))}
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