"use client";

/**
 * How to read the silo map: the key, and the same data as a table.
 *
 * Both live **outside the canvas**. The key is a `<details>`, closed by default,
 * because at the database level it is two edge classes and an engine. Opening
 * it must not cost the map any pixels, which is why it is not an overlay: an
 * overlay is a rectangle drawn on top of the thing it describes, and the reader
 * has to guess which nodes it is hiding.
 *
 * The table is not a fallback. It is the same projection the canvas draws, and
 * it is what a screen reader, a print-out and a reader who wants to compare two
 * numbers actually use.
 */

import * as React from "react";

import { Badge } from "@/components/ui/badge";
import type { DbLink, MapLevel } from "@/components/silo-map";
import type { EngineRef } from "@/lib/engines";
import { engineFor } from "@/lib/engines";
import { useResolvedTokens } from "@/lib/token-colors";
import type { GraphNode } from "@/lib/types";

const TOKENS = [
  "--match",
  "--candidate",
  "--border",
  "--attention",
  "--muted-foreground",
  ...Array.from({ length: 6 }, (_, i) => `--engine-${i + 1}`),
] as const;

export interface SiloMapKeyProps {
  level: MapLevel;
  engines: Map<string, EngineRef>;
  colors: Record<string, string | null>;
  links: DbLink[];
  /** Open by default only where the level cannot be read without it. */
  defaultOpen?: boolean;
}

/** A short dash, drawn with the colour the canvas used for that class. */
function Stroke({ color, dashed }: { color: string; dashed: boolean }) {
  return (
    <span
      aria-hidden
      className="inline-block h-0 w-6 shrink-0 border-t-2"
      style={{ borderTopColor: color, borderTopStyle: dashed ? "dashed" : "solid" }}
    />
  );
}

export function SiloMapKey({ level, engines, colors, links, defaultOpen }: SiloMapKeyProps) {
  const direct = links.filter((l) => l.edgeClass === "direct");
  const via = links.filter((l) => l.edgeClass === "via-bridge");
  const anyDerived = useDerived(engines);

  return (
    <details open={defaultOpen} className="rounded-lg border border-hairline bg-surface-1">
      <summary className="cursor-pointer px-3 py-2 text-sm font-semibold">
        How to read this map
        <span className="ml-2 font-normal text-muted-foreground">
          {direct.length} direct · {via.length} through a bridge
        </span>
      </summary>
      <div className="space-y-3 border-t border-hairline px-3 py-2.5">
        <div>
          <p className="t-label mb-1 text-muted-foreground">A line between two databases</p>
          <ul className="space-y-1">
            <li className="flex flex-wrap items-baseline gap-x-2 text-xs">
              <Stroke color={colors["--match"] ?? "var(--match)"} dashed={false} />
              <span className="t-mono text-[10px]">DIRECT</span>
              <span className="t-meta text-muted-foreground">
                The two databases share an identifier on their own. No table
                stands in between.
              </span>
            </li>
            <li className="flex flex-wrap items-baseline gap-x-2 text-xs">
              <Stroke color={colors["--candidate"] ?? "var(--candidate)"} dashed />
              <span className="t-mono text-[10px]">VIA A BRIDGE</span>
              <span className="t-meta text-muted-foreground">
                They share nothing directly. One table reaches into both, and
                that table is the translation.
              </span>
            </li>
            <li className="flex flex-wrap items-baseline gap-x-2 text-xs">
              <Stroke color={colors["--muted-foreground"] ?? "var(--muted-foreground)"} dashed={false} />
              <span className="t-mono text-[10px]">OWNS</span>
              <span className="t-meta text-muted-foreground">
                The table is in this database. This is the line that leaves it.
              </span>
            </li>
          </ul>
          <p className="t-meta mt-1 text-muted-foreground">
            The word on a line is the identifier that carries it. A thicker line
            means more table links behind it, not a higher score.
          </p>
        </div>

        <div>
          <p className="t-label mb-1 text-muted-foreground">A shape</p>
          <ul className="space-y-1">
            <li className="flex flex-wrap items-baseline gap-x-2 text-xs">
              <svg aria-hidden width="14" height="14" viewBox="0 0 14 14" className="shrink-0">
                <rect
                  x="1.5"
                  y="1.5"
                  width="11"
                  height="11"
                  rx="2"
                  fill="var(--surface-1)"
                  stroke="var(--attention)"
                  strokeWidth="2.5"
                />
              </svg>
              <span className="t-mono text-[10px]">DIAMOND</span>
              <span className="t-meta text-muted-foreground">
                A bridge table: the translation between two databases. Click it
                to open the database that holds it.
              </span>
            </li>
          </ul>
          <p className="t-label mt-2 mb-1 text-muted-foreground">A database</p>
          <ul className="flex flex-wrap gap-x-3 gap-y-1">
            {[...new Map([...engines.values()].map((e) => [e.id, e])).values()]
              .sort((a, b) => a.slot - b.slot || a.id.localeCompare(b.id))
              .map((e) => (
                <li key={e.id} className="t-mono text-[10px]" style={{ color: colors[e.token] ?? undefined }}>
                  {e.label}
                </li>
              ))}
          </ul>
          {anyDerived && (
            <p className="t-meta mt-1 text-attention-ink">
              These engine names are read off each silo&apos;s URI, because the API
              does not report them. Treat them as a hint.
            </p>
          )}
        </div>

        {level === "table" && (
          <div>
            <p className="t-label mb-1 text-muted-foreground">A table</p>
            <p className="t-meta text-muted-foreground">
              A ring in amber marks a bridge: a table reaching two or more
              databases other than its own.
            </p>
          </div>
        )}

        <div>
          <p className="t-label mb-1 text-muted-foreground">Getting around</p>
          <p className="t-meta text-muted-foreground">
            Arrow keys move, Enter opens, Escape goes back one level.
          </p>
        </div>
      </div>
    </details>
  );
}

