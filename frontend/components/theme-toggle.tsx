"use client";

import * as React from "react";
import { Moon, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

/**
 * next-themes resolves `theme` from localStorage during the first client
 * render, so the server HTML (defaultTheme="light") and the client render can
 * disagree. That has to be papered over without touching the DOM, so the
 * "have we hydrated yet" answer is *derived* during render instead of being
 * mirrored into state from an effect: `getServerSnapshot` drives the hydration
 * pass, `getSnapshot` drives every render after it. Nothing external changes,
 * so `subscribe` has nothing to listen to.
 */
function useHydrated(): boolean {
  return React.useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  );
}

export function ThemeToggle() {
  const { t } = useI18n();
  const { setTheme, theme } = useTheme();
  const hydrated = useHydrated();

  return (
    <Button
      variant="ghost"
      size="icon"
      aria-label={t("app.components.toggleTheme")}
      onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
    >
      {hydrated ? (
        theme === "dark" ? (
          <Sun className="h-4 w-4" />
        ) : (
          <Moon className="h-4 w-4" />
        )
      ) : (
        <Sun className="h-4 w-4 opacity-50" />
      )}
    </Button>
  );
}