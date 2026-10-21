/**
 * How a database is **named on screen**.
 *
 * The rule, in one sentence: **the cluster shows the name the operator gave
 * it, and the engine only where the name does not already say it.**
 *
 * Why the name is not prettified
 * ------------------------------
 * A silo called `src_csv` looks like a machine identifier, and the temptation
 * is to show "Source CSV" instead. That would be a lie about the product: the
 * operator chose `src_csv`, the API answers to `src_csv`, the filter filters by
 * `src_csv`, and a renamed cluster is a name that exists nowhere else. A
 * display name that cannot be searched for is a name that cannot be used. So
 * the name is shown **as it is**, and the interface around it is what carries
 * the polish.
 *
 * Why the engine is dropped from the canvas label
 * ------------------------------------------------
 * The engine is already on the canvas, twice: the cluster's **hue** and its
 * **shape** (`lib/engines.ts`). Repeating it in words on the same node uses a
 * channel to say something two other channels already say, and it squeezes out
 * the one fact the label does add — how many tables are in there. The engine is
 * still written down where a reader looks for detail: the panel, the tooltip
 * and the accessible name.
 *
 * Why a long name is truncated
 * ----------------------------
 * A name that does not fit is cut with an ellipsis, and the **whole** name is
 * kept in three places that a reader can reach: the `title` attribute (hover),
 * the `aria-label` (a screen reader) and the panel. A name cut off with no way
 * to see the rest is a name that does not exist.
 */

/** The longest cluster label drawn on the canvas, in characters. */
import type { Translate } from "./i18n";

export const LABEL_MAX = 18;

export interface ClusterName {
  /** The name, exactly as registered. Never rewritten. */
  name: string;
  /** The engine label, as the interface spells it. */
  engine: string;
  /** How many tables the database holds. */
  tables: number;
  /** What the canvas draws under the cluster. */
  label: string;
  /**
   * The second level, for the panel: the engine and the table count, or only
   * the count when the name already says the engine.
   */
  subtitle: string;
  /** The full name, for a tooltip, an accessible name or the panel. */
  full: string;
  /** Whether the name was cut to fit. */
  truncated: boolean;
}

/**
 * Whether the name already says the engine.
 *
 * `src_csv` says `csv`. `src_extra` does not. The comparison ignores case and
 * the separators a name may use (`_`, `-`, `.`, space), because the only
 * question is whether a reader would learn anything new from the word.
 */
export function nameSaysEngine(name: string, engine: string): boolean {
  const flat = (s: string) => s.toLowerCase().replace(/[_\-. ]/g, "");
  return flat(name).includes(flat(engine));
}

/** Cut a name to the length the canvas can draw, at a word boundary if it can. */
export function truncateLabel(name: string, max: number = LABEL_MAX): { text: string; truncated: boolean } {
  if (name.length <= max) return { text: name, truncated: false };
  const head = name.slice(0, max);
  const cut = head.lastIndexOf("_");
  const text = cut > max / 2 ? head.slice(0, cut) : head;
  return { text: `${text.trimEnd()}…`, truncated: true };
}

/**
 * The name of one database, as the interface shows it.
 *
 * `tableCount` is the number of tables the API reports for that silo.
 *
 * The translator is **required**, not optional: the count of tables is
 * prose ("3 tables"), and prose that cannot be translated is prose that will
 * be read in the wrong language by whoever switched it.
 */
export function clusterName(
  name: string,
  engineLabel: string,
  tableCount: number,
  t: Translate,
): ClusterName {
  const cut = truncateLabel(name);
  const tables = t(tableCount === 1 ? "app.naming.table" : "app.naming.tables", {
    count: tableCount,
  });
  const redundant = nameSaysEngine(name, engineLabel);
  return {
    name,
    engine: engineLabel,
    tables: tableCount,
    /**
     * The canvas label. The engine is not in it: it is on the node as hue and
     * shape, and this line has room for the name and the count, which are the
     * two facts the shape cannot carry.
     */
    label: `${cut.text} · ${tables}`,
    /**
     * The panel's second level. The engine is written down here **unless the
     * name already says it**: `src_csv` plus "CSV" is the same fact twice.
     */
    subtitle: redundant ? tables : `${engineLabel} · ${tables}`,
    /** The whole truth, in one line, for a tooltip or an accessible name. */
    full: `${name}, ${engineLabel}, ${tables}`,
    truncated: cut.truncated,
  };
}