function useDerived(map: Map<string, EngineRef>): boolean {
  const used = [...new Map([...map.values()].map((e) => [e.id, e])).values()];
  return used.length > 0 && used.every((e) => e.source !== "declared");
}

export interface SiloMapAltProps {
  level: MapLevel;
  links: DbLink[];
  nodes: GraphNode[];
  engines: Map<string, EngineRef>;
  siloCount: number;
}

/** The canvas, as a table. Same numbers, reachable without a pointer. */
export function SiloMapAlt({ level, links, nodes, engines, siloCount }: SiloMapAltProps) {
  const colors = useResolvedTokens(TOKENS);

  if (level === "db") {
    /**
     * One row per **route**, not per pair. A pair can be joined by more than
     * one table, and the table is the whole point of the row, so a row that
     * said "through clientes.csv, puente" would be a list pretending to be a
     * path.
     */
    const routes = links.flatMap(
      (l): { a: string; b: string; direct: boolean; table: string | null; concept: string; links: number }[] =>
        l.edgeClass === "direct"
          ? [
              {
                a: l.a,
                b: l.b,
                direct: true,
                table: null,
                concept: l.concepts.join(", "),
                links: l.links,
              },
            ]
          : l.paths.map((p) => ({
              a: l.a,
              b: l.b,
              direct: false,
              table: p.table,
              concept: p.conceptIn,
              links: l.links,
            })),
    );

    return (
      <details className="rounded-lg border border-hairline bg-surface-1">
        <summary className="cursor-pointer px-3 py-2 text-sm font-semibold">
          Text alternative ({siloCount} databases, {routes.length} routes)
        </summary>
        <div className="max-h-72 overflow-auto border-t border-hairline">
          <table className="w-full text-left">
            <caption className="sr-only">
              Every route between two databases, whether it is direct or goes
              through a bridge table, and the identifier that carries it.
            </caption>
            <thead className="sticky top-0">
              <tr>
                <th scope="col" className="th-dense">From</th>
                <th scope="col" className="th-dense">To</th>
                <th scope="col" className="th-dense">How</th>
                <th scope="col" className="th-dense">Shared key</th>
                <th scope="col" className="th-dense">Links</th>
              </tr>
            </thead>
            <tbody>
              {routes.length === 0 ? (
                <tr>
                  <td colSpan={5} className="t-meta px-2 py-2 text-muted-foreground">
                    No database connects to another yet.
                  </td>
                </tr>
              ) : (
                routes.map((r) => (
                  <tr key={`${r.a}-${r.b}-${r.table ?? "direct"}`}>
                    <td className="t-mono px-2 py-1">
                      {r.a}
                      <span className="block text-[10px] text-muted-foreground">
                        {engineFor(engines, r.a).label}
                      </span>
                    </td>
                    <td className="t-mono px-2 py-1">
                      {r.b}
                      <span className="block text-[10px] text-muted-foreground">
                        {engineFor(engines, r.b).label}
                      </span>
                    </td>
                    <td className="px-2 py-1">
                      <span className="flex items-center gap-1.5">
                        <Stroke
                          color={
                            r.direct
                              ? colors["--match"] ?? "var(--match)"
                              : colors["--candidate"] ?? "var(--candidate)"
                          }
                          dashed={!r.direct}
                        />
                        <span className="t-mono text-[10px]">
                          {r.direct ? "DIRECT" : "VIA A BRIDGE"}
                        </span>
                      </span>
                      {r.table && (
                        <span className="t-mono block text-[10px] text-muted-foreground">
                          through {r.table}
                        </span>
                      )}
                    </td>
                    <td className="t-mono px-2 py-1 text-xs">{r.concept}</td>
                    <td className="t-mono px-2 py-1">{r.links}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </details>
    );
  }

  const bridges = nodes.filter((n) => n.is_bridge);
  return (
    <details className="rounded-lg border border-hairline bg-surface-1">
      <summary className="cursor-pointer px-3 py-2 text-sm font-semibold">
        Text alternative ({nodes.length} tables, {bridges.length} bridges)
      </summary>
      <div className="max-h-72 overflow-auto border-t border-hairline">
        <table className="w-full text-left">
          <caption className="sr-only">
            Every table in this database, whether it bridges to another, and
            which databases it reaches.
          </caption>
          <thead className="sticky top-0">
            <tr>
              <th scope="col" className="th-dense">Table</th>
              <th scope="col" className="th-dense">Keys</th>
              <th scope="col" className="th-dense">Reaches</th>
              <th scope="col" className="th-dense">Rows</th>
            </tr>
          </thead>
          <tbody>
            {nodes.map((n) => (
              <tr key={n.id}>
                <td className="t-mono px-2 py-1">
                  {n.asset}
                  {n.is_bridge && (
                    <Badge size="sm" variant="attention" className="ml-1.5">
                      bridge
                    </Badge>
                  )}
                </td>
                <td className="t-mono px-2 py-1 text-xs">{n.concepts.join(", ")}</td>
                <td className="t-mono px-2 py-1 text-xs">
                  {n.silos_reached.filter((s) => s !== n.silo).join(", ") || "none"}
                </td>
                <td className="t-mono px-2 py-1">
                  {n.row_count < 0 ? "not reported" : n.row_count.toLocaleString()}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}