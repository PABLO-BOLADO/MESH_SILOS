"use client";

/**
 * The graph legend: what the colour, the stroke and the ring each mean.
 *
 * Until now `/map` shipped one legend and it only covered edges. A reader who
 * landed on the graph had no way to know what a node fill meant, because the
 * fill meant nothing: every column node was the same teal. This component is
 * the answer to "read it without reading the code", and it is shared by both
 * levels so the two cannot drift apart.
 *
 * THE COLOUR AND THE SWATCH COME FROM THE SAME PLACE
 * ---------------------------------------------------
 * Every swatch is filled with the exact hex the canvas painted, read through
 * the same `resolveTokens()` cache the graph uses. If a token changes, the
 * legend changes in the same frame. There is no second palette to keep in sync
 * and no chance of the key describing a colour the graph stopped using.
 *
 * The swatch also draws the engine's **shape**, because that is the channel a
 * colour-blind reader, a greyscale print and a four-pixel node all still carry.
 */

import * as React from "react";

import type { EngineRef } from "@/lib/engines";
import type { Promotion } from "@/lib/types";

/** One line of the stroke legend: the verdict plus what it actually means. */
export const PROMOTION_GLOSS: Record<Promotion, string> = {
  MATCH: "promoted as the same identifier",
  CANDIDATE_LIKELY: "likely the same, not promoted",
  NO: "not a match",
  REDUCED: "matched on thinner evidence",
  EXCLUDED: "ruled out",
};

/** Stroke shape per verdict, mirroring `PROMOTION_STYLE` in the graph. */
export const PROMOTION_DASH: Record<Promotion, number[] | undefined> = {
  MATCH: undefined,
  CANDIDATE_LIKELY: [4, 3],
  NO: [1, 4],
  REDUCED: [2, 2],
  EXCLUDED: [6, 3],
};

const SHAPE_PATHS: Record<string, string> = {
  "round-rectangle": "M4 6h16a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2z",
  triangle: "M12 4l8.5 16h-17z",
  diamond: "M12 3l9 9-9 9-9-9z",
  hexagon: "M12 3l7.8 4.5v9L12 21l-7.8-4.5v-9z",
  star: "M12 3l2.6 5.6 6.1.8-4.5 4.2 1.2 6-5.4-3-5.4 3 1.2-6L3.3 9.4l6.1-.8z",
  pentagon: "M12 3.5l8 5.8-3 9.4H7l-3-9.4z",
};

function ShapeSwatch({ shape, fill }: { shape: string; fill: string }) {
  return (
    <svg
      aria-hidden
      viewBox="0 0 24 24"
      className="h-3.5 w-3.5 shrink-0"
      style={{ color: fill }}
    >
      <path d={SHAPE_PATHS[shape] ?? SHAPE_PATHS["round-rectangle"]} fill="currentColor" />
    </svg>
  );
}

function DashSwatch({ color, dash }: { color: string; dash: number[] | undefined }) {
  return (
    <span
      aria-hidden
      className="inline-block h-0 w-5 shrink-0 border-t-2"
      style={{
        borderTopColor: color,
        borderTopStyle: dash ? "dashed" : "solid",
        // A 1px dash renders as a dotted line, which would collapse NO and
        // REDUCED into the same mark. Scale the pattern so both stay legible.
        borderTopWidth: dash ? 2 : 2,
      }}
    />
  );
}

export interface GraphLegendProps {
  engines: EngineRef[];
  /** Token name to resolved hex, from `useResolvedTokens`. */
  colors: Record<string, string | null>;
  /** Promotion tokens to resolved hex. */
  edgeColors: Record<string, string | null>;
  /** Number of bridge tables in the graph right now. */
  bridges: number;
  /** Which level the legend sits on. */
  view: "columns" | "tables";
  /** Rendered as a compact overlay on the canvas, or as a panel below it. */
  variant: "overlay" | "panel";
}

export function GraphLegend({
  engines,
  colors,
  edgeColors,
  bridges,
  view,
  variant,
}: GraphLegendProps) {
  const anyDerived = engines.length > 0 && engines.every((e) => e.source === "derived");
  const wrapped = engines.some((e) => e.cycle > 0);

  const overlay = variant === "overlay";

  return (
    <section
      aria-label="How to read this graph"
      className={
        overlay
          ? "absolute left-2 top-2 z-10 max-w-[min(22rem,calc(100%-1rem))] rounded-md border border-hairline bg-background/95 p-2 backdrop-blur-sm"
          : "rounded-lg border border-hairline bg-surface-1 p-3"
      }
    >
      <div className="space-y-2.5">
        {/* Colour = engine. */}
        <div>
          <p className="t-label mb-1 text-muted-foreground">Node colour and shape: the engine</p>
          {engines.length === 0 ? (
            <p className="t-meta text-muted-foreground">
              No engine reported for this graph, so every node reads as unknown.
            </p>
          ) : (
            <ul className="flex flex-wrap gap-x-3 gap-y-1">
              {engines.map((e) => (
                <li key={e.id} className="flex items-center gap-1.5">
                  <ShapeSwatch shape={e.shape} fill={colors[e.token] ?? "var(--neutral)"} />
                  <span className="t-mono text-[10px]">{e.label}</span>
                  {e.cycle > 0 && (
                    <span className="t-mono text-[10px] text-attention-ink">
                      +{e.cycle} cycle
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
          <p className="t-meta mt-1 text-muted-foreground">
            The large round node is a silo. A thin line links a silo to the
            columns it holds, and says nothing about evidence.
          </p>
          {anyDerived && (
            <p className="t-meta mt-1 text-attention-ink">
              The API does not report an engine, so these names are read off each
              silo&apos;s URI. Treat them as a hint until the server reports them
              itself.
            </p>
          )}
          {wrapped && (
            <p className="t-meta mt-1 text-attention-ink">
              More engines than the scale has colours, so the colour repeats.
              The shape repeats with it, which is why the count is written here.
            </p>
          )}
        </div>

        {/* Stroke = verdict. */}
        <div>
          <p className="t-label mb-1 text-muted-foreground">Edge stroke: the verdict</p>
          <ul className="space-y-0.5">
            {(Object.keys(PROMOTION_GLOSS) as Promotion[]).map((p) => (
              <li key={p} className="flex items-center gap-1.5">
                <DashSwatch color={edgeColors[p] ?? "var(--neutral)"} dash={PROMOTION_DASH[p]} />
                <span className="t-mono text-[10px]">{p}</span>
                <span className="t-meta text-muted-foreground">{PROMOTION_GLOSS[p]}</span>
              </li>
            ))}
          </ul>
          <p className="t-meta mt-1 text-muted-foreground">
            Stroke width follows the verdict too. A thick line means promoted, not
            more confident. Scores are on the Crosswalk, where they can be
            compared side by side.
          </p>
        </div>

        {/* Ring = bridge. */}
        {view === "tables" && (
          <div>
            <p className="t-label mb-1 text-muted-foreground">Heavy ring: a bridge</p>
            <p className="t-meta text-muted-foreground">
              A bridge is a table reaching two or more silos other than its own.
              It is the table a multi-source join is usually built on, and there{" "}
              {bridges === 1 ? "is" : "are"} {bridges} of {bridges === 1 ? "it" : "them"} in
              this graph.
            </p>
          </div>
        )}
      </div>
    </section>
  );
}