"use client";

/**
 * Shell that wraps a route page in:
 *  - the sticky topbar (which carries the persistent backend banner)
 *  - a route-keyed page transition
 *  - a container whose padding and rhythm follow the ACTIVE LAYER
 *
 * Density is derived from the route, not passed in, so a page cannot silently
 * end up with the wrong rhythm:
 *   Operations -> generous padding, wide gaps, room to breathe
 *   Governance -> tighter padding, smaller gaps, maximises rows above the fold
 */

import * as React from "react";
import { usePathname } from "next/navigation";
import { Topbar } from "@/components/topbar";
import { PageTransition } from "@/components/page-transition";
import { RouteHealthNote } from "@/components/route-health";
import { motion } from "framer-motion";
import { cn } from "@/lib/utils";
import { layerForPath } from "@/components/nav-config";

/**
 * Use:
 *   <PageShell title="…" subtitle="…"><div>…</div></PageShell>
 */
export function PageShell({
  title,
  subtitle,
  status,
  showRunWeave = true,
  children,
  padded = true,
  eyebrow,
  /** Override the layer-derived rhythm when a page is a special case. */
  density,
  reads,
  readLabels,
}: {
  title: string;
  subtitle?: string;
  status?: {
    label: string;
    tone: "match" | "candidate" | "reduced" | "excluded" | "neutral";
  };
  showRunWeave?: boolean;
  children: React.ReactNode;
  padded?: boolean;
  eyebrow?: string;
  density?: "airy" | "dense";
  /**
   * The API endpoints this page draws from, declared by the page itself.
   *
   * The shell owns the honesty banner on purpose. It used to be left to each
   * page, and one page of twelve took it: a declared prop cannot be forgotten
   * by a route that never had to remember anything, and the pages that did
   * remember it did it four different ways.
   */
  reads?: readonly string[];
  /** Reader-facing names for an endpoint, when the default is not the right word. */
  readLabels?: Record<string, string>;
}) {
  const pathname = usePathname();
  const layer = layerForPath(pathname);
  const mode = density ?? (layer.id === "gov" ? "dense" : "airy");

  return (
    <PageTransition routeKey={pathname}>
      <Topbar
        title={title}
        subtitle={subtitle}
        status={status}
        showRunWeave={showRunWeave}
        eyebrow={eyebrow}
      />
      <motion.div
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
        className={cn(
          "min-w-0 flex-1",
          padded &&
            (mode === "airy"
              ? "space-y-6 p-4 sm:p-6 lg:space-y-8 lg:p-8"
              : "space-y-4 p-4 sm:p-5"),
        )}
      >
        {reads && reads.length > 0 && (
          <RouteHealthNote
            reads={reads}
            labels={readLabels}
            className={cn("mb-4", !padded && "px-4 pt-4 sm:px-6 sm:pt-6")}
          />
        )}
        {children}
      </motion.div>
    </PageTransition>
  );
}