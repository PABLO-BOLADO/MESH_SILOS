/**
 * Timestamp normalisation — the one place that knows what unit a timestamp is in.
 *
 * The backend is Python, where `time.time()` and `datetime.timestamp()` both
 * produce **seconds** since the epoch. The API forwards those numbers raw
 * (`started_at`, `finished_at`, `last_run_at`, and each audit entry's `ts`),
 * while JavaScript's `Date` constructor takes **milliseconds**. So
 * `new Date(1792058029.68)` is not October 2026 — it is 21 January 1970, and
 * that is what every clock in the UI used to render.
 *
 * `toDate` decides by magnitude rather than by trusting the caller: any value
 * below `1e12` is seconds (1e12 ms is the year 33658, and 1e12 s would be the
 * year 33658 *in seconds*, so the two ranges cannot be confused).
 *
 * Dates that arrive as ISO strings (`"2026-10-15T09:41:14"`, which is how the
 * signed audit chain stores `ts`) parse directly and are passed through.
 */

/** Milliseconds epoch for year 33658. Anything numerically below is seconds. */
const SECONDS_CEILING = 1e12;

export type TimestampInput = number | string | null | undefined;

/** A `Date`, or `null` when the input cannot be understood. Never `Invalid Date`. */
export function toDate(value: TimestampInput): Date | null {
  if (value === null || value === undefined || value === "") return null;
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return null;
    return new Date(value < SECONDS_CEILING ? value * 1000 : value);
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

/** Local date + time, or an em dash when there is nothing to show. */
export function formatDateTime(value: TimestampInput): string {
  const d = toDate(value);
  return d ? d.toLocaleString() : "—";
}

/** Local time only — used by the audit drawer, where the day is implied. */
export function formatTime(value: TimestampInput): string {
  const d = toDate(value);
  return d ? d.toLocaleTimeString() : "—";
}

/** Whole seconds between two timestamps, or `null` when either is missing. */
export function secondsBetween(
  start: TimestampInput,
  end: TimestampInput,
): number | null {
  const a = toDate(start);
  const b = toDate(end);
  if (!a || !b) return null;
  return (b.getTime() - a.getTime()) / 1000;
}

/** A duration like `4s` / `1m 32s`, or `—`. */
export function formatDuration(
  start: TimestampInput,
  end: TimestampInput,
): string {
  const secs = secondsBetween(start, end);
  if (secs === null) return "—";
  const rounded = Math.round(secs);
  if (rounded < 60) return `${rounded}s`;
  return `${Math.floor(rounded / 60)}m ${rounded % 60}s`;
}
