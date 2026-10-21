"use client";

/**
 * Two-layer rail.
 *
 * Decision — a SEGMENTED LAYER SWITCHER, not a 9-item stacked list.
 *
 * Rationale: the two audiences do not want different pages, they want a
 * different *ordering* of the same nine routes. Stacking all nine (the old
 * behaviour) makes a compliance officer scroll past five data-steward screens
 * before reaching the audit log, and makes a steward perceive a 9-step
 * pipeline that does not exist. A switcher caps the visible list at five items,
 * makes the audience model explicit before anything is read, and lets each
 * layer carry its own density. The route still wins on navigation, so a deep
 * link to /audit always opens with Governance already selected.
 *
 * Mobile previously had NO navigation at all (`hidden md:flex`). This file now
 * renders a sticky bar plus a modal drawer for < md.
 */

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowUpRight, Menu, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { Separator } from "@/components/ui/separator";
import { DataSourcePill } from "@/components/data-source-notice";
import { LocaleSwitcher } from "@/components/locale-switcher";
import { getAirGapState } from "@/lib/api";
import { SignOutButton } from "@/components/sign-out-button";
import { useI18n } from "@/lib/i18n";
import {
  LAYERS,
  SECONDARY_NAV,
  isItemActive,
  layerAccentClasses,
  layerForPathOrNull,
  type LayerDef,
  type LayerId,
} from "@/components/nav-config";

const STORAGE_KEY = "silos.layer";

function readStoredLayer(): LayerId | null {
  if (typeof window === "undefined") return null;
  try {
    const v = window.localStorage.getItem(STORAGE_KEY);
    return v === "ops" || v === "gov" ? v : null;
  } catch {
    return null;
  }
}

