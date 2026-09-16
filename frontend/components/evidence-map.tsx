"use client";

import * as React from "react";
import cytoscape, { Core, LayoutOptions } from "cytoscape";
import coseBilkent from "cytoscape-cose-bilkent";
import type { CandidatePair } from "@/lib/types";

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

const PROMOTION_STYLE: Record<string, { color: string; width: number; dash?: number[]; label: string }> = {
  MATCH: { color: "#16a34a", width: 2.5, label: "MATCH" },
  CANDIDATE_LIKELY: { color: "#d97706", width: 1.6, dash: [4, 3], label: "CANDIDATE_LIKELY" },
  NO: { color: "#9aa0a6", width: 0.6, dash: [1, 4], label: "NO" },
  REDUCED: { color: "#7c3aed", width: 1.4, dash: [2, 2], label: "REDUCED" },
  EXCLUDED: { color: "#dc2626", width: 2.2, dash: [6, 3], label: "EXCLUDED" },
};

interface EvidenceMapProps {
  pairs: CandidatePair[];
  highlightSilo?: string;
  onSelect?: (key: { silo: string; asset: string; column: string } | null) => void;
  height?: number | string;
}

export interface EvidenceMapHandle {
  fit(): void;
  search(query: string): number;  // returns count of matching nodes
  clearSearch(): void;
}

interface NodeKey { silo: string; asset: string; column: string }

function nodeId(k: NodeKey): string {
  return `${k.silo}::${k.asset}::${k.column}`;
}

