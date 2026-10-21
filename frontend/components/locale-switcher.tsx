"use client";

/**
 * The language switcher.
 *
 * It is a real `<select>`, not a custom menu: a language is a **setting**,
 * and a setting that works with the keyboard, with a screen reader and
 * without a pointer is a setting that works. The choice is announced, and the
 * announcement says which language was chosen — in that language.
 */
import * as React from "react";

import { Globe } from "lucide-react";

import { useI18n } from "@/lib/i18n";
import type { Locale } from "@/lib/i18n";

export function LocaleSwitcher({ className }: { className?: string }) {
  const { locale, setLocale, announcement, t } = useI18n();

  return (
    <div className={className}>
      <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Globe aria-hidden className="h-3.5 w-3.5" />
        <span className="sr-only sm:not-sr-only">{t("app.language.label")}</span>
        <select
          value={locale}
          onChange={(e) => setLocale(e.target.value as Locale)}
          aria-label={t("app.language.label")}
          className="rounded-md border border-hairline bg-surface-1 px-2 py-1 text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
        >
          <option value="en">English</option>
          <option value="es">Español</option>
        </select>
      </label>
      {/*
        The announcement comes from the store, because the switch is not
        instantaneous: the Spanish catalogue is a chunk that has to arrive
        first, and the announcement belongs to the moment the language really
        changed, not to the moment the box was ticked.

        `role="status"` rather than `aria-live="polite"`: a status region is
        a polite live region, and it says the same thing. The difference that
        matters is the **shape**: this region sits in the rail, which is the
        first thing in the document, and a page can carry more than one live
        region. The map's own region — the one that says what the keyboard
        cursor is on — is the one a tool should find when it looks for the
        map's voice, and a rail that announces a language change should not
        be the first region it finds.
      */}
      <p role="status" className="sr-only">
        {announcement}
      </p>
    </div>
  );
}