export function Sidebar() {
  const { t } = useI18n();
  const pathname = usePathname();
  const [drawerOpen, setDrawerOpen] = React.useState(false);
  const [storedLayer] = React.useState<LayerId | null>(readStoredLayer);
  const menuButtonRef = React.useRef<HTMLButtonElement>(null);
  const drawerRef = React.useRef<HTMLDivElement>(null);
  const closeButtonRef = React.useRef<HTMLButtonElement>(null);

  /**
   * Layer selection is PURELY DERIVED — no effect, no cascading render:
   *
   *   1. The route always wins by default, so a deep link to /audit opens on
   *      Governance and a deep link to / opens on Operations.
   *   2. An explicit switcher press overrides that, but only until the operator
   *      navigates: every nav link calls `onNavigate`, which clears the
   *      override so the destination route re-asserts its own layer.
   *   3. `storedLayer` (read once, lazily) only decides what a route that maps
   *      to no layer — /intake, unknown URLs — falls back to.
   */
  const [override, setOverride] = React.useState<LayerId | null>(null);
  const layer: LayerId =
    override ??
    layerForPathOrNull(pathname)?.id ??
    storedLayer ??
    "ops";
  const activeLayer: LayerDef = LAYERS.find((l) => l.id === layer) ?? LAYERS[0];

  const chooseLayer = React.useCallback((next: LayerId) => {
    setOverride(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      /* private mode — preference simply will not persist */
    }
  }, []);

  // Navigation re-asserts the route's layer. Done in the link's click handler
  // rather than in an effect so the drawer also closes on the same tap.
  const onNavigate = React.useCallback(() => {
    setOverride(null);
    setDrawerOpen(false);
  }, []);

  // Drawer: escape to close, scroll lock, focus in / back out.
  React.useEffect(() => {
    if (!drawerOpen) return;

    const menuButton = menuButtonRef.current;
    const previouslyFocused = document.activeElement as HTMLElement | null;
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden";
    closeButtonRef.current?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        setDrawerOpen(false);
        return;
      }
      if (e.key !== "Tab") return;
      // Minimal focus trap: keep Tab inside the drawer.
      const root = drawerRef.current;
      if (!root) return;
      const focusables = Array.from(
        root.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input, select, textarea, [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((el) => el.offsetParent !== null);
      if (focusables.length === 0) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("keydown", onKeyDown, true);
      document.body.style.overflow = overflow;
      (previouslyFocused ?? menuButton)?.focus?.();
    };
  }, [drawerOpen]);

  return (
    <>
      {/* ---------------------------------------------------------------- *
       * Mobile bar (< md) — the navigation that used to be missing entirely.
       * ---------------------------------------------------------------- */}
      <div className="md:hidden">
        <div className="sticky top-0 z-40 flex h-14 items-center gap-2 border-b bg-background/95 px-3 backdrop-blur-sm">
          <button
            ref={menuButtonRef}
            type="button"
            onClick={() => setDrawerOpen(true)}
            aria-expanded={drawerOpen}
            aria-haspopup="dialog"
            aria-label={t("app.components.openNav")}
            className={cn(
              "inline-flex h-9 w-9 items-center justify-center rounded-md border border-hairline",
              "bg-surface-2 transition-colors hover:bg-surface-3",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
            )}
          >
            <Menu className="h-4 w-4" aria-hidden />
          </button>

          <div className="flex min-w-0 flex-1 flex-col">
            <span className="t-label truncate">MESH_SILOS</span>
            <span className="t-mono truncate text-muted-foreground">
              {t(activeLayer.shortKey)}
            </span>
          </div>

          <DataSourcePill className="max-w-[45%] shrink-0" />
        </div>
      </div>

      {/* Modal drawer for < md. */}
      <AnimatePresence>
        {drawerOpen && (
          <div className="md:hidden">
            <motion.button
              type="button"
              aria-label={t("app.components.closeNav")}
              onClick={() => setDrawerOpen(false)}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.18 }}
              className="fixed inset-0 z-50 cursor-default bg-foreground/40 backdrop-blur-[2px]"
            />
            <motion.div
              ref={drawerRef}
              role="dialog"
              aria-modal="true"
              aria-label={t("app.components.siteNav")}
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ type: "spring", stiffness: 320, damping: 34 }}
              className="fixed inset-y-0 left-0 z-50 flex w-[86vw] max-w-[19rem] flex-col border-r bg-card shadow-pop"
            >
              <div className="flex h-14 shrink-0 items-center justify-between gap-2 border-b px-4">
                <span className="t-label">Navigation</span>
                <button
                  ref={closeButtonRef}
                  type="button"
                  onClick={() => setDrawerOpen(false)}
                  aria-label={t("app.components.closeNav")}
                  className={cn(
                    "inline-flex h-8 w-8 items-center justify-center rounded-md",
                    "transition-colors hover:bg-accent",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
                  )}
                >
                  <X className="h-4 w-4" aria-hidden />
                </button>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto">
                <RailBody
                  layer={layer}
                  onChooseLayer={chooseLayer}
                  onNavigate={onNavigate}
                  pathname={pathname}
                  layoutScope="drawer"
                />
              </div>
            </motion.div>
          </div>
        )}
      </AnimatePresence>

      {/* ---------------------------------------------------------------- *
       * Desktop rail (>= md)
       * ---------------------------------------------------------------- */}
      <aside
        aria-label={t("app.components.primary")}
        className="sticky top-0 hidden h-screen w-[16.5rem] shrink-0 flex-col border-r bg-card md:flex"
      >
        <div className="flex h-14 shrink-0 items-center gap-2.5 border-b px-4">
          <span
            aria-hidden
            className="flex h-8 w-8 items-center justify-center rounded-md bg-primary text-sm font-bold text-primary-foreground"
          >
            S
          </span>
          <div className="flex min-w-0 flex-col">
            <span className="t-label">MESH_SILOS</span>
            <span className="t-mono truncate text-muted-foreground">
              {t("app.components.tagline")}
            </span>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto">
          <RailBody
            layer={layer}
            onChooseLayer={chooseLayer}
            onNavigate={onNavigate}
            pathname={pathname}
            layoutScope="rail"
          />
        </div>
      </aside>
    </>
  );
}

