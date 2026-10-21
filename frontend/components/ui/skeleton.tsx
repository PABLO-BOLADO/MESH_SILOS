import * as React from "react";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

/**
 * Shimmer placeholder. Two variants so loading states can be composed to match
 * the shape of the content that replaces them:
 *   text — an inset bar for lines of copy / table cells
 *   block — a filled region for charts, graph canvases, images
 * `prefers-reduced-motion` freezes the sweep via globals.css.
 */

function Skeleton({
  className,
  variant = "text",
  ...props
}: React.HTMLAttributes<HTMLDivElement> & {
  variant?: "text" | "block";
}) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        "relative overflow-hidden bg-surface-1",
        variant === "text" ? "h-3 rounded-sm" : "rounded-md",
        className,
      )}
      {...props}
    >
      <span
        className="absolute inset-0 -translate-x-full bg-gradient-to-r from-transparent via-foreground/[0.06] to-transparent motion-safe:animate-[silos-shimmer_1.6s_linear_infinite]"
      />
    </div>
  );
}

/** N stacked text lines, last one shorter — the classic "paragraph" placeholder. */
function SkeletonText({
  lines = 3,
  className,
  ...props
}: { lines?: number; className?: string } & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={cn("space-y-2", className)} {...props}>
      {Array.from({ length: Math.max(1, lines) }).map((_, i) => (
        <Skeleton
          key={i}
          className={i === Math.max(1, lines) - 1 ? "w-2/3" : "w-full"}
        />
      ))}
    </div>
  );
}

/** Header + rows placeholder sized for the dense governance tables. */
function SkeletonTable({
  rows = 5,
  cols = 4,
  className,
  ...props
}: { rows?: number; cols?: number; className?: string } & React.HTMLAttributes<HTMLDivElement>) {
  const { t } = useI18n();
  return (
    <div
      role="status"
      aria-label={t("app.components.loadingData")}
      className={cn("space-y-2.5", className)}
      {...props}
    >
      <span className="sr-only">Loading…</span>
      <div className="flex gap-3">
        {Array.from({ length: cols }).map((_, c) => (
          <Skeleton key={`h-${c}`} className="h-2.5 flex-1" />
        ))}
      </div>
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="flex gap-3">
          {Array.from({ length: cols }).map((_, c) => (
            <Skeleton key={`r-${r}-${c}`} className="flex-1" />
          ))}
        </div>
      ))}
    </div>
  );
}

export { Skeleton, SkeletonText, SkeletonTable };