"use client";

/**
 * Sign out.
 *
 * Order of operations matters here and is the whole point of the component:
 * the local session is torn down **unconditionally**, including when the
 * server-side revoke fails. A backend that is down, air-gapped or already
 * unreachable must not leave the operator holding a live token in their
 * browser because "the logout call did not return 200".
 *
 * If the revoke does fail, the operator is told so on the login screen rather
 * than being left to assume the token died — for a tool that handles
 * personal data, a false impression of revocation is worse than an honest
 * caveat.
 */

import * as React from "react";
import { Loader2, LogOut } from "lucide-react";
import { Button } from "@/components/ui/button";
import { logout } from "@/lib/api";
import { endSession } from "@/lib/auth";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

export function SignOutButton({ className }: { className?: string }) {
  const { t } = useI18n();
  const [busy, setBusy] = React.useState(false);

  const onClick = async () => {
    if (busy) return;
    setBusy(true);

    let revoked = true;
    try {
      await logout();
    } catch {
      revoked = false;
    }

    // `endSession` clears the token and navigates away, so `busy` is never
    // reset — this is the end of the component either way.
    endSession(revoked ? "signed-out" : "revoke-failed");
  };

  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      onClick={onClick}
      disabled={busy}
      className={cn("h-8 w-full justify-start gap-2 px-2 text-xs", className)}
    >
      {busy ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
      ) : (
        <LogOut className="h-3.5 w-3.5" aria-hidden />
      )}
      {busy ? t("app.components.signingOut") : t("app.components.signOut")}
    </Button>
  );
}