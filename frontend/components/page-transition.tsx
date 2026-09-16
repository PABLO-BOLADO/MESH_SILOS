"use client";

import * as React from "react";
import { motion } from "framer-motion";

/**
 * Wrap page content to fade-in / fade-out + 8px slide on
 * route change. The page identifier is the pathname so each
 * route gets a fresh mount animation.
 */
export function PageTransition({ children, routeKey }: { children: React.ReactNode; routeKey: string }) {
  return (
    <motion.div
      key={routeKey}
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -4 }}
      transition={{ duration: 0.32, ease: [0.22, 1, 0.36, 1] }}
      className="flex-1 flex flex-col min-w-0"
    >
      {children}
    </motion.div>
  );
}

/**
 * Stagger children entering the page. Used on the KPI strip and
 * the recent-runs table so they don't pop in at once.
 */
export const staggerContainer = {
  hidden: { opacity: 0 },
  show: {
    opacity: 1,
    transition: { staggerChildren: 0.05, delayChildren: 0.05 },
  },
};

export const staggerItem = {
  hidden: { opacity: 0, y: 10 },
  show: {
    opacity: 1,
    y: 0,
    transition: { type: "spring", stiffness: 260, damping: 24 },
  },
};
