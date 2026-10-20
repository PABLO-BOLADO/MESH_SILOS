"use client";

/**
 * The table beside the canvas: **the rows you are looking at**, in a form you
 * can sort and search.
 *
 * The map answers one question — which databases connect to which, and how —
 * and then stops. That is the whole diagnostic of this screen: a picture
 * answers a question and leaves you with nothing to inspect. Power BI works
 * because the canvas has a table next to it, with fields, filters and a detail
 * view, and a steward can sort, narrow and take the numbers away.
 *
 * So the table is **always there**, not a `<details>` the reader has to
 * discover: at the database level it is the routes, at the table level the
 * tables, at the column level the columns and their evidence. One shape, three
 * projections, and the shape is the same every time so that the reader learns
 * it once.
 *
 * The sorting and the searching live here, in the table, because that is what
 * they are for: the table is a different projection of the same data as the
 * canvas, and the two must never disagree about how many rows there are.
 */

import * as React from "react";

import { ArrowDown, ArrowUp, ChevronsUpDown } from "lucide-react";

import { useI18n } from "@/lib/i18n";

export interface TableColumn<T> {
  /** The key of the row this column reads. */
  key: string;
  /** The header. It is a button, and it says so to a screen reader. */
  header: string;
  /** The value: what the cell shows, what is searched, and what is sorted. */
  value: (row: T) => string | number;
  /** Right-aligned, for numbers. */
  numeric?: boolean;
  /** Transcribable value (mono), for identifiers. */
  mono?: boolean;
  /**
   * The widest the cell may be, as a tailwind width class.
   *
   * A grid that grows past its column is a grid whose last column is a
   * rumour. Long values are cut with an ellipsis and the whole value stays in
   * the cell's `title`, so nothing is lost — it is one hover away.
   */
  clip?: string;
  /** The cell is not text: a chip, a button, a mark. */
  render?: (row: T) => React.ReactNode;
}

export interface SortableTableProps<T> {
  columns: TableColumn<T>[];
  rows: T[];
  /** The identity of a row, for React keys and for the selection. */
  rowKey: (row: T) => string;
  /** The accessible description of what the table is. */
  caption: string;
  /** A row can be picked. */
  onPick?: (row: T) => void;
  /** The key of the picked row, so it can be marked. */
  pickedKey?: string | null;
  /** The column the table starts sorted by. */
  initialSort?: { key: string; dir: "asc" | "desc" };
  /** What the table says when there is nothing in it. */
  empty?: string;
}

/**
 * The rows of a table, as CSV text.
 *
 * The columns know how to read themselves (`value`), so the export is the
 * table by construction and not a second projection of the data: a reader who
 * downloads this gets what they were looking at, in the same order, with the
 * same values. A cell that is a chip is exported as its text.
 */
export function toCsv<T>(columns: TableColumn<T>[], rows: T[]): string {
  const escape = (v: string | number): string => {
    const s = String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const head = columns.map((c) => escape(c.header)).join(",");
  const body = rows.map((r) => columns.map((c) => escape(c.value(r))).join(","));
  return [head, ...body].join("\n");
}

/**
 * A table that sorts by any of its columns and marks the sorted one.
 *
 * The sorted column is announced (`aria-sort`), and the header says whether it
 * sorts up or down, because a triangle is not a word.
 */
export function SortableTable<T>({
  columns,
  rows,
  rowKey,
  caption,
  onPick,
  pickedKey,
  initialSort,
  empty = "Nothing to show.",
}: SortableTableProps<T>) {
  const [sort, setSort] = React.useState<{ key: string; dir: "asc" | "desc" } | null>(
    initialSort ?? null,
  );
  const { t } = useI18n();

  const sorted = React.useMemo(() => {
    if (!sort) return rows;
    const column = columns.find((c) => c.key === sort.key);
    if (!column) return rows;
    const dir = sort.dir === "asc" ? 1 : -1;
    return [...rows].sort((a, b) => {
      const av = column.value(a);
      const bv = column.value(b);
      if (typeof av === "number" && typeof bv === "number") return (av - bv) * dir;
      return String(av).localeCompare(String(bv)) * dir;
    });
  }, [rows, sort, columns]);

  const toggle = (key: string) => {
    setSort((prev) => {
      if (!prev || prev.key !== key) return { key, dir: "asc" };
      if (prev.dir === "asc") return { key, dir: "desc" };
      return null;
    });
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col rounded-lg border border-hairline bg-surface-1 xl:min-h-0">
      <div className="flex items-center justify-between gap-2 border-b border-hairline px-3 py-2">
        <p className="t-label text-muted-foreground">
          {caption} · {t("app.table.rowCount", { rows: rows.length })}
        </p>
        {sort && (
          <p className="t-meta text-muted-foreground">
            {t(
              sort.dir === "asc" ? "app.table.sortedBy" : "app.table.sortedByDesc",
              { column: columns.find((c) => c.key === sort.key)?.header.toLowerCase() ?? "" },
            )}
          </p>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        <table className="w-full text-left">
          <caption className="sr-only">{caption}</caption>
          <thead className="sticky top-0 z-10 bg-surface-1">
            <tr>
              {columns.map((c) => {
                const on = sort?.key === c.key;
                return (
                  <th
                    key={c.key}
                    scope="col"
                    aria-sort={on ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}
                    className="th-dense whitespace-nowrap"
                  >
                    <button
                      type="button"
                      onClick={() => toggle(c.key)}
                      className={`inline-flex items-center gap-1 hover:text-foreground ${
                        on ? "text-foreground" : ""
                      }`}
                    >
                      {c.header}
                      {on ? (
                        sort.dir === "asc" ? (
                          <ArrowUp aria-hidden className="h-3 w-3" />
                        ) : (
                          <ArrowDown aria-hidden className="h-3 w-3" />
                        )
                      ) : (
                        <ChevronsUpDown aria-hidden className="h-3 w-3 opacity-40" />
                      )}
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {sorted.length === 0 ? (
              <tr>
                <td colSpan={columns.length} className="t-meta px-2 py-3 text-muted-foreground">
                  {empty}
                </td>
              </tr>
            ) : (
              sorted.map((row) => {
                const key = rowKey(row);
                const picked = pickedKey === key;
                return (
                  <tr
                    key={key}
                    aria-selected={onPick ? picked : undefined}
                    className={
                      picked
                        ? "bg-surface-2"
                        : onPick
                          ? "cursor-pointer hover:bg-surface-2"
                          : undefined
                    }
                    onClick={onPick ? () => onPick(row) : undefined}
                  >
                    {columns.map((c) => (
                      <td
                        key={c.key}
                        className={`px-1.5 py-1 ${c.numeric ? "text-right" : ""} ${
                          c.mono ? "t-mono text-xs" : "text-xs"
                        }`}
                      >
                        {c.render ? (
                          c.render(row)
                        ) : c.clip ? (
                          <span className={`block truncate ${c.clip}`} title={String(c.value(row))}>
                            {c.value(row)}
                          </span>
                        ) : (
                          c.value(row)
                        )}
                      </td>
                    ))}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
