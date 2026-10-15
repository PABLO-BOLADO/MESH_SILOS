"use client";

/**
 * Sources — step 1 of the OPERATIONS layer.
 *
 * Read-only with respect to user data (MESH_SILOS never writes to a silo), but
 * registration is a mutation, so this page carries the only "add" form in the
 * layer. Identifiers are set in mono throughout: a silo URI is an identifier,
 * not prose.
 */

import * as React from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Database,
  FileCode2,
  FileJson,
  FileSpreadsheet,
  Plus,
  RefreshCw,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { PageShell } from "@/components/page-shell";
import { staggerContainer, staggerItem } from "@/components/page-transition";
import { AlertBanner } from "@/components/ui/alert-banner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input } from "@/components/ui/input";
import { Metric, MetricGrid } from "@/components/ui/metric";
import { Skeleton, SkeletonTable } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { DataSourceCallout } from "@/components/data-source-notice";
import { useResource } from "@/components/use-resource";
import { getSilos, registerSilo } from "@/lib/api";
import type { SiloSummary } from "@/lib/types";

const ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  table: Database,
  csv: FileSpreadsheet,
  json_records: FileJson,
  json_wrapped: FileJson,
  parquet: FileCode2,
  sqlite: Database,
  xlsx: FileSpreadsheet,
};

const SCHEMES = ["csv:", "tsv:", "json:", "parquet:", "xlsx:", "excel:", "sqlite:"];

