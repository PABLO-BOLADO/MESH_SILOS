"use client";

import * as React from "react";
import { usePathname } from "next/navigation";
import { Topbar } from "@/components/topbar";
import { PageTransition } from "@/components/page-transition";
import { motion } from "framer-motion";

/**
 * Shell that wraps every route page in:
 *  - a sticky topbar
 *  - a route-keyed page transition
 *  - a fade-in container with padding
 *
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
}: {
  title: string;
  subtitle?: string;
  status?: { label: string; tone: "match" | "candidate" | "reduced" | "excluded" | "neutral" };
  showRunWeave?: boolean;
  children: React.ReactNode;
  padded?: boolean;
}) {
  const pathname = usePathname();
  return (
    <PageTransition routeKey={pathname}>
      <Topbar title={title} subtitle={subtitle} status={status} showRunWeave={showRunWeave} />
      <motion.div
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
        className={`flex-1 overflow-y-auto ${padded ? "p-6" : ""} space-y-6`}
      >
        {children}
      </motion.div>
    </PageTransition>
  );
}