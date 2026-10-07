"use client";

/**
 * One async-read primitive for the whole app, so loading / error / empty
 * behave identically everywhere instead of drifting page by page.
 *
 * `loading` is DERIVED from a request key rather than set inside the effect
 * body: the key changes the moment a new request is issued, so the first
 * render of a new request is already "loading" without a cascading setState.
 *
 * `lib/api.ts` never rejects for the read endpoints (it falls back to
 * fixtures), so `error` here only fires when the wrapper itself throws. The
 * *truthfulness* of the data is a separate axis and lives in
 * `useDataSource()` — see components/data-source-provider.tsx.
 */

import * as React from "react";

export interface ResourceState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  reload: () => void;
}

interface Settled<T> {
  key: string;
  data: T | null;
  error: string | null;
}

export function useResource<T>(
  loader: () => Promise<T>,
  deps: React.DependencyList,
): ResourceState<T> {
  const [nonce, setNonce] = React.useState(0);

  // Serialised so that a change in any dep produces a new key, which is what
  // makes `loading` flip to true on the very first render of the new request.
  // Computed rather than memoised: `deps` is a dynamic array, and a
  // non-literal dependency list is not memoisable anyway.
  const key = `${JSON.stringify(deps)}#${nonce}`;

  const [settled, setSettled] = React.useState<Settled<T>>({
    key: "",
    data: null,
    error: null,
  });

  // Keep the loader in a ref so callers can pass an inline closure without
  // re-triggering the fetch on every render. Written in an effect, never
  // during render.
  const loaderRef = React.useRef(loader);
  React.useEffect(() => {
    loaderRef.current = loader;
  });

  React.useEffect(() => {
    let cancelled = false;

    loaderRef.current().then(
      (value) => {
        if (cancelled) return;
        setSettled({ key, data: value, error: null });
      },
      (e: unknown) => {
        if (cancelled) return;
        setSettled({
          key,
          data: null,
          error: e instanceof Error ? e.message : String(e),
        });
      },
    );

    return () => {
      cancelled = true;
    };
  }, [key]);

  const reload = React.useCallback(() => setNonce((n) => n + 1), []);

  return {
    data: settled.data,
    loading: settled.key !== key,
    error: settled.error,
    reload,
  };
}