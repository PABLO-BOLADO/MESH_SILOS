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
  label: string;
  /** One line, shown under the label on wide rails. */
  description: string;
  icon: React.ComponentType<{ className?: string }>;
}

export interface LayerDef {
  id: LayerId;
  /** Uppercase rail label. */
  label: string;
  /** Compact label for the mobile bar and the switcher. */
  short: string;
  /** The question this layer answers. Shown in the switcher's tooltip. */
  question: string;
  audience: string;
  items: NavItem[];
}

export const LAYERS: LayerDef[] = [
  {
    id: "ops",
    label: "Operations",
    short: "Operate",
    question: "Where are my data and what has been matched?",
    audience: "Data steward · Analyst",
    items: [
      {
        href: "/",
        label: "Overview",
        description: "KPIs and last weave",
        icon: Activity,
      },
      {
        href: "/silos",
        label: "Sources",
        description: "Registered silos",
        icon: Database,
      },
      {
        href: "/map",
        label: "Evidence map",
        description: "Interactive graph",
        icon: FileSearch,
      },
      {
        href: "/results",
        label: "Results",
        description: "Promoted crosswalk",
        icon: FileSpreadsheet,
      },
      {
        href: "/model",
        label: "Model",
        description: "Relationships & cardinality",
        icon: Network,
      },
      {
        href: "/review",
        label: "Review queue",
        description: "Accept or reject",
        icon: ListChecks,
      },
    ],
  },
  {
    id: "gov",
    label: "Governance",
    short: "Govern",
    question: "Can I prove this complies, and who decided what?",
    audience: "DPO · Compliance · Auditor",
    items: [
      {
        href: "/compliance",
        label: "Compliance",
        description: "RGPD · LOPDGDD · EU AI Act · ENS",
        icon: ShieldCheck,
      },
      {
        href: "/audit",
        label: "Audit log",
        description: "Signed decision trail",
        icon: ScrollText,
      },
      {
        href: "/artifacts",
        label: "Artefacts",
        description: "Downloadable outputs",
        icon: Sparkles,
      },
      {
        href: "/observability",
        label: "Observability",
        description: "Runs, failures, traces",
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
    label: "Knowledge Framework intake",
    description: "Project configuration",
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