export const EvidenceMap = React.forwardRef<EvidenceMapHandle, EvidenceMapProps>(
  function EvidenceMap({ pairs, highlightSilo, onSelect, height = 600 }: EvidenceMapProps, ref) {
  const containerRef = React.useRef<HTMLDivElement>(null);
  const cyRef = React.useRef<Core | null>(null);
  const [stats, setStats] = React.useState<{ nodes: number; edges: number }>({ nodes: 0, edges: 0 });

  // Expose imperative API to parent (Fit / Search).
  React.useImperativeHandle(ref, () => ({
    fit() {
      const cy = cyRef.current;
      if (!cy) return;
      cy.animate({ fit: { eles: cy.elements(), padding: 30 } }, { duration: 320, easing: "ease-out" });
    },
    search(query: string) {
      const cy = cyRef.current;
      if (!cy) return 0;
      const q = query.trim().toLowerCase();
      cy.nodes().removeClass("highlight dim");
      if (!q) return 0;
      const matches = cy.nodes().filter((n) => {
        const data: { label?: string; silo?: string } = n.data();
        return ((data.label ?? "").toLowerCase().includes(q) ||
                (data.silo ?? "").toLowerCase().includes(q));
      });
      const others = cy.nodes().difference(matches);
      others.addClass("dim");
      matches.addClass("highlight");
      if (matches.length > 0) {
        cy.animate({ fit: { eles: matches, padding: 50 } }, { duration: 280, easing: "ease-out" });
      }
      return matches.length;
    },
    clearSearch() {
      const cy = cyRef.current;
      if (!cy) return;
      cy.nodes().removeClass("highlight dim");
    },
  }), []);

  // Mount Cytoscape once.
  React.useEffect(() => {
    ensureRegistered();
    if (!containerRef.current) return;
    const cy = cytoscape({
      container: containerRef.current,
      wheelSensitivity: 0.2,
      style: [
        {
          selector: "node",
          style: {
            "background-color": "#0b3954",
            "border-color": "#fff",
            "border-width": 2,
            label: "data(label)",
            color: "#0b3954",
            "font-size": 10,
            "text-valign": "bottom",
            "text-halign": "center",
            "text-margin-y": 4,
            "text-background-color": "#fff",
            "text-background-opacity": 0.85,
            "text-background-padding": "2px",
            "text-background-shape": "roundrectangle",
            width: "36px",
            height: "36px",
          },
        },
        {
          selector: "node[kind = 'silo']",
          style: {
            "background-color": "#1e40af",
            label: "data(label)",
            color: "#fff",
            "text-background-color": "#1e40af",
            "text-background-opacity": 1,
            "font-size": 13,
            "font-weight": 700,
            width: "60px",
            height: "60px",
          },
        },
        {
          selector: "node.highlight",
          style: { "border-color": "#16a34a", "border-width": 4 },
        },
        {
          selector: "node.dim",
          style: { opacity: 0.35 },
        },
        {
          selector: "edge",
          style: {
            width: "data(width)",
            "line-color": "data(color)",
            "line-style": "solid",
            "curve-style": "bezier",
            opacity: 0.85,
          },
        },
        {
          selector: "edge[promotion = 'CANDIDATE_LIKELY'], edge[promotion = 'NO'], edge[promotion = 'REDUCED'], edge[promotion = 'EXCLUDED']",
          style: { "line-style": "dashed" },
        },
        {
          selector: "edge.dim",
          style: { opacity: 0.15 },
        },
      ],
    });
    cyRef.current = cy;

    return () => { cy.destroy(); cyRef.current = null; };
  }, []);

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
        elements.push({ group: "nodes" as const, data: { id: ln, label: p.left.column, kind: "column", silo: p.left.silo, asset: p.left.asset, column: p.left.column } });
      }
      if (!nodeMap.has(rn)) {
        nodeMap.set(rn, p.right);
        elements.push({ group: "nodes" as const, data: { id: rn, label: p.right.column, kind: "column", silo: p.right.silo, asset: p.right.asset, column: p.right.column } });
      }
      const style = PROMOTION_STYLE[p.promotion] || PROMOTION_STYLE.NO;
      elements.push({
        group: "edges" as const,
        data: {
          id: `${ln}->${rn}`,
          source: ln,
          target: rn,
          color: style.color,
          width: style.width,
          promotion: p.promotion,
        },
      });
    }

    // Add silo hub nodes.
    for (const s of silos) {
      elements.push({ group: "nodes" as const, data: { id: `silo:${s}`, label: s, kind: "silo", silo: s } });
    }

    cy.elements().remove();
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
  }, [pairs]);

  // Highlight silo filter.
  React.useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.nodes().removeClass("highlight dim");
    cy.edges().removeClass("dim");
    if (!highlightSilo) return;

    cy.nodes(`[silo = "${highlightSilo}"]`).addClass("highlight");
    cy.nodes().not(`[silo = "${highlightSilo}"]`).addClass("dim");
    const nodeIds = new Set(cy.nodes(`[silo = "${highlightSilo}"]`).map((n) => n.id()));
    cy.edges().forEach((e) => {
      if (!(nodeIds.has(e.data("source") as string) && nodeIds.has(e.data("target") as string))) {
        e.addClass("dim");
      }
    });
  }, [highlightSilo, pairs]);

  // Click → select handler.
  React.useEffect(() => {
    const cy = cyRef.current;
    if (!cy || !onSelect) return;
    cy.removeListener("tap");
    cy.on("tap", "node", (evt) => {
      const d = evt.target.data();
      if (d.kind === "silo") return;
      onSelect({ silo: d.silo, asset: d.asset, column: d.column });
    });
    cy.on("tap", (evt) => {
      if (evt.target === cy) onSelect(null);
    });
  }, [onSelect, pairs]);

  return (
    <div className="relative rounded-lg border bg-card overflow-hidden" style={{ height }}>
      <div ref={containerRef} className="cy-container" />
      <div className="absolute top-2 left-2 flex gap-2">
        {Object.entries(PROMOTION_STYLE).map(([k, v]) => (
          <div key={k} className="flex items-center gap-1.5 rounded-md bg-background/90 border px-2 py-1 text-[10px] font-medium">
            <span
              className="inline-block h-2.5 w-3.5 rounded-sm"
              style={{ backgroundColor: v.color, borderTop: v.dash ? `2px dashed ${v.color}` : undefined }}
            />
            {k}
          </div>
        ))}
      </div>
      <div className="absolute bottom-2 right-2 rounded-md bg-background/90 border px-2.5 py-1 text-[10px] font-mono">
        {stats.nodes} nodes · {stats.edges} edges
      </div>
    </div>
  );
});