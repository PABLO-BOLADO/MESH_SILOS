import * as React from "react";
import { cn } from "@/lib/utils";

/**
 * Shared "no data" and "not enough data" surfaces.
 *
 * Every page in the system resolves its empty case through this component so
 * an empty crosswalk and an empty audit log feel like the same product, and so
 * each one says what to DO next rather than just reporting absence.
 */

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className,
  compact = false,
}: {
  icon?: React.ComponentType<{ className?: string }>;
  title: string;
  description?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
  compact?: boolean;
}) {
  return (
    <div
      role="status"
      className={cn(
        "flex flex-col items-center justify-center rounded-lg border border-dashed border-hairline bg-surface-1/50 text-center",
        compact ? "gap-1.5 px-4 py-6" : "gap-2.5 px-6 py-12",
        className,
      )}
    >
      {Icon && (
        <Icon aria-hidden className={cn("text-muted-foreground/60", compact ? "h-5 w-5" : "h-8 w-8")} />
      )}
      <p className={cn("font-medium", compact ? "text-xs" : "text-sm")}>{title}</p>
      {description && (
        <p className="t-meta max-w-md text-muted-foreground">{description}</p>
      )}
      {action && <div className="mt-1.5">{action}</div>}
    </div>
  );
}

/** In-table variant — one cell spanning the table, keeps borders intact. */
export function EmptyRow({
  colSpan,
  title,
  description,
}: {
  colSpan: number;
  title: string;
  description?: React.ReactNode;
}) {
  return (
    <tr>
      <td colSpan={colSpan} className="p-0">
        <EmptyState compact title={title} description={description} className="m-3 border-0 bg-transparent" />
      </td>
    </tr>
  );
}