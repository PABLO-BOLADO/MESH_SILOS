/**
 * Session state — the single owner of the MESH_SILOS bearer token.
 *
 * Everything that needs to know "is anyone signed in, and with what" reads it
 * from here: `lib/api.ts` (to build the `Authorization` header),
 * `components/session-guard.tsx` (to decide whether a route may render) and
 * `components/sign-out-button.tsx` (to end the session).
 *
 * Deliberately free of React and of `lib/api.ts`, so both can depend on it
 * without an import cycle, and so it can be exercised in a plain Node process.
 *
 * ---------------------------------------------------------------------------
 * Why `localStorage` and not an HttpOnly cookie
 * ---------------------------------------------------------------------------
 * An HttpOnly cookie is the stronger storage: script cannot read it, so an XSS
 * cannot exfiltrate the token, and the browser attaches it automatically
 * without the app ever handling the credential. It is the right end state, and
 * it is the one MESH_SILOS should move to. It is not implementable from here today:
 * `POST /auth/token` returns the token in a JSON body and sets no cookie, so
 * the only way to get one is a backend change (issue `Set-Cookie: mesh_silos_session;
 * HttpOnly; Secure; SameSite=Strict`, add `credentials: "include"` to the
 * client and scope CORS accordingly). `backend/**` is out of scope for this
 * change, so the client half of that migration cannot land on its own.
 *
 * What compensates for holding the token in `localStorage` in the meantime:
 *
 *  - The token is a bearer credential with a 1 hour TTL (`AuthResponse
 *    .expires_in`), so a copy that does leak stops working on its own.
 *  - `POST /auth/logout` revokes the token's `jti` server-side, so a stolen
 *    token dies the moment the real operator signs out — that is a genuine
 *    kill switch, not just a local delete.
 *  - A 401 kills the stored copy immediately (see `endSession`), so a token
 *    that has expired or been cut off never sits in the browser waiting.
 *  - The token is never written to the URL, never logged, never rendered, and
 *    never placed in a JS-readable cookie (which would be strictly worse than
 *    `localStorage`: it is also sent on every request).
 *  - The guard renders nothing but a splash until the token check completes,
 *    so no data page mounts without a session.
 *
 * `sessionStorage` was rejected: it dies with the tab, which would log a
 * compliance officer out of a long analysis session and would desynchronise
 * the two-layer layout across tabs, for no XSS benefit (script can read both).
 * Token-in-memory plus a refresh token was rejected for the same reason as the
 * cookie: the refresh token has to live somewhere script cannot reach, which is
 * a backend change.
 */

export const TOKEN_STORAGE_KEY = "mesh_silos_token";

/**
 * Same-tab session change notifications.
 *
 * v0.7.3 — this closes a bug that 40 stubbed tests could not see and
 * that only a real browser reproduced. The HTML `storage` event fires
 * in *other* tabs, never in the tab that performed the write. So when
 * `/login` wrote the token and then called `router.replace(next)`, the
 * `SessionGuard` — whose root layout does not remount on a soft
 * navigation — kept its cached `null` token and redirected straight back
 * to `/login`, with a perfectly valid token sitting in storage. In a
 * real browser that happened on roughly 72% of sign-ins.
 *
 * These listeners are the same-tab counterpart: `writeToken` and
 * `clearToken` notify them directly, so a write is visible to every
 * consumer in the same tick, and the cross-tab `storage` event still
 * works because `SessionGuard` subscribes to both.
 */
type TokenListener = (token: string | null) => void;

const listeners = new Set<TokenListener>();

export function subscribeToken(fn: TokenListener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

function notify(token: string | null): void {
  // Copied first: a listener may unsubscribe while we iterate.
  for (const fn of [...listeners]) {
    try {
      fn(token);
    } catch {
      /* a broken subscriber must not break the session */
    }
  }
}

/**
 * Routes reachable without a token. Deliberately one: every other page in the
 * app reads the backend, and the backend answers 401 to every caller without a
 * valid token (`get_principal` in `mesh_silos/backend/app.py` has no anonymous branch).
 */
const PUBLIC_ROUTES = ["/login"];

/**
 * An error that carries the HTTP status, so the login screen can tell a wrong
 * password (401, focus the password field) apart from a rate limit (429).
 */
export class AuthError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "AuthError";
    this.status = status;
  }
}

/**
 * `localStorage` access is wrapped throughout: it throws outright when storage
 * is disabled by policy, and Safari in private mode can fail individual
 * operations. Neither is worth crashing a dashboard over.
 */
function storage(): Storage | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export function readToken(): string | null {
  const store = storage();
  if (!store) return null;
  try {
    const value = store.getItem(TOKEN_STORAGE_KEY);
    return value && value.trim() ? value.trim() : null;
  } catch {
    return null;
  }
}

/** Returns false when storage refused the write, which must not look like a
 *  successful sign-in: the guard would bounce straight back to /login. */
export function writeToken(token: string): boolean {
  const store = storage();
  if (!store) return false;
  try {
    store.setItem(TOKEN_STORAGE_KEY, token);
    notify(token.trim() || null);
    return true;
  } catch {
    return false;
  }
}

export function clearToken(): void {
  const store = storage();
  try {
    store?.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    /* nothing durable to clear */
  }
  // Notify even when storage was unavailable: an in-memory session that
  // cannot be persisted must still be ended in the UI, or the guard
  // would keep a stale token alive for the rest of the page's life.
  notify(null);
}

/** The `Authorization` header for an authenticated call. Empty when signed out. */
export function authHeaders(): Record<string, string> {
  const token = readToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** Trailing-slash tolerant: the static export emits `login/index.html`, so the
 *  browser can report either `/login` or `/login/`. */
export function isPublicPath(pathname: string): boolean {
  const path = pathname.replace(/\/+$/, "") || "/";
  return PUBLIC_ROUTES.includes(path);
}

export type RouteDecision = "render" | "redirect-to-login";

/**
 * The guard's whole policy, as a pure function so it can be tested without a
 * DOM: `/login` always renders; every other route needs a token.
 */
export function decideRoute(token: string | null, pathname: string): RouteDecision {
  if (isPublicPath(pathname)) return "render";
  return token ? "render" : "redirect-to-login";
}

export type SessionEndReason = "expired" | "signed-out" | "revoke-failed";

/**
 * The login URL, built in one place so the guard and the session-ending paths
 * cannot disagree about where "go back and sign in" points.
 */
export function loginUrl(params: {
  next?: string;
  reason?: SessionEndReason;
}): string {
  const query = new URLSearchParams();
  if (params.next) query.set("next", params.next);
  if (params.reason) query.set("reason", params.reason);
  const qs = query.toString();
  return `/login/${qs ? `?${qs}` : ""}`;
}

/**
 * Accepts a post-login destination only if it is a same-origin absolute path
 * that is not /login itself. Rejects `//evil.example` (protocol-relative) and
 * `/login` (a redirect loop).
 */
export function safeNextPath(value: string | null | undefined): string | null {
  if (!value) return null;
  if (!value.startsWith("/") || value.startsWith("//")) return null;
  if ((value.replace(/\/+$/, "") || "/") === "/login") return null;
  return value;
}

/**
 * Kills the local session and leaves the page, whatever the caller was doing.
 *
 * A full document navigation rather than a router push, deliberately: it tears
 * down every mounted page and the cached data-source snapshot at once, so no
 * screen can keep rendering fixture numbers after the session is over.
 */
export function endSession(reason: SessionEndReason = "expired"): void {
  clearToken();
  if (typeof window === "undefined") return;
  window.location.replace(loginUrl({ reason }));
}