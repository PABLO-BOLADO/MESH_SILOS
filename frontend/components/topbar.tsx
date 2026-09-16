"use client";

import * as React from "react";
import { Bell, Search, Play } from "lucide-react";
import { motion } from "framer-motion";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ThemeToggle } from "@/components/theme-toggle";
import { Badge } from "@/components/ui/badge";
import { toast } from "sonner";
import { startWeave, getAuditLog } from "@/lib/api";

interface TopbarProps {
  title: string;
  subtitle?: string;
  status?: { label: string; tone: "match" | "candidate" | "reduced" | "excluded" | "neutral" };
  showRunWeave?: boolean;
}

export function Topbar({ title, subtitle, status, showRunWeave = true }: TopbarProps) {
  const [running, setRunning] = React.useState(false);
  const [openNotif, setOpenNotif] = React.useState(false);
  const [notifEntries, setNotifEntries] = React.useState<Array<{ ts: string; kind: string; summary: string }>>([]);
  const [loadingNotif, setLoadingNotif] = React.useState(false);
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

  const onOpenNotif = React.useCallback(async () => {
    setOpenNotif(true);
    setLoadingNotif(true);
    try {
      const entries = await getAuditLog();
      const recent = entries.slice(-15).reverse().map((e) => {
        const p = e.payload as Record<string, unknown> | undefined;
        const summary = p
          ? Object.entries(p).slice(0, 2)
              .map(([k, v]) => `${k}=${typeof v === "string" ? v.slice(0, 24) : JSON.stringify(v)}`)
              .join(", ")
          : "";
        return { ts: e.ts, kind: e.kind, summary };
      });
      setNotifEntries(recent);
    } catch (e) {
      toast.error("Audit log fetch failed", {
        description: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setLoadingNotif(false);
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
        <Button variant="ghost" size="icon" aria-label="Notifications" onClick={onOpenNotif}>
          <Bell className="h-4 w-4" />
        </Button>
        <ThemeToggle />

        {openNotif && (
          <div className="fixed left-1/2 top-20 z-50 w-[480px] max-w-[92vw] -translate-x-1/2 rounded-lg border bg-card p-6 shadow-xl">
            <div className="flex items-center justify-between mb-1">
              <h2 className="text-base font-semibold">Recent audit entries</h2>
              <Button variant="ghost" size="sm" onClick={() => setOpenNotif(false)}>Close</Button>
            </div>
            <p className="text-xs text-muted-foreground mb-4">
              The last 15 orchestrator decisions. Full chain lives in the Audit page.
            </p>
            {loadingNotif ? (
              <div className="text-sm text-muted-foreground p-8 text-center">Loading…</div>
            ) : notifEntries.length === 0 ? (
              <div className="text-sm text-muted-foreground p-8 text-center">
                No audit entries yet.
              </div>
            ) : (
              <ul className="space-y-2 max-h-[60vh] overflow-y-auto">
                {notifEntries.map((e, i) => (
                  <li key={i} className="rounded-md border p-2 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <Badge variant="outline" className="text-[9px] font-mono">{e.kind}</Badge>
                      <span className="text-[10px] text-muted-foreground">{new Date(e.ts).toLocaleTimeString()}</span>
                    </div>
                    {e.summary && <div className="font-mono text-[10px] text-muted-foreground mt-1 truncate">{e.summary}</div>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </header>
  );
}