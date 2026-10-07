"use client";

import * as React from "react";
import { motion } from "framer-motion";
import { Card, CardContent } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { CountUp } from "@/components/count-up";
import type { LucideIcon } from "lucide-react";

type Tone = "match" | "candidate" | "neutral" | "reduced" | "excluded";

interface KpiCardProps {
  label: string;
  value: number | string;
  hint?: string;
  icon?: LucideIcon;
  tone?: Tone;
  /** Suffix for the count-up (e.g. "%") */
  suffix?: string;
  /** Prefix for the count-up (e.g. "€") */
  prefix?: string;
  /** Decimals for the count-up */
  decimals?: number;
}

const toneClasses: Record<Tone, string> = {
  match: "text-[var(--match)]",
  // See globals.css: the light --candidate is a FILL (it backs --on-candidate)
  // and measured 1.89:1 as text on --surface-2. The -ink token keeps the hue.
  candidate: "text-[var(--candidate-ink)]",
  reduced: "text-[var(--reduced)]",
  excluded: "text-[var(--excluded)]",
  neutral: "text-foreground",
};

export function KpiCard({ label, value, hint, icon: Icon, tone = "neutral", suffix, prefix, decimals }: KpiCardProps) {
  const numeric = typeof value === "number";
  return (
    <motion.div
      whileHover={{ y: -2, scale: 1.01 }}
      whileTap={{ scale: 0.99 }}
      transition={{ type: "spring", stiffness: 320, damping: 22 }}
    >
      <Card className="overflow-hidden relative">
        <CardContent className="p-4 space-y-1.5">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span className="font-medium uppercase tracking-wide">{label}</span>
            {Icon && (
              <motion.span
                initial={{ opacity: 0, rotate: -20 }}
                animate={{ opacity: 1, rotate: 0 }}
                transition={{ delay: 0.1, type: "spring", stiffness: 200, damping: 18 }}
              >
                <Icon className={cn("h-4 w-4", toneClasses[tone])} />
              </motion.span>
            )}
          </div>
          <motion.div
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
            className={cn("text-2xl font-semibold tabular-nums", toneClasses[tone])}
          >
            {numeric ? (
              <CountUp value={value as number} suffix={suffix} prefix={prefix} decimals={decimals} />
            ) : (
              `${prefix ?? ""}${value}${suffix ?? ""}`
            )}
          </motion.div>
          {hint && (
            <div className="text-[11px] text-muted-foreground">{hint}</div>
          )}
        </CardContent>
      </Card>
    </motion.div>
  );
}
