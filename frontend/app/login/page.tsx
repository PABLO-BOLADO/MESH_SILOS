"use client";

/**
 * Sign in.
 *
 * The one route the session guard lets through without a token, and the only
 * page that renders without the rail or the topbar — it is not part of either
 * layer, it is the gate in front of both.
 *
 * `window.location.search` is read in an effect rather than through
 * `useSearchParams()` on purpose: with `output: "export"`, a `useSearchParams`
 * read forces the route to opt out of static rendering and requires a
 * `<Suspense>` boundary. Parsing the query directly keeps `/login` a plain
 * prerendered HTML file that hydrates into an interactive form.
 */

import * as React from "react";
import { useRouter } from "next/navigation";
import { Eye, EyeOff, Loader2, LogIn, ShieldCheck } from "lucide-react";

import { AlertBanner } from "@/components/ui/alert-banner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { LocaleSwitcher } from "@/components/locale-switcher";
import { login } from "@/lib/api";
import { AuthError, safeNextPath, writeToken } from "@/lib/auth";
import { cn } from "@/lib/utils";
import catalogue from "@/lib/i18n/routes/login.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";

/** `AuthRequest` in `mesh_silos/backend/app.py` enforces `username.min_length = 3`. */
const MIN_USERNAME = 3;

/**
 * Where the lifetime the backend reported for a session token is kept.
 *
 * How long a session lasts is the server's number: `POST /auth/token`
 * answers with `expires_in`, and this screen used to answer with a
 * hard-coded "one hour" instead — a duration nobody measured, printed as
 * though the backend had reported it. The value is kept here so the screen
 * can state the number the server actually gave it, including on the
 * visits that follow a sign-in, when that sign-in's own payload is gone.
 */
const LIFETIME_KEY = "mesh_silos_session_lifetime";

/** The last reported lifetime, or `null` when no token has been issued yet. */
function readStoredLifetime(): number | null {
  try {
    const raw = window.localStorage.getItem(LIFETIME_KEY);
    if (!raw) return null;
    const seconds = Number(raw);
    return Number.isFinite(seconds) && seconds > 0 ? seconds : null;
  } catch {
    return null;
  }
}

function storeLifetime(seconds: number | null): void {
  try {
    if (seconds === null) window.localStorage.removeItem(LIFETIME_KEY);
    else window.localStorage.setItem(LIFETIME_KEY, String(seconds));
  } catch {
    /* storage refused the write; the screen states no lifetime */
  }
}

/** A reported lifetime, in words. */
function describeLifetime(
  seconds: number,
  t: (key: string, values?: Record<string, string | number>) => string,
): string {
  if (seconds >= 3600 && seconds % 3600 === 0) {
    const hours = seconds / 3600;
    return hours === 1
      ? t("app.login.lifetime.oneHour")
      : t("app.login.lifetime.hours", { hours });
  }
  if (seconds >= 60 && seconds % 60 === 0) {
    const minutes = seconds / 60;
    return minutes === 1
      ? t("app.login.lifetime.oneMinute")
      : t("app.login.lifetime.minutes", { minutes });
  }
  return t("app.login.lifetime.seconds", { seconds });
}

/**
 * Why the operator landed here, keyed by the `reason` the guard or the sign-out
 *  button attached. An empty map entry means: nothing to say.
 *
 * Each entry is a catalogue key, not a sentence: the screen says it in the
 * language the reader is using.
 */
const NOTICES: Record<string, string> = {
  expired: "app.login.noticeExpired",
  "revoke-failed": "app.login.noticeRevokeFailed",
};

registerCatalogue("login", catalogue);