export default function SilosPage() {
  const silos = useResource<SiloSummary[]>(() => getSilos(), []);

  const [showForm, setShowForm] = React.useState(false);
  const [name, setName] = React.useState("");
  const [uri, setUri] = React.useState("");
  const [submitting, setSubmitting] = React.useState(false);

  const list = React.useMemo(() => silos.data ?? [], [silos.data]);

  const totals = React.useMemo(() => {
    let assets = 0;
    let columns = 0;
    let rows = 0;
    for (const s of list) {
      assets += s.assets.length;
      for (const a of s.assets) {
        columns += a.columns.length;
        rows += a.row_count;
      }
    }
    return { assets, columns, rows };
  }, [list]);

  const onSubmit = React.useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      if (!name.trim() || !uri.trim()) return;
      setSubmitting(true);
      try {
        await registerSilo(name.trim(), uri.trim());
        toast.success("Silo registered", { description: `${name.trim()} → ${uri.trim()}` });
        setName("");
        setUri("");
        setShowForm(false);
        silos.reload();
      } catch (err) {
        toast.error("Registration failed", {
          description: err instanceof Error ? err.message : String(err),
        });
      } finally {
        setSubmitting(false);
      }
    },
    [name, uri, silos],
  );

  return (
    <PageShell
      title="Sources"
      subtitle="Registered silos. MESH_SILOS reads them in place — it never copies, moves or writes to user data."
      status={
        silos.loading
          ? { label: "loading", tone: "neutral" }
          : { label: `${list.length} silos`, tone: list.length ? "match" : "neutral" }
      }
      showRunWeave={false}
    >
      <DataSourceCallout />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold">Registered silos</h2>
          <p className="t-meta text-muted-foreground">
            Schema is auto-detected on registration.
          </p>
        </div>
        <div className="flex gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={silos.reload}
            disabled={silos.loading}
          >
            <RefreshCw aria-hidden className="h-3.5 w-3.5" />
            Refresh
          </Button>
          <Button size="sm" onClick={() => setShowForm((v) => !v)} aria-expanded={showForm}>
            {showForm ? (
              <X aria-hidden className="h-3.5 w-3.5" />
            ) : (
              <Plus aria-hidden className="h-3.5 w-3.5" />
            )}
            {showForm ? "Cancel" : "Add silo"}
          </Button>
        </div>
      </div>

      {showForm && (
        <RegisterForm
          name={name}
          uri={uri}
          submitting={submitting}
          onName={setName}
          onUri={setUri}
          onSubmit={onSubmit}
        />
      )}

      {silos.error ? (
        <ErrorState message={silos.error} onRetry={silos.reload} />
      ) : silos.loading ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Card key={i} className="space-y-3 p-5">
              <Skeleton className="h-4 w-1/3" />
              <Skeleton className="h-3 w-2/3" />
              <Skeleton className="h-16 w-full" variant="block" />
            </Card>
          ))}
        </div>
      ) : list.length === 0 ? (
        <EmptyState
          icon={Database}
          title="No silos registered yet"
          description="Point MESH_SILOS at a CSV, JSON, Parquet, XLSX or SQLite source. It profiles the schema without moving any data."
          action={
            <Button size="sm" onClick={() => setShowForm(true)}>
              <Plus aria-hidden className="h-3.5 w-3.5" />
              Register the first silo
            </Button>
          }
        />
      ) : (
        <motion.div
          variants={staggerContainer}
          initial="hidden"
          animate="show"
          className="grid gap-4 md:grid-cols-2 xl:grid-cols-3"
        >
          {list.map((s) => (
            <motion.div key={s.name} variants={staggerItem}>
              <Card className="flex h-full flex-col">
                <CardHeader className="pb-2">
                  <div className="flex items-start gap-2.5">
                    <span
                      aria-hidden
                      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-layer-ops/10 text-layer-ops"
                    >
                      <Database className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <CardTitle className="truncate">{s.name}</CardTitle>
                      <p className="t-mono truncate text-muted-foreground" title={s.uri}>
                        {s.uri}
                      </p>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="flex-1 space-y-2.5">
                  {s.assets.map((a) => {
                    const Icon = ICONS[a.kind] ?? Database;
                    return (
                      <div key={a.name} className="rounded-md bg-surface-1 p-2.5">
                        <div className="flex items-center gap-2">
                          <Icon aria-hidden className="h-3 w-3 shrink-0 text-muted-foreground" />
                          <code className="t-mono min-w-0 flex-1 truncate font-medium">
                            {a.name}
                          </code>
                          <Badge size="sm" variant="soft">
                            {a.kind}
                          </Badge>
                          <span className="t-mono shrink-0 text-muted-foreground">
                            {a.row_count.toLocaleString()}
                          </span>
                        </div>
                        <div className="mt-2 flex flex-wrap gap-1">
                          {a.columns.slice(0, 12).map((c) => (
                            <code
                              key={c}
                              className="t-mono rounded border border-hairline bg-surface-2 px-1 py-px text-muted-foreground"
                            >
                              {c}
                            </code>
                          ))}
                          {a.columns.length > 12 && (
                            <span className="t-mono self-center text-muted-foreground/70">
                              +{a.columns.length - 12}
                            </span>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </CardContent>
              </Card>
            </motion.div>
          ))}
        </motion.div>
      )}

      {list.length > 0 && (
        <>
          <MetricGrid cols={4}>
            <Metric size="md" label="Silos" value={list.length} icon={Database} />
            <Metric size="md" label="Assets" value={totals.assets} />
            <Metric size="md" label="Columns" value={totals.columns.toLocaleString()} />
            <Metric size="md" label="Rows in scope" value={totals.rows.toLocaleString()} hint="capped per silo" />
          </MetricGrid>

          <Card>
            <CardHeader>
              <CardTitle>Column catalogue</CardTitle>
              <p className="t-meta text-muted-foreground">
                Every column across every silo — the raw material the evidence
                map is built from.
              </p>
            </CardHeader>
            <CardContent className="px-0 pb-0 pt-0">
              {silos.loading ? (
                <div className="px-5 pb-5">
                  <SkeletonTable rows={6} cols={4} />
                </div>
              ) : (
                <Table density="compact">
                  <TableHeader>
                    <TableRow>
                      <TableHead className="pl-5">Silo</TableHead>
                      <TableHead>Asset</TableHead>
                      <TableHead>Column</TableHead>
                      <TableHead className="text-right">Rows</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {list.flatMap((s) =>
                      s.assets.flatMap((a) =>
                        a.columns.map((c) => (
                          <TableRow key={`${s.name}.${a.name}.${c}`}>
                            <TableCell className="t-mono pl-5">{s.name}</TableCell>
                            <TableCell className="t-mono text-muted-foreground">
                              {a.name}
                            </TableCell>
                            <TableCell className="t-mono">{c}</TableCell>
                            <TableCell className="t-mono pr-5 text-right">
                              {a.row_count.toLocaleString()}
                            </TableCell>
                          </TableRow>
                        )),
                      ),
                    )}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </PageShell>
  );
}

/* -------------------------------------------------------------------------- */

function RegisterForm({
  name,
  uri,
  submitting,
  onName,
  onUri,
  onSubmit,
}: {
  name: string;
  uri: string;
  submitting: boolean;
  onName: (v: string) => void;
  onUri: (v: string) => void;
  onSubmit: (e: React.FormEvent) => void;
}) {
  return (
    <AnimatePresence initial={false}>
      <motion.div
        key="register"
        initial={{ opacity: 0, height: 0 }}
        animate={{ opacity: 1, height: "auto" }}
        exit={{ opacity: 0, height: 0 }}
        transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
        className="overflow-hidden"
      >
        <Card tone="well">
          <CardContent className="pt-5">
            <form
              onSubmit={onSubmit}
              className="grid items-end gap-3 sm:grid-cols-[1fr_1.4fr_auto]"
            >
              <div className="space-y-1.5">
                <label htmlFor="silo-name" className="t-label block text-muted-foreground">
                  Silo name
                </label>
                <Input
                  id="silo-name"
                  value={name}
                  onChange={(e) => onName(e.target.value)}
                  placeholder="customers_es"
                  required
                  className="t-mono"
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="silo-uri" className="t-label block text-muted-foreground">
                  URI
                </label>
                <Input
                  id="silo-uri"
                  value={uri}
                  onChange={(e) => onUri(e.target.value)}
                  placeholder="csv:./data/customers.csv"
                  required
                  className="t-mono"
                />
              </div>
              <Button type="submit" disabled={submitting}>
                {submitting ? "Registering…" : "Register"}
              </Button>
            </form>
            <AlertBanner tone="info" className="mt-4">
              Accepted schemes:{" "}
              {SCHEMES.map((s, i) => (
                <code key={s} className="t-mono">
                  {s}
                  {i < SCHEMES.length - 1 ? " " : ""}
                </code>
              ))}
              . MESH_SILOS profiles the schema in place; no rows are moved.
            </AlertBanner>
          </CardContent>
        </Card>
      </motion.div>
    </AnimatePresence>
  );
}