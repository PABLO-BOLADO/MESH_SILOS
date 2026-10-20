"use client";

/**
 * The interface's language.
 *
 * WHY A BUNDLED CATALOGUE AND NOT A ROUTER
 * ---------------------------------------
 * MESH_SILOS is built with `output: "export"` and the result is a directory of
 * static files that Starlette mounts. There is no server process, so:
 *
 *   - `next-intl` in server mode cannot work: there is no server to render a
 *     locale in;
 *   - a locale in the **path** (`/es/map`) cannot work either: the export
 *     would have to build every locale, and the server would have to know
 *     which one to serve before it can serve a file;
 *   - a **network** fetch for the catalogue cannot work: the product is
 *     local-first and makes no outbound request, ever.
 *
 * So the catalogues are **imported at build time** and the language is a
 * **client** decision, kept in `localStorage`. The whole bundle grows by the
 * size of the two JSON files and nothing else.
 *
 * WHY THE SERVER RENDERS ENGLISH
 * -------------------------------
 * The static HTML is built once, for everybody, and cannot know what is in the
 * reader's `localStorage`. So the server renders English and the client
 * switches after mount. That is one frame of English for a Spanish reader,
 * and it is the price of not guessing: a render that guessed would be a
 * **hydration mismatch**, and a hydration mismatch on this product's shell
 * leaves the reader looking at "Checking your session…" for ever.
 *
 * WHAT IS NEVER TRANSLATED
 * ------------------------
 * Identifiers, scores, hashes and timestamps are **values**, not prose. They
 * stay in JetBrains Mono, untranslated, in every language — a name that
 * changes with the interface is a name that can no longer be searched for.
 * Numbers and dates go through `Intl`, so they are formatted for the locale
 * without being *translated*.
 */

import * as React from "react";

import catalogueEn from "./i18n/catalogue.en.json";
import catalogueEs from "./i18n/catalogue.es.json";

export type Locale = "en" | "es";

export const LOCALES: Locale[] = ["en", "es"];

const CATALOGUES: Record<Locale, Record<string, string>> = {
  en: catalogueEn as Record<string, string>,
  es: catalogueEs as Record<string, string>,
};

/** The key under which the reader's language is kept. */
export const LOCALE_KEY = "mesh.locale";

/** The language the static HTML is built in. */
export const DEFAULT_LOCALE: Locale = "en";

export function isLocale(value: unknown): value is Locale {
  return value === "en" || value === "es";
}

/** The stored language, or the default. Never throws. */
export function readLocale(): Locale {
  if (typeof window === "undefined") return DEFAULT_LOCALE;
  try {
    const stored = window.localStorage.getItem(LOCALE_KEY);
    return isLocale(stored) ? stored : DEFAULT_LOCALE;
  } catch {
    /* A browser with storage disabled still gets a language. */
    return DEFAULT_LOCALE;
  }
}

export function writeLocale(locale: Locale): void {
  try {
    window.localStorage.setItem(LOCALE_KEY, locale);
  } catch {
    /* Nothing to do: the language lasts for this page only. */
  }
}

/**
 * The message for a key, with `{placeholders}` filled in.
 *
 * A key that is **missing** from the catalogue is a defect, and it is
 * reported rather than hidden: the English text is shown with the key
 * visible, so the gap is obvious on the screen instead of silently turning
 * into a blank.
 */
export function translate(
  locale: Locale,
  key: string,
  values?: Record<string, string | number>,
): string {
  const catalogue = CATALOGUES[locale] ?? CATALOGUES[DEFAULT_LOCALE];
  const template = catalogue[key] ?? CATALOGUES[DEFAULT_LOCALE][key];
  if (template === undefined) return `⚠ ${key}`;
  if (!values) return template;
  return template.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in values ? String(values[name]) : whole,
  );
}

export interface I18nContextValue {
  locale: Locale;
  /** The message for a key. */
  t: (key: string, values?: Record<string, string | number>) => string;
  /** Change the language, and tell the document about it. */
  setLocale: (locale: Locale) => void;
  /** The number, formatted for the language. */
  n: (value: number) => string;
  /** The date, formatted for the language. */
  d: (value: Date | string | number) => string;
}

const I18nContext = React.createContext<I18nContextValue | null>(null);

export function useI18n(): I18nContextValue {
  const value = React.useContext(I18nContext);
  if (!value) {
    throw new Error("useI18n must be used inside <I18nProvider>");
  }
  return value;
}

/**
 * The language, as an **external store**.
 *
 * The language lives in `localStorage`, which is outside React, so React is
 * told about it the way it is told about any external store: with
 * `useSyncExternalStore`. The two snapshots are the whole point:
 *
 *   - the **server** snapshot is the default language, which is what the
 *     static HTML contains, so the page hydrates;
 *   - the **client** snapshot is the stored language, applied right after.
 *
 * A `useState` + `useEffect` would do the same thing but tells React nothing
 * about the source of the value, and `set-state-in-effect` is exactly the
 * smell that rule exists to catch.
 */
const listeners = new Set<() => void>();
let current: Locale | null = null;

function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => {
    listeners.delete(onChange);
  };
}

function getSnapshot(): Locale {
  if (current === null) current = readLocale();
  return current;
}

function getServerSnapshot(): Locale {
  return DEFAULT_LOCALE;
}

/**
 * Change the language, and tell the document about it.
 *
 * The document's language is part of the interface: a screen reader
 * pronounces the page in the language it is written in, and the browser's own
 * hyphenation and spell-check follow it.
 */
export function applyLocale(locale: Locale): void {
  current = locale;
  writeLocale(locale);
  if (typeof document !== "undefined") {
    document.documentElement.lang = locale;
  }
  for (const listener of listeners) listener();
}

export function I18nProvider({ children }: { children: React.ReactNode }) {
  const locale = React.useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);

  const setLocale = React.useCallback((next: Locale) => {
    applyLocale(next);
  }, []);

  const value = React.useMemo<I18nContextValue>(
    () => ({
      locale,
      t: (key, values) => translate(locale, key, values),
      setLocale,
      n: (value) => new Intl.NumberFormat(locale).format(value),
      d: (value) =>
        new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(
          typeof value === "number" || typeof value === "string"
            ? new Date(value)
            : value,
        ),
    }),
    [locale, setLocale],
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}
