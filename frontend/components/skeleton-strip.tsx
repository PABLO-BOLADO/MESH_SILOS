"use client";

import * as React from "react";
import { motion } from "framer-motion";
import { cn } from "@/lib/utils";

/**
 * Props forwarded to `motion.div`.
 *
 * Framer redefines four of React's DOM handlers with its own signatures:
 * the pan handlers (`onDrag`, `onDragStart`, `onDragEnd`) take
 * `(event: MouseEvent | TouchEvent | PointerEvent, info: PanInfo)`, and
 * `onAnimationStart` takes an `AnimationDefinition` instead of a DOM
 * `AnimationEvent`. Both collide with React's `HTMLAttributes`.
 *
 * The skeleton is an `aria-hidden` decorative bar with no drag surface and
 * no animation state of its own — it has always dropped these four keys, so
 * they are now excluded at the type boundary instead of being cast away.
 */
type SkeletonProps = Omit<
  React.HTMLAttributes<HTMLDivElement>,
  "onDrag" | "onDragStart" | "onDragEnd" | "onAnimationStart"
>;

/**
 * Shimmer skeleton — a soft gradient bar that pulses while real
 * data is loading. Drop these in the same layout as the eventual
 * content so the page doesn't jump when it arrives.
 */
export function Skeleton({ className, ...rest }: SkeletonProps) {
  return (
    <motion.div
      aria-hidden="true"
      className={cn(
        "relative overflow-hidden rounded-md bg-muted",
        className,
      )}
      {...rest}
    >
      <motion.span
        aria-hidden
        className="absolute inset-0 bg-gradient-to-r from-transparent via-foreground/5 to-transparent"
        initial={{ x: "-100%" }}
        animate={{ x: "100%" }}
        transition={{
          repeat: Infinity,
          duration: 1.6,
          ease: "linear",
        }}
      />
    </motion.div>
  );
}

export function KpiSkeletonStrip() {
  return (
    <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
      {Array.from({ length: 5 }).map((_, i) => (
        <Skeleton key={i} className="h-24" />
      ))}
    </div>
  );
}

export function CardSkeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="rounded-lg border bg-card p-6 space-y-3">
      <Skeleton className="h-4 w-1/3" />
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className="h-3 w-full" />
      ))}
    </div>
  );
}

export function TableSkeleton({ rows = 5, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="rounded-lg border bg-card p-6 space-y-3">
      <div className="flex gap-4 pb-2 border-b">
        {Array.from({ length: cols }).map((_, i) => (
          <Skeleton key={i} className="h-3 flex-1" />
        ))}
      </div>
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="flex gap-4">
          {Array.from({ length: cols }).map((_, c) => (
            <Skeleton key={c} className="h-3 flex-1" />
          ))}
        </div>
      ))}
    </div>
  );
}