export default function LoginPage() {
  const { t } = useI18n();
  const router = useRouter();

  const [username, setUsername] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [showPassword, setShowPassword] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const usernameRef = React.useRef<HTMLInputElement>(null);
  // Which field should hold focus after the next render. See the effect
  // below: it cannot be set inline, because at that point the field is
  // still disabled and `focus()` is a no-op.
  const pendingFocus = React.useRef<"username" | "password" | null>(null);
  const passwordRef = React.useRef<HTMLInputElement>(null);

  // Why we are here, read once from the document's location. `next` is NOT
  // state: it is only needed at submit time, so it is read in the handler.
  const [notice, setNotice] = React.useState<string | null>(null);

  /**
   * How long the session tokens this backend issues last, in seconds.
   *
   * `null` means the backend has not said, and the screen then states no
   * duration at all rather than a plausible one.
   */
  const [sessionLifetime, setSessionLifetime] = React.useState<number | null>(null);

  React.useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    // Reading the document's location once on mount is a genuine sync with an
    // external system, which is what an effect is for — the lint rule reads it
    // as derived state. Scoped to this one line.
    const reasonKey = NOTICES[params.get("reason") ?? ""];
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setNotice(reasonKey ? t(reasonKey) : null);
    // The lifetime of the last token this browser was given, if there was
    // one. Read after mount rather than during render: the page is
    // prerendered, and the server has no local storage to read.
    setSessionLifetime(readStoredLifetime());
  }, [t]);

  const onSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy) return;

    const user = username.trim();
    if (user.length < MIN_USERNAME) {
      setError(t("app.login.usernameTooShort", { min: MIN_USERNAME }));
      pendingFocus.current = "username";
      return;
    }
    if (!password) {
      setError(t("app.login.passwordRequired"));
      pendingFocus.current = "password";
      return;
    }

    setBusy(true);
    setError(null);
    try {
      const session = await login(user, password);
      if (!writeToken(session.access_token)) {
        // Storage refused the write (disabled by policy, private mode). Say so
        // instead of navigating: the guard would otherwise bounce straight back.
        throw new AuthError(t("app.login.storageRefused"), 0);
      }
      // The lifetime is the server's number, and it is kept so this screen can
      // state it — here and on the next visit — instead of quoting one of its
      // own.
      setSessionLifetime(session.expires_in);
      storeLifetime(session.expires_in);
      // Read at submit time rather than holding it in state: it cannot change
      // while the form is open, and `safeNextPath` refuses an off-origin or
      // `/login` value, so a crafted link cannot cause a redirect loop.
      const next =
        safeNextPath(new URLSearchParams(window.location.search).get("next")) ?? "/";
      router.replace(next);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      // v0.7.3: the focus call moved out of this block. It used to run in
      // the same tick as `setBusy(false)`, so the input was still
      // `disabled` and `focus()` was a no-op — a browser run showed
      // `document.activeElement === BODY` on 5/5 failed sign-ins, dropping
      // keyboard and screen-reader users at the top of the document.
      // `pendingFocus` is consumed by the effect below, after the
      // re-render has re-enabled the field.
      pendingFocus.current = "password";
      setBusy(false);
    }
  };

  /**
   * Restore focus after a rejected attempt.
   *
   * Runs after the render that re-enables the fields, which is the whole
   * point: focusing a `disabled` input does nothing.
   */
  React.useEffect(() => {
    const which = pendingFocus.current;
    if (!which) return;
    pendingFocus.current = null;
    (which === "username" ? usernameRef : passwordRef).current?.focus();
  }, [busy, error]);

  return (
    <div className="flex min-h-screen items-center justify-center px-4 py-10">
      {/* This page owns its own <main>: the guard does not render the app
          chrome here, so the landmark has to come from somewhere. */}
      <main id="main" tabIndex={-1} className="w-full max-w-sm focus:outline-none">
        <div className="rounded-lg border border-hairline bg-surface-2 p-6 shadow-panel">
          {/* The language, on the sign-in screen too.
              This page is the gate in front of the rail, and the rail is where
              the switcher lives — so without it here, the first screen a
              reader sees is the one screen they cannot read in their own
              language. It is the only control on the page that is not about
              signing in, and it is placed where a thumb reaches it. */}
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <span
                aria-hidden
                className="flex h-8 w-8 items-center justify-center rounded-md bg-primary text-sm font-bold text-primary-foreground"
              >
                S
              </span>
              <div className="flex min-w-0 flex-col">
                <span className="t-label">MESH_SILOS</span>
                <span className="t-mono truncate text-muted-foreground">
                  {t("app.login.tagline")}
                </span>
              </div>
            </div>
            <LocaleSwitcher className="shrink-0" />
          </div>

          <h1 className="t-display mt-6">{t("app.login.title")}</h1>
          <p className="t-meta mt-1.5 text-muted-foreground">
            {t("app.login.intro")}
          </p>

          {/* Persistent live region: the banner appears INTO this element, which
              is what makes it announced rather than silently swapped in. */}
          <div className="mt-4 space-y-3" aria-live="assertive" aria-atomic="true">
            {notice && (
              <AlertBanner tone="info" title={notice} role="status" />
            )}
            {error && (
              <AlertBanner
                tone="danger"
                role="alert"
                title={t("app.login.couldNotSignIn")}
                icon={LogIn}
              >
                {/* Referenced by both fields via aria-describedby, so the reason
                    the submit failed travels with the inputs, not just the banner. */}
                <span id="silos-login-error">{error}</span>
              </AlertBanner>
            )}
          </div>

          <form onSubmit={onSubmit} noValidate className="mt-5 space-y-4">
            <div className="space-y-1.5">
              <label
                htmlFor="silos-username"
                className="t-label block text-muted-foreground"
              >
                {t("app.login.username")}
              </label>
              <Input
                id="silos-username"
                name="username"
                ref={usernameRef}
                // Focus lands here on arrival: there is nothing to read before
                // this, and it is the first field of the only form on the page.
                autoFocus
                autoComplete="username"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                required
                disabled={busy}
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                aria-invalid={error ? true : undefined}
                aria-describedby={error ? "silos-login-error" : undefined}
                className="h-10"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="silos-password"
                className="t-label block text-muted-foreground"
              >
                {t("app.login.password")}
              </label>
              <div className="relative">
                <Input
                  id="silos-password"
                  name="password"
                  ref={passwordRef}
                  type={showPassword ? "text" : "password"}
                  autoComplete="current-password"
                  required
                  disabled={busy}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? "silos-login-error" : undefined}
                  className="h-10 pr-10"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-pressed={showPassword}
                  aria-label={showPassword ? t("app.login.hidePassword") : t("app.login.showPassword")}
                  className={cn(
                    "absolute right-1 top-1/2 flex h-8 w-8 -translate-y-1/2 items-center justify-center",
                    "rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  )}
                >
                  {showPassword ? (
                    <EyeOff className="h-4 w-4" aria-hidden />
                  ) : (
                    <Eye className="h-4 w-4" aria-hidden />
                  )}
                </button>
              </div>
            </div>

            <Button type="submit" disabled={busy} className="h-10 w-full">
              {busy ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
                  {t("app.login.signingIn")}
                </>
              ) : (
                <>
                  <LogIn aria-hidden />
                  {t("app.login.submit")}
                </>
              )}
            </Button>
          </form>

          <p className="t-meta mt-4 flex items-start gap-1.5 text-muted-foreground">
            <ShieldCheck aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>
              {/* The duration is the backend's, and it is only stated when the
                  backend stated it. The "one hour" this replaced was a
                  constant in the client, quoted as though the server had
                  reported it. */}
              {sessionLifetime !== null ? (
                <>
                  {t("app.login.sessionWithDuration", {
                    duration: describeLifetime(sessionLifetime, t),
                  })}
                </>
              ) : (
                <>
                  {t("app.login.sessionWithoutDuration")}
                </>
              )}
            </span>
          </p>
        </div>

        {/* The two layers, named, so the sign-in screen reads as part of the
            product rather than as a generic auth wall. */}
        <ul className="mt-5 flex items-center justify-center gap-4 text-muted-foreground">
          <li className="t-label flex items-center gap-1.5">
            <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-layer-ops" />
            {t("app.login.layerOps")}
          </li>
          <li className="t-label flex items-center gap-1.5">
            <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-layer-gov" />
            {t("app.login.layerGov")}
          </li>
        </ul>
      </main>
    </div>
  );
}