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
import { usePathname } from "next/navigation";

import catalogueEn from "./i18n/catalogue.en.json";
import componentsEn from "./i18n/routes/components.en.json";

export type Locale = "en" | "es";

export const LOCALES: Locale[] = ["en", "es"];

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
 * The lookup happens **at call time**, not when the provider rendered: a
 * route's module is evaluated *after* the layout has rendered (the page is a
 * lazy chunk), so a catalogue that was merged at provider-render time would
 * not yet contain the route's strings, and every title on the route would
 * read `⚠ app.artifacts.title`.
 *
 * A key that is **missing** from the catalogue is a defect, and it is
 * reported rather than hidden: the English text is shown with the key
 * visible, so the gap is obvious on the screen instead of silently turning
 * into a blank.
 */
export function translateIn(
  catalogue: Record<string, string>,
  locale: Locale,
  key: string,
  values?: Record<string, string | number>,
): string {
  const template = catalogue[key] ?? CATALOGUES.en[key];
  if (template === undefined) return `⚠ ${key}`;
  if (!values) return template;
  return template.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in values ? String(values[name]) : whole,
  );
}

/**
 * The live lookup: the shared catalogue, then the route catalogues that have
 * registered themselves.
 */
function lookup(locale: Locale, key: string): string | undefined {
  if (locale === "es" && state.spanish) {
    const spanish = state.spanish[key];
    if (spanish !== undefined) return spanish;
  }
  const shared = CATALOGUES.en[key];
  if (shared !== undefined) return shared;
  for (const catalogue of registered.values()) {
    if (key in catalogue) return catalogue[key];
  }
  return undefined;
}

/** The message for a key, in the language the reader is reading. */
function translateLive(
  locale: Locale,
  key: string,
  values?: Record<string, string | number>,
): string {
  const template = lookup(locale, key);
  if (template === undefined) return `⚠ ${key}`;
  if (!values) return template;
  return template.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in values ? String(values[name]) : whole,
  );
}

/** The message for a key, in the language the reader is reading. */
export function translate(
  locale: Locale,
  key: string,
  values?: Record<string, string | number>,
): string {
  return translateIn(CATALOGUES[locale] ?? CATALOGUES.en, locale, key, values);
}

/**
 * The message for a key, in the language the reader is reading.
 *
 * Exported because plain functions need it too: a helper that builds a
 * sentence cannot call the hook, so the translator is handed to it.
 */
export type Translate = (
  key: string,
  values?: Record<string, string | number>,
) => string;

