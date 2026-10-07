import * as React from "react";
import { cn } from "@/lib/utils";

/**
 * Metric tile — the single way numbers are presented in both layers.
 *
 * Operations: `size="lg"`, big display numeral, generous padding, one accent
 * rule on the leading edge.
 * Governance: `size="sm"`, mono numeral, tight padding, no decoration.
 */

export type MetricTone =
  | "neutral"
  | "match"
  | "candidate"
  | "reduced"
  | "excluded"
  | "attention";

const TONE_TEXT: Record<MetricTone, string> = {
  neutral: "text-foreground",
  match: "text-[var(--match)]",
  // --candidate-ink, not --candidate: the fill token is tuned to sit BEHIND
  // --on-candidate and measured 1.89:1 as a text colour on --surface-2.
  candidate: "text-[var(--candidate-ink)]",
  reduced: "text-[var(--reduced)]",
  excluded: "text-[var(--excluded)]",
  // Likewise: --attention measured 4.09:1 on --surface-2, --attention-ink 6.20:1.
  attention: "text-[var(--attention-ink)]",
};

const TONE_RULE: Record<MetricTone, string> = {
  neutral: "bg-muted-foreground/30",
  match: "bg-[var(--match)]",
  candidate: "bg-[var(--candidate)]",
  reduced: "bg-[var(--reduced)]",
  excluded: "bg-[var(--excluded)]",
  attention: "bg-[var(--attention)]",
};

const SIZE = {
  lg: { wrap: "gap-1.5 py-4 pl-4 pr-4", value: "text-4xl", label: "text-xs" },
  md: { wrap: "gap-1 py-3 pl-3.5 pr-3.5", value: "text-2xl", label: "text-[11px]" },
  sm: { wrap: "gap-0.5 py-2.5 pl-3 pr-3", value: "text-xl", label: "text-[10px]" },
} as const;

export function Metric({
  label,
  value,
  hint,
  icon: Icon,
  tone = "neutral",
  size = "md",
  rule = true,
  className,
}: {
  label: string;
  value: React.ReactNode;
  hint?: React.ReactNode;
  icon?: React.ComponentType<{ className?: string }>;
  tone?: MetricTone;
  size?: keyof typeof SIZE;
  /** Leading accent rule — the only decoration; off makes the tile flat. */
  rule?: boolean;
  className?: string;
}) {
  const s = SIZE[size];

  return (
    <div
      className={cn(
        "relative flex min-w-0 flex-col overflow-hidden rounded-lg border border-hairline bg-surface-2",
        s.wrap,
        className,
      )}
    >
      {rule && (
        <span
          aria-hidden
          className={cn("absolute inset-y-0 left-0 w-[3px]", TONE_RULE[tone])}
        />
      )}

      <div className="flex items-center justify-between gap-2">
        <p className={cn("t-label truncate text-muted-foreground", s.label)}>
          {label}
        </p>
        {Icon && (
          <Icon
            aria-hidden
            className={cn("h-3.5 w-3.5 shrink-0 text-muted-foreground", TONE_TEXT[tone])}
          />
        )}
      </div>

      <p
        className={cn(
          "font-semibold leading-none tracking-tight tabular-nums",
          s.value,
          TONE_TEXT[tone],
          size !== "sm" && "font-sans",
        )}
      >
        {value}
      </p>

      {hint && (
        <p className="truncate text-[11px] text-muted-foreground" title={typeof hint === "string" ? hint : undefined}>
          {hint}
        </p>
      )}
    </div>
  );
}

export function MetricGrid({
  cols = 4,
  children,
  className,
}: {
  cols?: 2 | 3 | 4 | 5;
  children: React.ReactNode;
  className?: string;
}) {
  const map = {
    2: "grid-cols-2",
    3: "grid-cols-2 sm:grid-cols-3",
    4: "grid-cols-2 lg:grid-cols-4",
    5: "grid-cols-2 md:grid-cols-3 xl:grid-cols-5",
  } as const;

  return <div className={cn("grid gap-3", map[cols], className)}>{children}</div>;
}