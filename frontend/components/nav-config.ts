/**
 * Two-layer navigation model — the single source of truth for the MESH_SILOS
 * information architecture.
 *
 * MESH_SILOS has two genuinely different audiences:
 *
 *   Layer 1 — OPERATIONS ("where is my data and what got matched?")
 *     Data steward / analyst. Short flow, orientation by action, airy.
 *
 *   Layer 2 — GOVERNANCE ("can I prove this complies and who decided what?")
 *     Compliance officer / DPO / auditor. Read-only, orientation by evidence,
 *     dense, traceable.
 *
 * The split lives here rather than in `sidebar.tsx` so the topbar, the page
 * shell and the mobile drawer can all read the same model without duplicating
 * the route table.
 */

import type * as React from "react";
import {
  Activity,
  BarChart3,
  Database,
  FileSearch,
  FileSpreadsheet,
  ListChecks,
  Network,
  ScrollText,
  ShieldCheck,
  Sparkles,
  Workflow,
} from "lucide-react";

export type LayerId = "ops" | "gov";

export interface NavItem {
  href: string;
  /**
   * Catalogue keys, not strings.
   *
   * This module is the single source of truth for the information
   * architecture, and it used to hold the English strings too — which is why
   * the rail stayed in English when the page switched to Spanish: the strings
   * were never in the catalogue. `t()` is a hook, so it cannot be called here;
   * the keys travel and the component translates them when it renders.
   */
  labelKey: string;
  /** One line, shown under the label on wide rails. */
  descriptionKey: string;
  icon: React.ComponentType<{ className?: string }>;
}

export interface LayerDef {
  id: LayerId;
  /** Uppercase rail label. */
  labelKey: string;
  /** Compact label for the mobile bar and the switcher. */
  shortKey: string;
  /** The question this layer answers. Shown in the switcher's tooltip. */
  questionKey: string;
  audienceKey: string;
  items: NavItem[];
}

export const LAYERS: LayerDef[] = [
  {
    id: "ops",
    labelKey: "app.nav.layer.ops.label",
    shortKey: "app.nav.layer.ops.short",
    questionKey: "app.nav.layer.ops.question",
    audienceKey: "app.nav.layer.ops.audience",
    items: [
      {
        href: "/",
        labelKey: "app.nav.item.overview.label",
        descriptionKey: "app.nav.item.overview.description",
        icon: Activity,
      },
      {
        href: "/silos",
        labelKey: "app.nav.item.sources.label",
        descriptionKey: "app.nav.item.sources.description",
        icon: Database,
      },
      {
        href: "/map",
        labelKey: "app.nav.item.map.label",
        descriptionKey: "app.nav.item.map.description",
        icon: FileSearch,
      },
      {
        href: "/results",
        labelKey: "app.nav.item.results.label",
        descriptionKey: "app.nav.item.results.description",
        icon: FileSpreadsheet,
      },
      {
        href: "/model",
        labelKey: "app.nav.item.model.label",
        descriptionKey: "app.nav.item.model.description",
        icon: Network,
      },
      {
        href: "/review",
        labelKey: "app.nav.item.review.label",
        descriptionKey: "app.nav.item.review.description",
        icon: ListChecks,
      },
    ],
  },
  {
    id: "gov",
    labelKey: "app.nav.layer.gov.label",
    shortKey: "app.nav.layer.gov.short",
    questionKey: "app.nav.layer.gov.question",
    audienceKey: "app.nav.layer.gov.audience",
    items: [
      {
        href: "/compliance",
        labelKey: "app.nav.item.compliance.label",
        descriptionKey: "app.nav.item.compliance.description",
        icon: ShieldCheck,
      },
      {
        href: "/audit",
        labelKey: "app.nav.item.audit.label",
        descriptionKey: "app.nav.item.audit.description",
        icon: ScrollText,
      },
      {
        href: "/artifacts",
        labelKey: "app.nav.item.artifacts.label",
        descriptionKey: "app.nav.item.artifacts.description",
        icon: Sparkles,
      },
      {
        href: "/observability",
        labelKey: "app.nav.item.observability.label",
        descriptionKey: "app.nav.item.observability.description",
        icon: BarChart3,
      },
    ],
  },
];

/**
 * Routes that exist but do not belong to either primary layer. Kept as a
 * single always-visible utility entry in the rail footer so `/intake` stays
 * reachable without diluting either layer.
 */
export const SECONDARY_NAV: NavItem[] = [
  {
    href: "/intake",
    labelKey: "app.nav.item.intake.label",
    descriptionKey: "app.nav.item.intake.description",
    icon: Workflow,
  },
];

export function isItemActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

/**
 * The layer a route belongs to, or `null` when it belongs to neither primary
 * layer (e.g. /intake, or an unknown URL). Callers that need a guaranteed
 * layer use {@link layerForPath}.
 */
export function layerForPathOrNull(pathname: string): LayerDef | null {
  return (
    LAYERS.find((l) =>
      l.items.some((item) => isItemActive(pathname, item.href)),
    ) ?? null
  );
}

/**
 * Always resolves. Routes outside both layers (/intake, unknown URLs) fall back
 * to Operations: it is the layer an operator lands in, and the only one with
 * write actions.
 */
export function layerForPath(pathname: string): LayerDef {
  return layerForPathOrNull(pathname) ?? LAYERS[0];
}

export function navItemForPath(pathname: string): NavItem | undefined {
  for (const layer of LAYERS) {
    const hit = layer.items.find((item) => isItemActive(pathname, item.href));
    if (hit) return hit;
  }
  const secondary = SECONDARY_NAV.find((item) =>
    isItemActive(pathname, item.href),
  );
  return secondary;
}

/** Accent utilities per layer, kept here so no component re-implements them. */
export function layerAccentClasses(id: LayerId): {
  text: string;
  bg: string;
  softBg: string;
  border: string;
  rail: string;
} {
  return id === "ops"
    ? {
      text: "text-layer-ops",
      bg: "bg-layer-ops",
      softBg: "bg-layer-ops/10",
      border: "border-layer-ops/40",
      rail: "bg-layer-ops",
    }
    : {
      text: "text-layer-gov",
      bg: "bg-layer-gov",
      softBg: "bg-layer-gov/10",
      border: "border-layer-gov/40",
      rail: "bg-layer-gov",
    };
}