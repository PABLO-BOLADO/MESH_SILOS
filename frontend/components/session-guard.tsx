"use client";

/**
 * Client-side session guard, and the owner of the authenticated app chrome.
 *
 * WHY CLIENT-SIDE AND NOT `middleware.ts`: MESH_SILOS is built with
 * `output: "export"` and the resulting `out/` directory is mounted by Starlette
 * (`silos/launcher.py::_mount_static`). There is no Next.js server process in
 * production, so middleware would never run — it would be dead code that only
 * worked under `next dev`. A real gate therefore has to live in the client.
 * The honest consequence, stated plainly: this protects the *UI*, not the
 * data. The enforcement point is and remains `get_principal` in
 * `mesh_silos/backend/app.py`, which rejects every request without a valid token. All this
 * guard does is stop MESH_SILOS from showing a signed-out operator a dashboard full
 * of fixtures, and stop it rendering one frame before it navigates away.
 *
 * Two things it deliberately does not do:
 *  - it does not fetch anything to validate the token (the first real request
 *    does that, and a 401 ends the session — see `lib/api.ts`);
 *  - it does not try to be clever about the `next` parameter, beyond refusing
 *    to follow a value that would send the operator back to /login.
 */

import * as React from "react";
import { usePathname, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { decideRoute, isPublicPath, loginUrl, readToken, subscribeToken } from "@/lib/auth";
import { Sidebar } from "@/components/sidebar";
import { useI18n } from "@/lib/i18n";

export function SessionGuard({ children }: { children: React.ReactNode }) {
  const { t } = useI18n();
  const pathname = usePathname() ?? "/";
  const router = useRouter();

  const [token, setToken] = React.useState<string | null>(null);
  // Starts false so the FIRST render cannot mount a data page. A guard that
  // rendered children and then redirected would flash demo fixtures at a
  // signed-out operator — the exact failure this whole feature exists to stop.
  const [checked, setChecked] = React.useState(false);

  // Read once on mount, then stay in sync.
  //
  // v0.7.3 — this used to follow only the HTML `storage` event, which by
  // specification never fires in the tab that performed the write. A real
  // browser run then showed a successful `POST /api/auth/token` followed by
  // an immediate bounce back to /login with a valid token in storage, on
  // roughly 72% of sign-ins: the login page wrote the token, `router.replace`
  // was a soft navigation, the root layout never remounted, and this guard
  // still believed the token was null. `subscribeToken` is the same-tab
  // counterpart; the `storage` listener is kept for the cross-tab case.
  React.useEffect(() => {
    const sync = () => {
      setToken(readToken());
      setChecked(true);
    };
    sync();
    const unsubscribe = subscribeToken(sync);
    window.addEventListener("storage", sync);
    return () => {
      unsubscribe();
      window.removeEventListener("storage", sync);
    };
  }, []);

  const publicRoute = isPublicPath(pathname);

  // No login in the default flow, so a credential-less operator is NOT signed
  // out and must not be sent to /login -- that page asks for a password the
  // deployment never wanted in the first place.
  //
  // This does not ask the backend which mode it is in, and that is deliberate.
  // The one endpoint that could answer is `/version`, which is public and
  // unauthenticated, and the repo has a whole gate (`test_disclosure_bounds`,
  // `test_f7_exposure`) holding those payloads minimal precisely so a
  // host or user identity cannot leak to whoever asks. So the guard does not
  // pre-emptively learn the mode: in `MESH_AUTH_MODE=local` the first data
  // request answers 401 and `lib/api.ts` ends the session, which is exactly
  // what already happened before this change. Adding a field to a public
  // endpoint to make a redirect prettier is the wrong trade.
  const demandsToken = false;

  React.useEffect(() => {
    if (!checked || publicRoute || !demandsToken) return;
    if (decideRoute(token, pathname) !== "redirect-to-login") return;
    router.replace(loginUrl({ next: pathname }));
  }, [checked, token, pathname, publicRoute, demandsToken, router]);

  /**
   * Focus handoff. After leaving /login the operator has just authenticated, and
   * a client-side navigation leaves focus on a `<button>` that no longer exists —
   * so a screen reader would be dropped at the top of the document. `<main>`
   * carries `tabIndex={-1}` for exactly this.
   */
  const wasPublic = React.useRef<boolean | null>(null);
  React.useEffect(() => {
    const previous = wasPublic.current;
    wasPublic.current = publicRoute;
    if (previous === true && !publicRoute) {
      document.getElementById("main")?.focus();
    }
  }, [publicRoute]);

  // A public route never depends on the token check, so it renders straight
  // away — otherwise the login screen would flash a "checking" splash for one
  // frame before the form appeared.
  if (publicRoute) return <>{children}</>;
  if (!checked) return <SessionSplash label={t("app.components.checkingSession")} />;
  if (demandsToken && !token)
    return <SessionSplash label={t("app.components.redirectingToSignIn")} />;

  return (
    <>
      <a href="#main" className="skip-link">
        {t("app.components.skipToMain")}
      </a>

      {/* Column on mobile so the sub-md nav bar sits above <main>;
          row from md so the rail sits beside it. */}
      <div className="flex min-h-screen flex-col md:flex-row">
        <Sidebar />
        <main
          id="main"
          tabIndex={-1}
          className="flex min-w-0 flex-1 flex-col focus:outline-none"
        >
          {children}
        </main>
      </div>
    </>
  );
}

/**
 * Shown while the token check runs and while the redirect is in flight. It is a
 * `status` region, not a decorative spinner, so the wait is announced once.
 */
function SessionSplash({ label }: { label: string }) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex min-h-screen items-center justify-center px-4"
    >
      <span className="t-meta flex items-center gap-2 text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
        {label}
      </span>
    </div>
  );
}