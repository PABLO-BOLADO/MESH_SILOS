"use client";

import * as React from "react";
import { usePathname } from "next/navigation";
import { motion } from "framer-motion";
import { Topbar } from "@/components/topbar";
import { PageTransition, staggerContainer, staggerItem } from "@/components/page-transition";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { CardSkeleton } from "@/components/skeleton-strip";
import { getSilos, registerSilo } from "@/lib/api";
import type { SiloSummary } from "@/lib/types";
import { Database, FileSpreadsheet, FileJson, FileCode2, Plus, X, RefreshCw } from "lucide-react";
import { toast } from "sonner";

const ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  table: Database,
  csv: FileSpreadsheet,
  json_records: FileJson,
  json_wrapped: FileJson,
  parquet: FileCode2,
  sqlite: Database,
  xlsx: FileSpreadsheet,
};

export default function SilosPage() {
  const pathname = usePathname();
  const [silos, setSilos] = React.useState<SiloSummary[] | null>(null);
  const [showForm, setShowForm] = React.useState(false);
  const [name, setName] = React.useState("");
  const [uri, setUri] = React.useState("");
  const [submitting, setSubmitting] = React.useState(false);

  const reload = React.useCallback(async () => {
    const s = await getSilos();
    setSilos(s);
  }, []);

  React.useEffect(() => {
    let cancelled = false;
    reload().then(() => { if (!cancelled) {} });
    return () => { cancelled = true; };
  }, [reload]);

  const onSubmit = React.useCallback(async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !uri.trim()) return;
    setSubmitting(true);
    try {
      await registerSilo(name.trim(), uri.trim());
      toast.success("Silo registered", { description: `${name} -> ${uri}` });
      setName(""); setUri(""); setShowForm(false);
      await reload();
    } catch (e) {
      toast.error("Registration failed", {
        description: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setSubmitting(false);
    }
  }, [name, uri, reload]);

  if (silos === null) {
    return (
      <PageTransition routeKey={pathname}>
        <Topbar title="Silo registry" subtitle="Loading…" />
        <div className="flex-1 p-6 space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
            <CardSkeleton rows={2} /><CardSkeleton rows={2} /><CardSkeleton rows={2} />
          </div>
        </div>
      </PageTransition>
    );
  }

  return (
    <PageTransition routeKey={pathname}>
      <Topbar
        title="Silo registry"
        subtitle="Registered data sources. Read-only — SILOS never writes to user data."
        status={{ label: `${silos.length} silos`, tone: "match" }}
      />
      <div className="flex-1 overflow-y-auto p-6 space-y-6">
        <div className="flex justify-end gap-2">
          <motion.div whileHover={{ scale: 1.03 }} whileTap={{ scale: 0.97 }}>
            <Button variant="outline" size="sm" onClick={reload}>
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </Button>
          </motion.div>
          <motion.div whileHover={{ scale: 1.03 }} whileTap={{ scale: 0.97 }}>
            <Button size="sm" onClick={() => setShowForm((v) => !v)}>
              {showForm ? <X className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
              {showForm ? "Cancel" : "Add silo"}
            </Button>
          </motion.div>
        </div>

        {showForm && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.25 }}
          >
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Register a silo</CardTitle>
                <CardDescription>
                  URIs accept schemes <code className="font-mono">csv:</code>,{" "}
                  <code className="font-mono">tsv:</code>, <code className="font-mono">json:</code>,{" "}
                  <code className="font-mono">parquet:</code>, <code className="font-mono">xlsx:</code>,{" "}
                  <code className="font-mono">excel:</code>, <code className="font-mono">sqlite:</code>.
                  Schema is auto-detected.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <form onSubmit={onSubmit} className="grid grid-cols-1 md:grid-cols-3 gap-3 items-end">
                  <div className="space-y-1.5">
                    <label className="text-xs font-medium">Silo name</label>
                    <Input value={name} onChange={(e) => setName(e.target.value)}
                           placeholder="e.g. customers_es" required />
                  </div>
                  <div className="space-y-1.5 md:col-span-1">
                    <label className="text-xs font-medium">URI</label>
                    <Input value={uri} onChange={(e) => setUri(e.target.value)}
                           placeholder="csv:./data/customers.csv" required />
                  </div>
                  <motion.div whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.97 }}>
                    <Button type="submit" disabled={submitting}>
                      {submitting ? "Registering…" : "Register"}
                    </Button>
                  </motion.div>
                </form>
              </CardContent>
            </Card>
          </motion.div>
        )}

        <motion.div
          variants={staggerContainer}
          initial="hidden"
          animate="show"
          className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4"
        >
          {silos.length === 0 && (
            <Card className="md:col-span-2 xl:col-span-3">
              <CardContent className="p-12 text-center text-muted-foreground">
                <Database className="h-10 w-10 mx-auto mb-3 opacity-40" />
                <p className="text-sm">No silos registered yet.</p>
                <p className="text-xs mt-1">Click <strong>Add silo</strong> above to register your first data source.</p>
              </CardContent>
            </Card>
          )}
          {silos.map((s) => (
            <motion.div key={s.name} variants={staggerItem}>
              <Card className="h-full">
                <CardHeader>
                  <div className="flex items-start gap-3">
                    <div className="h-10 w-10 rounded-lg bg-primary/10 text-primary grid place-items-center shrink-0">
                      <Database className="h-5 w-5" />
                    </div>
                    <div className="min-w-0 flex-1">
                      <CardTitle className="text-base truncate">{s.name}</CardTitle>
                      <CardDescription className="font-mono text-[11px] truncate" title={s.uri}>{s.uri}</CardDescription>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  {s.assets.map((a) => {
                    const Icon = ICONS[a.kind] || Database;
                    return (
                      <div key={a.name} className="space-y-2">
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-2">
                            <Icon className="h-3.5 w-3.5 text-muted-foreground" />
                            <code className="text-xs font-medium">{a.name}</code>
                            <Badge variant="outline" className="text-[9px]">{a.kind}</Badge>
                          </div>
                          <span className="text-xs text-muted-foreground tabular-nums">{a.row_count.toLocaleString()} rows</span>
                        </div>
                        <div className="flex flex-wrap gap-1">
                          {a.columns.map((c) => (
                            <code key={c} className="text-[10px] px-1.5 py-0.5 rounded bg-muted text-muted-foreground font-mono">
                              {c}
                            </code>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </CardContent>
              </Card>
            </motion.div>
          ))}
        </motion.div>

        <Separator />

        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.3, duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
        >
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Asset column catalogue</CardTitle>
              <CardDescription>All columns across all silos, with inferred content type.</CardDescription>
            </CardHeader>
            <CardContent className="px-0 pt-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Silo</TableHead>
                    <TableHead>Asset</TableHead>
                    <TableHead>Column</TableHead>
                    <TableHead>Content type</TableHead>
                    <TableHead>PII level</TableHead>
                    <TableHead className="text-right">Rows</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {silos.flatMap((s) => s.assets.map((a) => (
                    a.columns.map((c) => (
                      <TableRow key={`${s.name}.${a.name}.${c}`}>
                        <TableCell className="font-mono text-xs">{s.name}</TableCell>
                        <TableCell className="font-mono text-xs text-muted-foreground">{a.name}</TableCell>
                        <TableCell className="font-mono text-xs">{c}</TableCell>
                        <TableCell><Badge variant="outline" className="text-[9px]">— inferred —</Badge></TableCell>
                        <TableCell><Badge variant="outline" className="text-[9px]">— inferred —</Badge></TableCell>
                        <TableCell className="text-right tabular-nums">{a.row_count.toLocaleString()}</TableCell>
                      </TableRow>
                    ))
                  )))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </motion.div>
      </div>
    </PageTransition>
  );
}