"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { motion } from "framer-motion";
import {
  Database, FileSpreadsheet, ShieldCheck, ListChecks, Sparkles, Activity,
  FileSearch, ScrollText, BarChart3, Settings2, Workflow,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";

interface NavItem {
  href: string;
  label: string;
  description: string;
  icon: React.ComponentType<{ className?: string }>;
  group: "Project" | "Evidence" | "Compliance";
}

const navItems: NavItem[] = [
  { href: "/", label: "Overview", description: "Project KPIs at a glance", icon: Activity, group: "Project" },
  { href: "/silos", label: "Silos", description: "Registered data sources", icon: Database, group: "Project" },
  { href: "/intake", label: "Intake", description: "Knowledge Framework wizard", icon: Workflow, group: "Project" },
  { href: "/map", label: "Evidence map", description: "Interactive graph of every match", icon: FileSearch, group: "Evidence" },
  { href: "/results", label: "Results", description: "Promoted crosswalk table", icon: FileSpreadsheet, group: "Evidence" },
  { href: "/review", label: "Review queue", description: "Manual accept / reject", icon: ListChecks, group: "Evidence" },
  { href: "/artifacts", label: "Artefacts", description: "Downloadable outputs", icon: Sparkles, group: "Evidence" },
  { href: "/compliance", label: "Compliance", description: "RGPD · EU AI Act · ENS", icon: ShieldCheck, group: "Compliance" },
  { href: "/audit", label: "Audit log", description: "Signed decision trail", icon: ScrollText, group: "Compliance" },
  { href: "/observability", label: "Observability", description: "Job runs, errors, traces", icon: BarChart3, group: "Compliance" },
];

const groupContainer = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { staggerChildren: 0.04, delayChildren: 0.05 } },
};
const groupItem = {
  hidden: { opacity: 0, x: -6 },
  show: { opacity: 1, x: 0, transition: { type: "spring", stiffness: 280, damping: 24 } },
};

export function Sidebar() {
  const pathname = usePathname();
  const groups = Array.from(new Set(navItems.map((i) => i.group)));

  return (
    <aside className="hidden md:flex md:w-72 md:flex-col md:border-r md:bg-card md:sticky md:top-0 md:h-screen">
      <motion.div
        initial={{ opacity: 0, y: -8 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
        className="flex h-16 items-center gap-2 border-b px-5"
      >
        <motion.div
          whileHover={{ rotate: -8, scale: 1.05 }}
          whileTap={{ scale: 0.94 }}
          transition={{ type: "spring", stiffness: 400, damping: 20 }}
          className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary text-primary-foreground font-bold"
        >
          S
        </motion.div>
        <div className="flex flex-col">
          <span className="text-sm font-semibold leading-tight">SILOS</span>
          <span className="text-[10px] text-muted-foreground leading-tight">Local-first silo mapping</span>
        </div>
      </motion.div>
      <nav className="flex-1 overflow-y-auto px-3 py-4">
        {groups.map((group, gi) => (
          <motion.div
            key={group}
            variants={groupContainer}
            initial="hidden"
            animate="show"
            transition={{ delay: gi * 0.05 }}
            className={cn("space-y-1", gi > 0 && "mt-6")}
          >
            <h3 className="px-3 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
              {group}
            </h3>
            {navItems.filter((i) => i.group === group).map((item) => {
              const Icon = item.icon;
              const active = pathname === item.href || (item.href !== "/" && pathname.startsWith(item.href));
              return (
                <motion.div key={item.href} variants={groupItem} layout="position">
                  <Link
                    href={item.href}
                    className={cn(
                      "relative flex items-start gap-3 rounded-md px-3 py-2 text-sm transition-colors",
                      active
                        ? "text-foreground font-medium"
                        : "text-muted-foreground hover:bg-accent hover:text-foreground"
                    )}
                  >
                    {active && (
                      <motion.span
                        layoutId="sidebar-active"
                        className="absolute inset-0 rounded-md bg-primary/10"
                        transition={{ type: "spring", stiffness: 320, damping: 30 }}
                      />
                    )}
                    <Icon
                      className={cn(
                        "mt-0.5 h-4 w-4 shrink-0 relative z-[1]",
                        active ? "text-primary" : "text-muted-foreground"
                      )}
                    />
                    <div className="flex flex-col relative z-[1]">
                      <span className="leading-tight">{item.label}</span>
                      <span className="text-[11px] text-muted-foreground leading-tight">{item.description}</span>
                    </div>
                  </Link>
                </motion.div>
              );
            })}
          </motion.div>
        ))}
      </nav>
      <Separator />
      <div className="px-5 py-3 text-[11px] text-muted-foreground space-y-1">
        <div className="flex items-center justify-between">
          <span>Mode</span>
          <Badge variant="outline" className="text-[10px]">Steward</Badge>
        </div>
        <div className="flex items-center justify-between">
          <span>Air-gap</span>
          <Badge variant="match" className="text-[10px]">enforced</Badge>
        </div>
        <div className="flex items-center justify-between">
          <span>Version</span>
          <code className="text-[10px]">0.1.0</code>
        </div>
      </div>
    </aside>
  );
}