import * as React from "react";
import { ArrowDownRight, ArrowUpRight, type LucideIcon } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";

interface KpiCardProps {
  label: string;
  value: React.ReactNode;
  delta?: number;
  hint?: string;
  icon?: LucideIcon;
  tone?: "default" | "match" | "candidate" | "excluded" | "reduced";
}

export function KpiCard({ label, value, delta, hint, icon: Icon, tone = "default" }: KpiCardProps) {
  const positive = (delta ?? 0) > 0;
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
        <CardDescription className="text-xs uppercase tracking-wider">
          {label}
        </CardDescription>
        {Icon && (
          <div className={cn(
            "h-8 w-8 rounded-md grid place-items-center",
            tone === "match" && "bg-[var(--match)]/15 text-[var(--match)]",
            tone === "candidate" && "bg-[var(--candidate)]/15 text-[var(--candidate)]",
            tone === "excluded" && "bg-[var(--excluded)]/15 text-[var(--excluded)]",
            tone === "reduced" && "bg-[var(--reduced)]/15 text-[var(--reduced)]",
            tone === "default" && "bg-primary/10 text-primary",
          )}>
            <Icon className="h-4 w-4" />
          </div>
        )}
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-semibold tabular-nums">{value}</div>
        {hint && <p className="text-xs text-muted-foreground mt-1">{hint}</p>}
        {typeof delta === "number" && (
          <div className={cn("mt-2 flex items-center gap-1 text-xs", positive ? "text-[var(--match)]" : "text-[var(--excluded)]")}>
            {positive ? <ArrowUpRight className="h-3 w-3" /> : <ArrowDownRight className="h-3 w-3" />}
            <span>{Math.abs(delta).toFixed(1)}% vs last run</span>
          </div>
        )}
      </CardContent>
    </Card>
  );
}