/**
 * Resolve a design token to the sRGB string Cytoscape can actually parse.
 *
 * WHY THIS EXISTS
 * ---------------
 * `globals.css` is 100% OKLCH by design. Cytoscape 3.x ships its own legacy
 * colour parser: handed `oklch(...)` it re-serialises to `lab(...)`, rejects it
 * ("The style property `background-color: lab(...)` is invalid") and silently
 * falls back to its default grey `#999` **in both themes**. That is why the two
 * graph components used to carry hand-written hex palettes.
 *
 * The palettes were a workaround, not a design: they made the token file a
 * lie, because the colours on screen were nobody's responsibility and drifted
 * the moment a token changed. The previous hex values were the *measured sRGB
 * renderings* of these very tokens, duplicated by hand in two components.
 *
 * A browser, unlike Cytoscape, understands OKLCH perfectly well. So the token
 * stays the single source of truth and we resolve it **at runtime**, on the
 * client, through a 1x1 canvas: `CanvasRenderingContext2D.fillStyle` accepts
 * any CSS colour the engine understands and always serialises to a hex string.
 * One probe, N tokens, no hardcoded palette anywhere.
 *
 * This only runs in the browser. Both graph components are `"use client"` and
 * already gate their palette on `typeof window`.
 */

import * as React from "react";

/** Sentinel that is deliberately not a plausible token value. */
const SENTINEL = "#010203";

let probe: CanvasRenderingContext2D | null | undefined;

function probeCtx(): CanvasRenderingContext2D | null {
  if (probe !== undefined) return probe;
  if (typeof document === "undefined") return (probe = null);
  const canvas = document.createElement("canvas");
  canvas.width = 1;
  canvas.height = 1;
  probe = canvas.getContext("2d", { willReadFrequently: true });
  return probe;
}

function byte(n: number): string {
  return n.toString(16).padStart(2, "0");
}

/**
 * Normalise any CSS colour the browser accepts into `#rrggbb`.
 *
 * The colour is **painted and read back as pixels**, not read off `fillStyle`.
 * That matters: Chromium serialises a `fillStyle` set from `oklch()` as
 * `color(srgb ...)`, so a string comparison against a hex sentinel would reject
 * every token in the file and leave the graph on its skeleton forever. A pixel
 * is a pixel — it says what actually landed on the canvas, in whatever colour
 * space the engine used internally.
 *
 * Returns `null` when the browser could not parse the input. The caller must
 * treat that as "no colour", never as black.
 */
export function toHex(css: string): string | null {
  const ctx = probeCtx();
  if (!ctx) return null;

  // An invalid assignment to fillStyle is ignored, leaving the previous value
  // in place. Comparing before and after is how the parse is detected.
  ctx.fillStyle = SENTINEL;
  const before = String(ctx.fillStyle).toLowerCase();
  ctx.fillStyle = css;
  const after = String(ctx.fillStyle).toLowerCase();
  if (before === after) return null;

  ctx.clearRect(0, 0, 1, 1);
  ctx.fillRect(0, 0, 1, 1);
  const d = ctx.getImageData(0, 0, 1, 1).data;
  // Fully transparent means the colour never painted (or carries alpha), and
  // neither is an honest opaque node fill.
  if (d[3] === 0) return null;
  return `#${byte(d[0])}${byte(d[1])}${byte(d[2])}`;
}

/** The computed value of a custom property, with `var()` references resolved. */
function readToken(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/** Cache key: the tokens only change with the theme, never on their own. */
function themeKey(): string {
  return document.documentElement.classList.contains("dark") ? "dark" : "light";
}

const cache = new Map<string, string | null>();

/**
 * Resolve `--token` names to sRGB hex, memoised per theme.
 *
 * A token that cannot be resolved yields `null` — callers must handle it. The
 * graph components fall back to a neutral rather than inventing a colour.
 */
export function resolveTokens(names: readonly string[]): Record<string, string | null> {
  const key = themeKey();
  const out: Record<string, string | null> = {};
  let cacheable = true;

  for (const name of names) {
    const cacheKey = `${key}|${name}`;
    if (cache.has(cacheKey)) {
      out[name] = cache.get(cacheKey) ?? null;
      continue;
    }
    const raw = readToken(name);
    const hex = raw ? toHex(raw) : null;
    if (hex === null) cacheable = false;
    if (cacheable) cache.set(cacheKey, hex);
    out[name] = hex;
  }
  return out;
}

/** Drop the memo. Called when the theme flips so a stale palette cannot survive. */
export function resetTokenCache(): void {
  cache.clear();
}

function channels(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function luminance(hex: string): number {
  const lin = channels(hex).map((c) => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
}

/**
 * WCAG 2.x contrast ratio between two `#rrggbb` values.
 *
 * Used by the measurement pass, not by rendering: the numbers quoted in
 * `globals.css` comments are produced by calling this in the browser against
 * the live build, never written from memory.
 */
export function contrastRatio(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  const [hi, lo] = la > lb ? [la, lb] : [lb, la];
  return (hi + 0.05) / (lo + 0.05);
}

/** Increments on every theme flip, so callers can key a memo off it. */
export function useThemeRevision(): number {
  const [revision, setRevision] = React.useState(0);
  React.useEffect(() => {
    const sync = () => {
      resetTokenCache();
      setRevision((r) => r + 1);
    };
    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "style"],
    });
    return () => observer.disconnect();
  }, []);
  return revision;
}

/**
 * Resolve tokens reactively, re-reading them whenever the theme flips.
 *
 * The graph and its legend both go through this, which is what guarantees the
 * swatch a reader matches against is the exact colour the canvas painted — they
 * cannot drift, because there is only one lookup and one cache.
 */
export function useResolvedTokens(names: readonly string[]): Record<string, string | null> {
  const revision = useThemeRevision();
  const key = names.join(",");
  return React.useMemo(
    () => resolveTokens(names),
    // `key` is the stable identity of `names`; `revision` is the theme.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key, revision],
  );
}