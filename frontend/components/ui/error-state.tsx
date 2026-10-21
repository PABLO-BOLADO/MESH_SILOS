import * as React from "react";
import { AlertOctagon, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

/**
 * Error surface. Deliberately loud and always offers a retry — in a compliance
 * tool, a failed read must never be mistaken for "there is nothing here".
 */
export function ErrorState({
  title,
  message,
  onRetry,
  retryLabel = "Try again",
  className,
}: {
  title?: string;
  message?: React.ReactNode;
  onRetry?: () => void;
  retryLabel?: string;
  className?: string;
}) {
  const { t } = useI18n();
  const heading = title ?? t("app.components.couldNotLoad");
  return (
    <div
      role="alert"
      className={cn(
        "flex flex-col items-center justify-center gap-2.5 rounded-lg border-l-[3px] border-destructive bg-destructive/[0.06] px-6 py-10 text-center",
        className,
      )}
    >
      <AlertOctagon aria-hidden className="h-7 w-7 text-destructive" />
      <p className="text-sm font-semibold">{heading}</p>
      {message && (
        <p className="t-meta max-w-lg break-words text-muted-foreground">{message}</p>
      )}
      {onRetry && (
        <Button variant="outline" size="sm" onClick={onRetry} className="mt-1">
          <RefreshCw className="h-3.5 w-3.5" aria-hidden />
          {retryLabel}
        </Button>
      )}
    </div>
  );
}

/** Inline variant for a panel whose body failed but whose header is fine. */
export function ErrorNote({ message, className }: { message: string; className?: string }) {
  return (
    <p
      role="alert"
      className={cn(
        "t-mono flex items-start gap-2 rounded-md bg-destructive/[0.08] px-3 py-2 text-destructive",
        className,
      )}
    >
      <AlertOctagon aria-hidden className="mt-px h-3.5 w-3.5 shrink-0" />
      <span className="min-w-0 break-words">{message}</span>
    </p>
  );
}