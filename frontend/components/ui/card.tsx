import * as React from "react";
import { cn } from "@/lib/utils";

/**
 * Surfaces are STACKED, not outlined. A panel is `--surface-2` plus a soft
 * directional shadow and a hairline; a well is `--surface-1` with no shadow
 * (rails, table headers, inset strips). This is what stops a dense governance
 * screen from looking like twenty identical grey boxes.
 *
 * Public API is unchanged — only optional props were added, so every existing
 * caller keeps working.
 */

const TONE = {
  panel: "border border-hairline bg-surface-2 shadow-panel",
  well: "border border-hairline bg-surface-1",
  bare: "border border-transparent bg-transparent shadow-none",
} as const;

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Layout/elevation intent. Defaults to `panel`. */
  tone?: keyof typeof TONE;
}

const Card = React.forwardRef<HTMLDivElement, CardProps>(
  ({ className, tone = "panel", ...props }, ref) => (
    <div
      ref={ref}
      className={cn(
        "rounded-lg text-card-foreground",
        TONE[tone],
        className,
      )}
      {...props}
    />
  ),
);
Card.displayName = "Card";

const CardHeader = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div ref={ref} className={cn("flex flex-col space-y-1 p-5 pb-3", className)} {...props} />
));
CardHeader.displayName = "CardHeader";

const CardTitle = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    className={cn("text-sm font-semibold tracking-tight", className)}
    {...props}
  />
));
CardTitle.displayName = "CardTitle";

const CardDescription = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    className={cn("t-meta text-muted-foreground", className)}
    {...props}
  />
));
CardDescription.displayName = "CardDescription";

const CardContent = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div ref={ref} className={cn("p-5 pt-0", className)} {...props} />
));
CardContent.displayName = "CardContent";

const CardFooter = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div ref={ref} className={cn("flex items-center p-5 pt-0", className)} {...props} />
));
CardFooter.displayName = "CardFooter";

export { Card, CardHeader, CardFooter, CardTitle, CardDescription, CardContent };