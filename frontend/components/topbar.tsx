"use client";

import * as React from "react";
import { Bell, Search, Play } from "lucide-react";
import { motion } from "framer-motion";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ThemeToggle } from "@/components/theme-toggle";
import { Badge } from "@/components/ui/badge";
import { toast } from "sonner";
import { startWeave } from "@/lib/api";

interface TopbarProps {
  title: string;
  subtitle?: string;
  status?: { label: string; tone: "match" | "candidate" | "reduced" | "excluded" | "neutral" };
  showRunWeave?: boolean;
}

export function Topbar({ title, subtitle, status, showRunWeave = true }: TopbarProps) {
  const [running, setRunning] = React.useState(false);
  const onRunWeave = React.useCallback(async () => {
    setRunning(true);
    try {
      const job = await startWeave();
      toast.success("Weave started", {
        description: `Job ${job.id} is queued. Refresh Observability to follow progress.`,
      });
    } catch (e) {
      toast.error("Weave failed to start", {
        description: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setRunning(false);
    }
  }, []);
  return (
    <header className="sticky top-0 z-10 border-b bg-background/80 backdrop-blur-sm">
      <div className="flex h-16 items-center gap-4 px-6">
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="text-base font-semibold truncate">{title}</h1>
            {status && (
              <motion.span
                initial={{ opacity: 0, scale: 0.9 }}
                animate={{ opacity: 1, scale: 1 }}
                transition={{ type: "spring", stiffness: 260, damping: 22 }}
              >
                <Badge variant={status.tone} className="text-[10px] uppercase">
                  {status.label}
                </Badge>
              </motion.span>
            )}
          </div>
          {subtitle && (
            <p className="text-xs text-muted-foreground truncate">{subtitle}</p>
          )}
        </div>
        <div className="hidden lg:flex items-center gap-2 max-w-md flex-1">
          <div className="relative w-full">
            <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
            <Input placeholder="Search silos, columns, evidence…" className="pl-8 h-9" />
          </div>
        </div>
        {showRunWeave && (
          <motion.div whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.97 }}>
            <Button
              size="sm"
              onClick={onRunWeave}
              disabled={running}
              className="hidden md:inline-flex"
            >
              <Play className="h-3.5 w-3.5 mr-1.5" />
              {running ? "Starting…" : "Run weave"}
            </Button>
          </motion.div>
        )}
        <Button variant="ghost" size="icon" aria-label="Notifications">
          <Bell className="h-4 w-4" />
        </Button>
        <ThemeToggle />
      </div>
    </header>
  );
}