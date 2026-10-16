"use client";

import * as React from "react";
import * as ProgressPrimitive from "@radix-ui/react-progress";
import { cn } from "@/lib/utils";

const Progress = React.forwardRef<
  React.ElementRef<typeof ProgressPrimitive.Root>,
  React.ComponentPropsWithoutRef<typeof ProgressPrimitive.Root> & {
    /**
     * Required, not optional. Radix renders `role="progressbar"` with no
     * accessible name, and a nameless progressbar announces only a bare
     * percentage with no indication of *what* it measures -- which on a
     * compliance dashboard is worse than none, because it reads as
     * "something reached 82%" and nothing more. Lighthouse failed this on
     * every route that renders one (`aria-progressbar-name`). Making it
     * required means a missing label is a compile error, not a silent
     * regression the next time someone adds a bar.
     */
    label: string;
  }
>(({ className, value, label, ...props }, ref) => (
  <ProgressPrimitive.Root
    ref={ref}
    aria-label={label}
    className={cn("relative h-2 w-full overflow-hidden rounded-full bg-primary/15", className)}
    {...props}
  >
    <ProgressPrimitive.Indicator
      className="h-full w-full flex-1 bg-primary transition-all"
      style={{ transform: `translateX(-${100 - (value || 0)}%)` }}
    />
  </ProgressPrimitive.Root>
));
Progress.displayName = ProgressPrimitive.Root.displayName;

export { Progress };