/* -------------------------------------------------------------------------- */

interface RailBodyProps {
  layer: LayerId;
  onChooseLayer: (next: LayerId) => void;
  /** Called on every nav link activation: clears the switcher override so the
   *  destination route re-asserts its own layer, and closes the drawer. */
  onNavigate: () => void;
  pathname: string;
  layoutScope: "rail" | "drawer";
}

function RailBody({
  layer,
  onChooseLayer,
  onNavigate,
  pathname,
  layoutScope,
}: RailBodyProps) {
  const active = LAYERS.find((l) => l.id === layer) ?? LAYERS[0];
  const accent = layerAccentClasses(active.id);

  // The air-gap line in the footer used to be a hardcoded string. It is
  // now the one value on this rail that is fetched rather than asserted,
  // and it has three states rather than two: true, false, and "could not
  // be measured". Polled on a timer because the rail outlives any single
  // page's data and is visible on every route.
  const [airGap, setAirGap] = React.useState<boolean | null>(null);
  React.useEffect(() => {
    let cancelled = false;
    const check = () => {
      getAirGapState().then((v) => {
        if (!cancelled) setAirGap(v);
      });
    };
    check();
    const t = setInterval(check, 30_000);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, []);
  const activeIndicatorId =
    layoutScope === "rail" ? "nav-active-rail" : "nav-active-drawer";
  const { t } = useI18n();

  return (
    <div className="flex min-h-full flex-col">
      <nav aria-label={t("app.components.workspace")} className="px-3 pt-4">
        {/* Layer switcher — the whole point of the redesign. */}
        <div
          role="group"
          aria-label={t("app.components.workspaceLayer")}
          className="relative grid grid-cols-2 gap-1 rounded-lg bg-surface-1 p-1"
        >
          {LAYERS.map((l) => {
            const selected = l.id === layer;
            const a = layerAccentClasses(l.id);
            return (
              <button
                key={l.id}
                type="button"
                onClick={() => onChooseLayer(l.id)}
                aria-pressed={selected}
                title={`${t(l.labelKey)} — ${t(l.questionKey)}`}
                className={cn(
                  "relative isolate rounded-md px-2 py-1.5 text-xs font-semibold transition-colors",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-surface-1",
                  selected ? cn("text-foreground") : "text-muted-foreground hover:text-foreground",
                )}
              >
                {selected && (
                  <motion.span
                    layoutId={`layer-pill-${layoutScope}`}
                    transition={{ type: "spring", stiffness: 380, damping: 32 }}
                    className={cn(
                      "absolute inset-0 -z-10 rounded-md bg-surface-3 shadow-panel",
                      a.border,
                      "border",
                    )}
                  />
                )}
                <span className="flex items-center justify-center gap-1.5">
                  <span
                    aria-hidden
                    className={cn(
                      "h-1.5 w-1.5 shrink-0 rounded-full",
                      selected ? a.bg : "bg-muted-foreground/40",
                    )}
                  />
                  {t(l.labelKey)}
                </span>
              </button>
            );
          })}
        </div>

        {/* The question this layer answers — makes the split legible without
            reading a single nav item. */}
        <p className="mt-3 px-1 text-[11px] leading-snug text-muted-foreground">
          <span className="font-semibold text-foreground">{t(active.audienceKey)}</span>
          <br />
          {t(active.questionKey)}
        </p>
      </nav>

      <nav
        aria-label={t("app.components.navSections", { layer: t(active.labelKey) })}
        className="mt-4 flex-1 px-3"
      >
        <ul className="space-y-0.5">
          {active.items.map((item) => {
            const isActive = isItemActive(pathname, item.href);
            const Icon = item.icon;
            return (
              <li key={item.href}>
                <Link
                  href={item.href}
                  onClick={onNavigate}
                  prefetch={false}
                  aria-current={isActive ? "page" : undefined}
                  className={cn(
                    "group relative flex items-start gap-2.5 rounded-md py-2 pl-3 pr-2 transition-colors",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card",
                    isActive
                      ? "bg-surface-3 font-medium text-foreground shadow-panel"
                      : "text-muted-foreground hover:bg-surface-1 hover:text-foreground",
                  )}
                >
                  {isActive && (
                    <motion.span
                      layoutId={activeIndicatorId}
                      transition={{ type: "spring", stiffness: 340, damping: 30 }}
                      aria-hidden
                      className={cn(
                        "absolute inset-y-1 left-0 w-[3px] rounded-r-full",
                        accent.rail,
                      )}
                    />
                  )}
                  <Icon
                    aria-hidden
                    className={cn(
                      "mt-0.5 h-4 w-4 shrink-0",
                      isActive ? accent.text : "text-muted-foreground",
                    )}
                  />
                  <span className="flex min-w-0 flex-col">
                    <span className="truncate text-sm leading-tight">
                      {t(item.labelKey)}
                    </span>
                    <span className="truncate text-[11px] leading-tight text-muted-foreground">
                      {t(item.descriptionKey)}
                    </span>
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="mt-4 px-3">
        <Separator />
        <ul className="space-y-0.5 py-3">
          {SECONDARY_NAV.map((item) => {
            const isActive = isItemActive(pathname, item.href);
            const Icon = item.icon;
            return (
              <li key={item.href}>
                <Link
                  href={item.href}
                  onClick={onNavigate}
                  prefetch={false}
                  aria-current={isActive ? "page" : undefined}
                  className={cn(
                    "flex items-center gap-2 rounded-md px-2 py-1.5 text-xs transition-colors",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card",
                    isActive
                      ? "bg-surface-3 font-medium text-foreground"
                      : "text-muted-foreground hover:bg-surface-1 hover:text-foreground",
                  )}
                >
                  <Icon aria-hidden className="h-3.5 w-3.5 shrink-0" />
                  <span className="truncate">{t(item.labelKey)}</span>
                  <ArrowUpRight aria-hidden className="ml-auto h-3 w-3 opacity-50" />
                </Link>
              </li>
            );
          })}
        </ul>
      </div>

      <div className="mt-auto space-y-2 border-t px-3 py-3">
        <DataSourcePill className="w-full" />
        {/* Rendered here because RailBody is shared by the desktop rail and the
            < md drawer, so one button covers every breakpoint where the rail is
            reachable at all. */}
        <SignOutButton />
        {/* The language, in the rail, because the rail is the one piece of the
            chrome that is on every route: a reader who wants the interface in
            another language should not have to find a control for it. */}
        <LocaleSwitcher className="w-full" />
        <dl className="grid grid-cols-2 gap-x-2 gap-y-1 text-[11px]">
          <dt className="text-muted-foreground">{t("app.components.airGap")}</dt>
          {/* Measured, never asserted. This used to render the literal
              string "enforced" in the match-green, which is a compliance
              claim no code was making: with MESH_ALLOW_NETWORK=1 the
              backend reports air_gap_enforced=false and probe().blocked is
              false, and the rail still said enforced. The compliance page
              next door binds to the same field correctly; this one did
              not.

              `null` is "not measured" -- backend down, unauthenticated, or
              an error -- and it is rendered as such. There is deliberately
              no branch that shows the good state when the answer is
              unknown. */}
          <dd
            className={cn(
              "text-right font-medium",
              airGap === true && "text-[var(--match)]",
              airGap === false && "text-destructive",
              airGap === null && "text-muted-foreground",
            )}
          >
            {airGap === true
              ? t("app.components.enforced")
              : airGap === false
                ? t("app.components.notEnforced")
                : t("app.components.unverified")}
          </dd>
          <dt className="text-muted-foreground">{t("app.components.licence")}</dt>
          <dd className="t-mono text-right">EUPL-1.2</dd>
        </dl>
      </div>
    </div>
  );
}