export interface I18nContextValue {
  locale: Locale;
  /** The message for a key. */
  t: Translate;
  /** Change the language, and tell the document about it. */
  setLocale: (locale: Locale) => void;
  /** What the last change announced, in the language it changed to. */
  announcement: string;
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
 * The catalogues, and when they arrive.
 *
 * The **shared** catalogue is in the bundle: it is the chrome — the rail, the
 * top bar, the banner — and every route needs it.
 *
 * A **route's** catalogue is imported by the route and handed to
 * `registerCatalogue` when the module is evaluated, which is before the first
 * render. That is what keeps a route's strings out of every other route's
 * bundle: the shared part is small, and a route pays only for its own.
 *
 * The **Spanish** catalogues are loaded **on demand**, when a reader asks for
 * them. They become another chunk of the same static export, served from the
 * same origin: **no request leaves the machine**, which is the whole point of
 * a local-first appliance. What it buys is that the Spanish strings are not
 * carried by every route for the readers who never switch to them.
 */
const CATALOGUES: Record<string, Record<string, string>> = {
  en: catalogueEn as Record<string, string>,
};

/** The route catalogues, registered by the route that owns them. */
const registered = new Map<string, Record<string, string>>();

/**
 * Hand a route's catalogue to the provider.
 *
 * Called at module scope, before the component renders: the route's module is
 * evaluated before the page renders, so the strings are there for the first
 * paint and there is no flash of a missing key.
 */
export function registerCatalogue(
  route: string,
  catalogue: Record<string, string>,
): void {
  registered.set(route, catalogue);
}

/**
 * The chrome's catalogue, registered here.
 *
 * The rail, the top bar and the banner are on every route, so their strings
 * are the only ones every route shares. Registering them in this module — a
 * **client** module, so the registration happens in the browser and never on
 * the server — keeps them out of the route bundles.
 */
registerCatalogue("components", componentsEn);

/** The Spanish catalogue of a route, loaded on demand. */
const SPANISH_LOADERS: Record<string, () => Promise<Record<string, string>>> = {
  artifacts: () => import("./i18n/routes/artifacts.es.json").then((m) => m.default as Record<string, string>),
  audit: () => import("./i18n/routes/audit.es.json").then((m) => m.default as Record<string, string>),
  compliance: () => import("./i18n/routes/compliance.es.json").then((m) => m.default as Record<string, string>),
  components: () => import("./i18n/routes/components.es.json").then((m) => m.default as Record<string, string>),
  home: () => import("./i18n/routes/home.es.json").then((m) => m.default as Record<string, string>),
  intake: () => import("./i18n/routes/intake.es.json").then((m) => m.default as Record<string, string>),
  login: () => import("./i18n/routes/login.es.json").then((m) => m.default as Record<string, string>),
  map: () => import("./i18n/routes/map.es.json").then((m) => m.default as Record<string, string>),
  model: () => import("./i18n/routes/model.es.json").then((m) => m.default as Record<string, string>),
  observability: () => import("./i18n/routes/observability.es.json").then((m) => m.default as Record<string, string>),
  results: () => import("./i18n/routes/results.es.json").then((m) => m.default as Record<string, string>),
  review: () => import("./i18n/routes/review.es.json").then((m) => m.default as Record<string, string>),
  silos: () => import("./i18n/routes/silos.es.json").then((m) => m.default as Record<string, string>),
};

/**
 * The chrome's Spanish catalogue: the rail, the top bar, the banner.
 *
 * It is loaded with **every** route's Spanish catalogue, not with the route
 * that happens to be named "components". The rail is on every route, so a
 * reader who switches to Spanish on `/map` must get the rail's Spanish too.
 *
 * Loading it only for the route called "components" — which is what
 * `routeOf()` returns for a path that matches no route — left the rail in
 * English on all twelve real routes, and nothing said so: the page spoke
 * Spanish, the rail spoke English, and the reader had no way to tell that one
 * of the two was a bug.
 */
const chromeSpanish = () =>
  import("./i18n/routes/components.es.json").then((m) => m.default as Record<string, string>);

const spanishPromises = new Map<string, Promise<Record<string, string>>>();

/** The shared Spanish catalogue: the chrome, on every route. */
let sharedSpanish: Promise<Record<string, string>> | null = null;

function loadSharedSpanish(): Promise<Record<string, string>> {
  if (!sharedSpanish) {
    sharedSpanish = import("./i18n/catalogue.es.json").then(
      (m) => m.default as Record<string, string>,
    );
  }
  return sharedSpanish;
}

function loadSpanish(route: string): Promise<Record<string, string>> {
  if (!spanishPromises.has(route)) {
    const loader = SPANISH_LOADERS[route];
    const own = loader ? loader() : Promise.resolve({} as Record<string, string>);
    spanishPromises.set(
      route,
      // The chrome first, then the route: a route's own string wins over the
      // chrome's, and the chrome is present on every route.
      Promise.all([loadSharedSpanish(), chromeSpanish(), own]).then(
        ([shared, chrome, ownCatalogue]) => ({
          ...shared,
          ...chrome,
          ...ownCatalogue,
        }),
      ),
    );
  }
  return spanishPromises.get(route)!;
}

/** The route a path belongs to, for the catalogue to load. */
export function routeOf(pathname: string): string {
  const clean = pathname.split("?")[0].replace(/\/+$/, "");
  if (clean === "" || clean === "/") return "home";
  const first = clean.split("/").filter(Boolean)[0] ?? "home";
  return first in SPANISH_LOADERS ? first : "components";
}

/**
 * English: the shared catalogue plus every route catalogue that has been
 * registered.
 *
 * The registration happens when the route's module is evaluated, which is
 * before the first render, so the strings are there for the first paint.
 */
function mergedEnglish(): Record<string, string> {
  const out: Record<string, string> = { ...CATALOGUES.en };
  for (const catalogue of registered.values()) {
    Object.assign(out, catalogue);
  }
  return out;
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
interface I18nState {
  locale: Locale;
  /** The Spanish catalogue, once it has been fetched. */
  spanish: Record<string, string> | null;
  /** What the last change announced, in the language it changed to. */
  announcement: string;
}

const listeners = new Set<() => void>();
let state: I18nState = {
  locale: DEFAULT_LOCALE,
  spanish: null,
  announcement: "",
};
let read = false;

function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => {
    listeners.delete(onChange);
  };
}

function getSnapshot(): I18nState {
  if (!read) {
    read = true;
    const stored = readLocale();
    if (stored === "en") state = { ...state, locale: stored };
  }
  return state;
}

function getServerSnapshot(): I18nState {
  return SERVER_STATE;
}

const SERVER_STATE: I18nState = {
  locale: DEFAULT_LOCALE,
  spanish: null,
  announcement: "",
};

function publish(next: I18nState): void {
  state = next;
  for (const listener of listeners) listener();
}

/**
 * Change the language, and tell the document about it.
 *
 * The document's language is part of the interface: a screen reader
 * pronounces the page in the language it is written in, and the browser's own
 * hyphenation and spell-check follow it.
 *
 * Switching to Spanish **fetches the Spanish catalogue first** and switches
 * when it arrives. Switching without it would paint a screen full of `⚠ key`
 * markers for the moment the chunk is in flight, and a half-translated
 * screen is worse than a screen that is briefly still in the old language.
 */
export function applyLocale(locale: Locale, route = "components"): void {
  if (locale === state.locale) return;
  const announce = (catalogue: Record<string, string>) =>
    translateIn(
      catalogue,
      locale,
      locale === "en" ? "app.language.changed" : "app.language.changedTo",
      { language: locale === "en" ? "English" : "Español" },
    );
  const commit = (catalogue: Record<string, string>) => {
    writeLocale(locale);
    if (typeof document !== "undefined") {
      document.documentElement.lang = locale;
    }
    publish({ locale, spanish: locale === "es" ? catalogue : null, announcement: announce(catalogue) });
  };
  if (locale === "en") {
    commit(mergedEnglish());
    return;
  }
  void loadSpanish(route).then(commit);
}

export function I18nProvider({ children }: { children: React.ReactNode }) {
  const { locale, announcement } = React.useSyncExternalStore(
    subscribe,
    getSnapshot,
    getServerSnapshot,
  );
  const pathname = usePathname() ?? "/";
  const route = routeOf(pathname);

  const setLocale = React.useCallback(
    (next: Locale) => {
      applyLocale(next, route);
    },
    [route],
  );

  const value = React.useMemo<I18nContextValue>(
    () => ({
      locale,
      t: (key, values) => translateLive(locale, key, values),
      setLocale,
      announcement,
      n: (value) => new Intl.NumberFormat(locale).format(value),
      d: (value) =>
        new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(
          typeof value === "number" || typeof value === "string"
            ? new Date(value)
            : value,
        ),
    }),
    [locale, announcement, setLocale],
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}
