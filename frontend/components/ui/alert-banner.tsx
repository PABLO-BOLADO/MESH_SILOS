import * as React from "react";
import { AlertTriangle, CheckCircle2, Info, ShieldAlert } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * In-flow banner. Used for durable, non-transient notices — the opposite of a
 * toast: nothing here disappears on a timer.
 */

export type AlertTone = "info" | "attention" | "danger" | "success";

const TONE: Record<
  AlertTone,
  { wrap: string; rail: string; icon: React.ComponentType<{ className?: string }> }
> = {
  info: {
    wrap: "bg-surface-1 text-muted-foreground",
    rail: "bg-info",
    icon: Info,
  },
  attention: {
    wrap: "bg-attention/[0.10] text-foreground",
    rail: "bg-attention",
    icon: AlertTriangle,
  },
  danger: {
    wrap: "bg-destructive/[0.08] text-foreground",
    rail: "bg-destructive",
    icon: ShieldAlert,
  },
  success: {
    wrap: "bg-match/[0.10] text-foreground",
    rail: "bg-match",
    icon: CheckCircle2,
  },
};

export function AlertBanner({
  tone = "info",
  title,
  children,
  icon,
  action,
  className,
  role = "status",
}: {
  tone?: AlertTone;
  title?: React.ReactNode;
  children?: React.ReactNode;
  icon?: React.ComponentType<{ className?: string }>;
  action?: React.ReactNode;
  className?: string;
  role?: "status" | "alert";
}) {
  const t = TONE[tone];
  const Icon = icon ?? t.icon;

  return (
    <div
      role={role}
      className={cn(
        "relative overflow-hidden rounded-lg border border-hairline",
        t.wrap,
        className,
      )}
    >
      <span aria-hidden className={cn("absolute inset-y-0 left-0 w-[3px]", t.rail)} />
      <div className="flex flex-wrap items-start gap-x-3 gap-y-2 py-2.5 pl-4 pr-3">
        <Icon aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="min-w-0 flex-1">
          {title && <p className="text-sm font-semibold">{title}</p>}
          {children && (
            <div className={cn("t-meta text-muted-foreground", title && "mt-0.5")}>
              {children}
            </div>
          )}
        </div>
        {action && <div className="shrink-0">{action}</div>}
      </div>
    </div>
  );
}