"use client";

/**
 * How to read the silo map: the key.
 *
 * It lives **outside the canvas**, and it is a `<details>`, closed by default,
 * because at the database level it is two edge classes and an engine. Opening
 * it must not cost the map any pixels, which is why it is not an overlay: an
 * overlay is a rectangle drawn on top of the thing it describes, and the
 * reader has to guess which nodes it is hiding.
 *
 * The **table** that used to live in this file is not here any more: it is
 * now the grid under the canvas, always open and sortable, built by the map
 * page from the same payload the canvas is built from. One table, one truth.
 */

import * as React from "react";

import type { DbLink, MapLevel } from "@/components/silo-map";
import type { EngineRef } from "@/lib/engines";
import { useI18n } from "@/lib/i18n";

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
  const { t } = useI18n();

  return (
    <details open={defaultOpen} className="rounded-lg border border-hairline bg-surface-1">
      <summary className="cursor-pointer px-3 py-2 text-sm font-semibold">
        {t("app.legend.howToRead")}
        <span className="ml-2 font-normal text-muted-foreground">
          {t("app.route.counts", { direct: direct.length, via: via.length })}
        </span>
      </summary>
      <div className="space-y-3 border-t border-hairline px-3 py-2.5">
        <div>
          <p className="t-label mb-1 text-muted-foreground">A line between two databases</p>
          <ul className="space-y-1">
            <li className="flex flex-wrap items-baseline gap-x-2 text-xs">
              <Stroke color={colors["--match"] ?? "var(--match)"} dashed={false} />
              <span className="t-mono text-[10px]">{t("app.legend.direct")}</span>
              <span className="t-meta text-muted-foreground">
                The two databases share an identifier on their own. No table
                stands in between.
              </span>
            </li>
            <li className="flex flex-wrap items-baseline gap-x-2 text-xs">
              <Stroke color={colors["--candidate"] ?? "var(--candidate)"} dashed />
              <span className="t-mono text-[10px]">{t("app.legend.bridge")}</span>
              <span className="t-meta text-muted-foreground">
                They share nothing directly. One table reaches into both, and
                that table is the translation.
              </span>
            </li>
            <li className="flex flex-wrap items-baseline gap-x-2 text-xs">
              <Stroke color={colors["--muted-foreground"] ?? "var(--muted-foreground)"} dashed={false} />
              <span className="t-mono text-[10px]">{t("app.legend.owns")}</span>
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
              <span className="t-mono text-[10px]">{t("app.legend.diamond")}</span>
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


/**
 * The canvas, as a table. Same numbers, reachable without a pointer.
 *
 * **This used to be a collapsed `<details>` under the map, and it is not
 * anymore.** A text alternative is a *fallback* for a reader who cannot use
 * the canvas — a screen reader, a print-out. This one is not a fallback: it is
 * the grid a steward works in, sortable and searchable, and it is the thing
 * that has to sit beside the canvas. A second copy of the same rows,
 * collapsed under the first, would be two sources of truth about the same
 * data, and this product does not keep two of anything.
 *
 * The table now lives in `map-table.tsx`, and the map page builds its rows
 * from the same payload the canvas is built from.
 */
export const TEXT_ALTERNATIVE_NOTE =
  "The same data is in the table below, which can be sorted and searched.";
