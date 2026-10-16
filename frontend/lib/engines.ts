/**
 * Engine identity for a silo — the channel the graph was missing.
 *
 * WHAT THIS IS FOR
 * ----------------
 * `/map` draws silos and their tables/columns. Until now the node fill carried
 * no silo attribute at all: two node kinds shared two colours, so the graph
 * could not answer "what is this, technically?". C1 asks the graph to
 * distinguish the **engine** — the thing that decides how a silo is read.
 *
 * THE HONESTY RULE (this is the whole point of the file)
 * --------------------------------------------------------
 * The API does not report an engine. `SiloSummary` has no `engine` field, and
 * neither does `GraphNode`. The only engine-shaped fact the frontend holds is
 * `SiloSummary.uri` — `duckdb:///warehouse.duckdb`, `postgresql://…`,
 * `file://…/customers_es.sqlite`.
 *
 * A URI is evidence, not a declaration. So every engine carries a `source`:
 *
 *   - `declared` — the API said so, in `SiloSummary.engine`. Authoritative.
 *   - `derived`  — read off the URI by the rules below. A **guess**, and the
 *                  legend says so out loud.
 *   - `unknown`  — no URI, no declaration. Rendered as neutral, never guessed.
 *
 * When the server starts emitting `engine`, this file needs no change: the
 * resolver prefers the declared value, the legend drops the caveat on its own,
 * and the colour it was already showing stays correct.
 *
 * WHY A SCALE AND NOT A LOOKUP TABLE OF ENGINE NAMES
 * --------------------------------------------------
 * Engines are **nominal**: duckdb is not "more" than postgres, so a sequential
 * lightness ramp would invent an order that does not exist. The scale is
 * therefore categorical, and every engine gets TWO redundant channels:
 *
 *   1. a hue from the token scale (`--engine-1..N`), and
 *   2. a node **shape**.
 *
 * Redundancy is deliberate. Hue alone fails for colour-blind readers, for
 * greyscale print, and for the fit-to-view zoom where a node is four pixels
 * across. Shape survives all three. And when a project has more engines than
 * the scale has slots, the shape repeats too — so the repeat is never silent:
 * it is reported as a cycle (see `cycle` below) and the legend names it.
 */

import type { SiloSummary } from "./types";

/** Colours in the scale. Six is the point where the hues stop being confusable. */
export const ENGINE_SLOTS = 6;

/**
 * Cytoscape node shapes, one per slot, paired with the hue at the same index.
 *
 * `ellipse` is deliberately absent: the silo hub is an ellipse everywhere in
 * the app, and an engine node must never be mistaken for a silo.
 */
export const ENGINE_SHAPES = [
  "round-rectangle",
  "triangle",
  "diamond",
  "hexagon",
  "star",
  "pentagon",
] as const;

/** Ring style per *cycle*, for when engines outnumber the slots. */
export const CYCLE_BORDER_STYLES = ["solid", "dashed", "dotted", "double"] as const;

export type EngineSource = "declared" | "derived" | "unknown";

export interface EngineRef {
  /** Stable, lowercased identity — the key the scale is assigned from. */
  id: string;
  /** What the legend shows. */
  label: string;
  /** Where this came from. The legend renders this; it is never hidden. */
  source: EngineSource;
  /** 0-based position in the token scale. */
  slot: number;
  /** 0 on the first pass through the scale, 1 after every slot has been used. */
  cycle: number;
  /** CSS custom property carrying this engine's fill for the current theme. */
  token: string;
  /** Cytoscape shape for this engine's nodes. */
  shape: string;
}

export const UNKNOWN_ENGINE: EngineRef = {
  id: "unknown",
  label: "engine not reported",
  source: "unknown",
  slot: 0,
  cycle: 0,
  token: "--neutral",
  shape: ENGINE_SHAPES[0],
};

/**
 * Engine fingerprints, matched on the URI **scheme** first.
 *
 * The scheme list below is the product's own connector list, read off
 * `POST /api/silos` ("Known: [...csv, json, parquet, sqlite, snowflake,
 * bigquery, sqlalchemy+postgresql, mongo, xlsx...]"). Matching the scheme is
 * therefore a read of what the connector actually is, not a guess about a
 * filename — which is why it comes first and why `file+csv` and `csv` land on
 * the same engine.
 */
const SCHEME_ENGINE: Record<string, string> = {
  duckdb: "duckdb",
  postgres: "postgresql",
  postgresql: "postgresql",
  "sqlalchemy+postgresql": "postgresql",
  "postgresql+psycopg2": "postgresql",
  mysql: "mysql",
  "sqlalchemy+mysql": "mysql",
  oracle: "oracle",
  "sqlalchemy+oracle": "oracle",
  mssql: "mssql",
  "sqlalchemy+mssql": "mssql",
  mongo: "mongodb",
  mongodb: "mongodb",
  sqlite: "sqlite",
  csv: "csv",
  "file+csv": "csv",
  tsv: "csv",
  "file+tsv": "csv",
  json: "json",
  "file+json": "json",
  jsonl: "json",
  ndjson: "json",
  "jsonl+file": "json",
  parquet: "parquet",
  pq: "parquet",
  "file+parquet": "parquet",
  xlsx: "excel",
  excel: "excel",
  "file+xlsx": "excel",
  "xlsx+file": "excel",
  snowflake: "snowflake",
  bigquery: "bigquery",
  databricks: "databricks",
};

/** Second pass, for a bare path with no scheme. Still a guess. */
const EXTENSION_ENGINE: Array<{ engine: string; test: RegExp }> = [
  { engine: "duckdb", test: /\.(duckdb|ddb)$/i },
  { engine: "sqlite", test: /\.(sqlite|sqlite3|db)$/i },
  { engine: "parquet", test: /\.(parquet|pq)$/i },
  { engine: "csv", test: /\.(csv|tsv)$/i },
  { engine: "json", test: /\.(json|jsonl|ndjson)$/i },
  { engine: "excel", test: /\.xlsx?$/i },
];

