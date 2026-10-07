import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

/**
 * Solid semantic chips always pair with their matching `--on-*` foreground so
 * text stays above 4.5:1 in both themes (a fixed `text-white` fails as soon as
 * a hue is lightened for dark mode).
 *
 * Existing variants are unchanged; `soft`, `info` and `attention` are additive,
 * as is the optional `size` prop.
 */
const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded-md border px-2 py-0.5 font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
  {
    variants: {
      variant: {
        default: "border-transparent bg-primary text-primary-foreground",
        secondary: "border-transparent bg-secondary text-secondary-foreground",
        destructive: "border-transparent bg-destructive text-destructive-foreground",
        outline: "border-hairline bg-surface-2 text-foreground",
        soft: "border-transparent bg-surface-1 text-muted-foreground",
        match: "border-transparent bg-[var(--match)] text-[var(--on-match)]",
        candidate: "border-transparent bg-[var(--candidate)] text-[var(--on-candidate)]",
        reduced: "border-transparent bg-[var(--reduced)] text-[var(--on-reduced)]",
        excluded: "border-transparent bg-[var(--excluded)] text-[var(--on-excluded)]",
        neutral: "border-transparent bg-[var(--neutral)] text-[var(--on-neutral)]",
        info: "border-transparent bg-info text-on-info",
        attention: "border-transparent bg-attention text-on-attention",
        success: "border-transparent bg-match text-on-match",
      },
      size: {
        default: "text-xs",
        sm: "px-1.5 py-px text-[10px]",
        lg: "px-2.5 py-1 text-sm",
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof badgeVariants> {}

function Badge({ className, variant, size, ...props }: BadgeProps) {
  return (
    <div className={cn(badgeVariants({ variant, size }), className)} {...props} />
  );
}

export { Badge, badgeVariants };