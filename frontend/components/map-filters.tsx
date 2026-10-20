"use client";

/**
 * The filters of the map, and the state they are in.
 *
 * A filter that a reader cannot see is a filter they cannot undo, and two
 * filters that overwrite each other are one filter with a confusing name. So
 * the three of them — **engine**, **database**, **class** — are ANDed
 * together, and the row says so in words: "filtering: engine=sqlite · 2
 * databases · 3 routes", with one gesture that clears all of them.
 *
 * The state line is not a label, it is a **measurement**: the counts next to
 * it are the counts of what is on screen, computed from the same rows the
 * table shows, so the number a reader reads and the number the table has can
 * never disagree.
 */

import * as React from "react";

import { Filter, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

import type { EngineRef } from "@/lib/engines";

export const ALL = "__all__";

export interface MapFilters {
  /** The engine, or `ALL`. */
  engine: string;
  /** The database, or `null` for every one. */
  silo: string | null;
  /** The class of route: both, direct, or through a bridge. */
  class: "all" | "direct" | "via-bridge";
  /** A free text over the rows of the table. */
  search: string;
}

export const EMPTY_FILTERS: MapFilters = {
  engine: ALL,
  silo: null,
  class: "all",
  search: "",
};

/** Whether anything at all is filtered. */
export function filtersActive(f: MapFilters): boolean {
  return f.engine !== ALL || f.silo !== null || f.class !== "all" || f.search.trim() !== "";
}

export interface MapFilterBarProps {
  filters: MapFilters;
  onChange: (next: MapFilters) => void;
  engines: EngineRef[];
  /** The databases on screen, after the engine filter. */
  silos: string[];
  /** What the filter leaves on screen. */
  databases: number;
  /** What the filter leaves in the table. */
  rows: number;
  /** What the table is called at this level. */
  rowsNoun: string;
}

/**
 * The bar.
 *
 * The state is a sentence, not a set of chips with an X on each: "filtering:
 * engine=sqlite · 2 databases · 3 routes" reads as one fact, and a reader
 * scanning the screen learns the state in one go. "Clear" removes all of it
 * in one gesture, because a filter that takes three gestures to undo is a
 * filter people stop using.
 */
export function MapFilterBar({
  filters,
  onChange,
  engines,
  silos,
  databases,
  rows,
  rowsNoun,
}: MapFilterBarProps) {
  const active = filtersActive(filters);
  const set = (patch: Partial<MapFilters>) => onChange({ ...filters, ...patch });

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="t-label flex items-center gap-1.5 text-muted-foreground">
          <Filter aria-hidden className="h-3.5 w-3.5" />
          Filter
        </span>

        <Select
          value={filters.engine}
          onValueChange={(v) => set({ engine: v })}
        >
          <SelectTrigger className="w-[10.5rem]" aria-label="Filter by engine">
            <SelectValue placeholder="All engines" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All engines</SelectItem>
            {engines.map((e) => (
              <SelectItem key={e.id} value={e.id} className="t-mono">
                {e.label}
                {e.source !== "declared" ? " (derived)" : ""}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select
          value={filters.silo ?? ALL}
          onValueChange={(v) => set({ silo: v === ALL ? null : v })}
        >
          <SelectTrigger className="w-[10.5rem]" aria-label="Filter by database">
            <SelectValue placeholder="All databases" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All databases</SelectItem>
            {silos.map((s) => (
              <SelectItem key={s} value={s} className="t-mono">
                {s}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select
          value={filters.class}
          onValueChange={(v) => set({ class: v as MapFilters["class"] })}
        >
          <SelectTrigger className="w-[11.5rem]" aria-label="Filter by class of connection">
            <SelectValue placeholder="Any connection" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Any connection</SelectItem>
            <SelectItem value="direct">Direct only</SelectItem>
            <SelectItem value="via-bridge">Through a bridge only</SelectItem>
          </SelectContent>
        </Select>

        <Input
          value={filters.search}
          onChange={(e) => set({ search: e.target.value })}
          placeholder="Search the rows below"
          aria-label="Search the rows in the table"
          type="search"
          className="w-[14rem]"
        />

        {active && (
          <Button variant="ghost" size="sm" onClick={() => onChange(EMPTY_FILTERS)}>
            <X aria-hidden className="h-3.5 w-3.5" />
            Clear filters
          </Button>
        )}
      </div>

      <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        {active ? (
          <>
            <span className="text-muted-foreground">Filtering:</span>
            {filters.engine !== ALL && (
              <Badge size="sm" variant="neutral">
                engine={engines.find((e) => e.id === filters.engine)?.label ?? filters.engine}
              </Badge>
            )}
            {filters.silo && (
              <Badge size="sm" variant="neutral">
                database={filters.silo}
              </Badge>
            )}
            {filters.class !== "all" && (
              <Badge size="sm" variant="neutral">
                class={filters.class === "direct" ? "direct" : "via a bridge"}
              </Badge>
            )}
            {filters.search.trim() !== "" && (
              <Badge size="sm" variant="neutral">
                text={filters.search.trim()}
              </Badge>
            )}
            <span className="t-mono text-muted-foreground">
              {databases} {databases === 1 ? "database" : "databases"} · {rows}{" "}
              {rowsNoun}
            </span>
          </>
        ) : (
          <span className="t-mono text-muted-foreground">
            {databases} {databases === 1 ? "database" : "databases"} · {rows} {rowsNoun}
          </span>
        )}
      </p>
    </div>
  );
}