/**
 * Read an engine off a URI. Returns `null` — never a guess — when nothing
 * matches, so the caller can render "not reported" instead of inventing one.
 */
export function engineFromUri(uri: string | undefined): string | null {
  if (!uri) return null;
  const u = uri.trim();
  if (!u) return null;

  const colon = u.indexOf(":");
  if (colon > 0) {
    const scheme = u.slice(0, colon).toLowerCase();
    const byScheme = SCHEME_ENGINE[scheme];
    if (byScheme) return byScheme;
  }

  for (const rule of EXTENSION_ENGINE) {
    if (rule.test.test(u)) return rule.engine;
  }
  return null;
}

/**
 * Assign every distinct engine a permanent slot.
 *
 * Ordering is by engine id, not by silo order, so a silo keeps the same colour
 * between renders and between sessions even when the silo list changes.
 */
function assignSlots(engines: EngineRef[]): void {
  const sorted = [...engines].sort((a, b) => a.id.localeCompare(b.id));
  sorted.forEach((engine, index) => {
    const slot = index % ENGINE_SLOTS;
    const cycle = Math.floor(index / ENGINE_SLOTS);
    engine.slot = slot;
    engine.cycle = cycle;
    engine.token = cycle === 0 ? `--engine-${slot + 1}` : "--neutral";
    engine.shape = ENGINE_SHAPES[slot];
  });
}

/**
 * Build the silo → engine map for a page.
 *
 * `summaries` may be empty or absent (the silos route failed, or a caller just
 * does not pass it): every silo then resolves to `unknown`, which is honest and
 * renders neutral. It never throws and never blocks the graph.
 */
export function buildEngineMap(summaries: readonly SiloSummary[]): Map<string, EngineRef> {
  const byName = new Map<string, EngineRef>();

  for (const s of summaries) {
    // The contract field, once the server emits it. Optional, so a server that
    // has not shipped it changes nothing here.
    const declared = (s as { engine?: string }).engine?.trim();
    const fromUri = engineFromUri(s.uri);

    let ref: EngineRef;
    if (declared) {
      ref = { id: declared.toLowerCase(), label: declared, source: "declared", slot: 0, cycle: 0, token: "", shape: "" };
    } else if (fromUri) {
      ref = { id: fromUri, label: fromUri, source: "derived", slot: 0, cycle: 0, token: "", shape: "" };
    } else {
      ref = { ...UNKNOWN_ENGINE };
    }
    byName.set(s.name, ref);
  }

  const distinct = new Map<string, EngineRef>();
  for (const ref of byName.values()) {
    if (!distinct.has(ref.id)) distinct.set(ref.id, { ...ref });
  }
  assignSlots([...distinct.values()]);

  // Re-point every silo at its assigned object so a cycle is shared.
  const final = new Map<string, EngineRef>();
  for (const [name, ref] of byName) {
    final.set(name, distinct.get(ref.id) ?? ref);
  }
  return final;
}

/** The engine for a silo name, or `unknown` when the silo is not in the map. */
export function engineFor(map: Map<string, EngineRef>, silo: string | undefined): EngineRef {
  if (!silo) return UNKNOWN_ENGINE;
  return map.get(silo) ?? UNKNOWN_ENGINE;
}

/**
 * Overlay engines the **server** declared on top of the derived map.
 *
 * `GET /api/graph` reports an engine per node even when `/api/silos` does not
 * report one per silo. Taking the declared value in preference to the derived
 * one is what keeps the two graph levels from disagreeing on the same screen:
 * the table level would otherwise say `sqlite` while the column level said
 * "read off the URI".
 *
 * Re-runs the slot assignment afterwards, because a declared name can sort
 * before a derived one and a silo that changed identity must not keep the slot
 * it had under its old name.
 */
export function withDeclaredEngines(
  map: Map<string, EngineRef>,
  declared: ReadonlyArray<{ silo: string; engine?: string }>,
): Map<string, EngineRef> {
  let changed = false;
  const next = new Map(map);
  for (const d of declared) {
    const name = d.engine?.trim();
    if (!d.silo || !name) continue;
    const current = next.get(d.silo);
    if (current && current.id === name.toLowerCase() && current.source === "declared") continue;
    next.set(d.silo, {
      id: name.toLowerCase(),
      label: name,
      source: "declared",
      slot: 0,
      cycle: 0,
      token: "",
      shape: "",
    });
    changed = true;
  }
  if (!changed) return map;

  const distinct = new Map<string, EngineRef>();
  for (const ref of next.values()) {
    if (!distinct.has(ref.id)) distinct.set(ref.id, { ...ref });
  }
  assignSlots([...distinct.values()]);
  for (const [name, ref] of next) {
    next.set(name, distinct.get(ref.id) ?? ref);
  }
  return next;
}

/**
 * Every engine actually present on screen, in scale order.
 *
 * Drives the legend, so the legend can never list an engine the graph is not
 * drawing — and can name a cycle when the scale wrapped.
 */
export function enginesInUse(map: Map<string, EngineRef>): EngineRef[] {
  const unique = new Map<string, EngineRef>();
  for (const ref of map.values()) unique.set(ref.id, ref);
  return [...unique.values()].sort((a, b) => a.slot - b.slot || a.cycle - b.cycle || a.id.localeCompare(b.id));
}

/** True when nothing on screen carries a declared engine. */
export function allDerived(map: Map<string, EngineRef>): boolean {
  const used = enginesInUse(map);
  return used.length > 0 && used.every((e) => e.source !== "declared");
}