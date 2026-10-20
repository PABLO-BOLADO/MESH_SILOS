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

const NAMES: Record<Locale, string> = {
  en: "English",
  es: "Español",
};

export function LocaleSwitcher({ className }: { className?: string }) {
  const { locale, setLocale, t } = useI18n();
  const [announcement, setAnnouncement] = React.useState("");

  const choose = (next: Locale) => {
    setLocale(next);
    setAnnouncement(
      next === "en"
        ? t("app.language.changed")
        : t("app.language.changedTo", { language: NAMES[next] }),
    );
  };

  return (
    <div className={className}>
      <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Globe aria-hidden className="h-3.5 w-3.5" />
        <span className="sr-only sm:not-sr-only">{t("app.language.label")}</span>
        <select
          value={locale}
          onChange={(e) => choose(e.target.value as Locale)}
          aria-label={t("app.language.label")}
          className="rounded-md border border-hairline bg-surface-1 px-2 py-1 text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
        >
          <option value="en">English</option>
          <option value="es">Español</option>
        </select>
      </label>
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
    </div>
  );
}
