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
  ChevronLeft,
  ChevronRight,
  Database,
  FileCode2,
  FileJson,
  FileSpreadsheet,
  KeyRound,
  Plus,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { PageShell } from "@/components/page-shell";
import { staggerContainer, staggerItem } from "@/components/page-transition";
import { AlertBanner } from "@/components/ui/alert-banner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, EmptyRow } from "@/components/ui/empty-state";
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

/**
 * Assets shown on a silo card before a "show all" toggle.
 *
 * A warehouse holds thousands of tables; rendering every one turns one card
 * into a page nobody can read. The count and the toggle keep the shape of the
 * silo visible without the wall.
 */
const ASSETS_PER_CARD = 8;

/**
 * Rows per page of the column catalogue.
 *
 * The whole catalogue is already in memory (one `/api/silos` response), so
 * this is not a fetch window — it is a *render* window. Unpaged, the table
 * drew one `<tr>` per column of every silo: 5 000 tables × 30 columns is
 * 150 000 rows and a DOM no browser enjoys.
 */
const CATALOGUE_PAGE = 50;

/** ``schema.name`` when the asset has a namespace, else just ``name``. */
function assetLabel(a: SiloSummary["assets"][number]): string {
  return [a.schema, a.name].filter(Boolean).join(".");
}

export default function SilosPage() {
  const silos = useResource<SiloSummary[]>(() => getSilos(), []);

  const [showForm, setShowForm] = React.useState(false);
  const [name, setName] = React.useState("");
  const [uri, setUri] = React.useState("");
  const [submitting, setSubmitting] = React.useState(false);

  // Per-silo "show all assets" toggle, and the catalogue's own pager/filter.
  const [expandedSilos, setExpandedSilos] = React.useState<Record<string, boolean>>({});
  const [catalogueFilter, setCatalogueFilter] = React.useState("");
  const [cataloguePage, setCataloguePage] = React.useState(0);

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

  // The catalogue is flattened once and filtered in the browser. Filtering is
  // what makes paging usable: a reader who wants one column does not page to
  // it, they type it.
  const catalogueRows = React.useMemo(() => {
    const f = catalogueFilter.trim().toLowerCase();
    const rows: { silo: string; asset: string; column: string; rowCount: number }[] = [];
    for (const s of list) {
      for (const a of s.assets) {
        const label = assetLabel(a);
        for (const c of a.columns) {
          if (f && !`${s.name} ${label} ${c}`.toLowerCase().includes(f)) continue;
          rows.push({ silo: s.name, asset: label, column: c, rowCount: a.row_count });
        }
      }
    }
    return rows;
  }, [list, catalogueFilter]);

  const cataloguePages = Math.max(1, Math.ceil(catalogueRows.length / CATALOGUE_PAGE));
  // Clamp: a reload that shrinks the catalogue must not leave the reader on a
  // page that no longer exists (the old table had no page at all, so nobody
  // notices a stale index — this one would render an empty table).
  const safePage = Math.min(cataloguePage, cataloguePages - 1);
  const catalogueSlice = catalogueRows.slice(
    safePage * CATALOGUE_PAGE,
    (safePage + 1) * CATALOGUE_PAGE,
  );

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
                  {(expandedSilos[s.name] ? s.assets : s.assets.slice(0, ASSETS_PER_CARD)).map((a) => {
                    const Icon = ICONS[a.kind] ?? Database;
                    const label = assetLabel(a);
                    return (
                      <div key={label} className="rounded-md bg-surface-1 p-2.5">
                        <div className="flex items-center gap-2">
                          <Icon aria-hidden className="h-3 w-3 shrink-0 text-muted-foreground" />
                          <code className="t-mono min-w-0 flex-1 truncate font-medium" title={label}>
                            {label}
                          </code>
                          <Badge size="sm" variant="soft">
                            {a.kind}
                          </Badge>
                        </div>
                        <p className="t-meta mt-1 text-muted-foreground">
                          {a.columns.length.toLocaleString()} column
                          {a.columns.length === 1 ? "" : "s"} ·{" "}
                          {/*
                            "not read" and "unavailable" are different facts and
                            are worded differently: the first is a policy on a
                            silo this large (one COUNT(*) per table is what makes
                            a warehouse unusable), the second is a table the
                            source would not answer for. Collapsing them would
                            report a decision as a failure.
                          */}
                          {a.row_count >= 0
                            ? `${a.row_count.toLocaleString()} rows`
                            : a.extras?.row_count_deferred
                              ? "row counts not read (silo too large)"
                              : "row count unavailable"}
                        </p>
                        {/*
                          The keys the *source* declares, when it declares any.
                          Reported only when reflecting the catalogue actually
                          happened (`keys_reflected`): a CSV and an unkeyed table
                          both have an empty key list, and printing "no keys" for
                          a file that has no constraints to declare would be a
                          finding the connector never made.
                        */}
                        {(a.primary_key?.length || a.foreign_keys?.length) ? (
                          <p className="t-meta mt-1 flex flex-wrap items-center gap-1">
                            <KeyRound
                              aria-hidden
                              className="h-3 w-3 shrink-0 text-muted-foreground"
                            />
                            {a.primary_key?.length ? (
                              <span className="t-mono">
                                PK {a.primary_key.join(", ")}
                              </span>
                            ) : null}
                            {a.foreign_keys?.length ? (
                              <span className="t-mono text-muted-foreground">
                                {a.primary_key?.length ? "· " : ""}
                                {a.foreign_keys.length} declared FK
                                {a.foreign_keys.length === 1 ? "" : "s"}
                              </span>
                            ) : null}
                          </p>
                        ) : a.extras?.keys_reflected ? (
                          <p className="t-meta mt-1 text-muted-foreground/70">
                            no keys declared
                          </p>
                        ) : null}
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
                              +{a.columns.length - 12} more
                            </span>
                          )}
                        </div>
                      </div>
                    );
                  })}
                  {s.assets.length > ASSETS_PER_CARD && (
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedSilos((m) => ({ ...m, [s.name]: !m[s.name] }))
                      }
                      className="t-meta w-full rounded-md border border-hairline px-2 py-1 text-muted-foreground transition-colors hover:text-foreground"
                    >
                      {expandedSilos[s.name]
                        ? "Show fewer"
                        : `Show all ${s.assets.length.toLocaleString()} assets`}
                    </button>
                  )}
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
              <div className="flex flex-wrap items-end justify-between gap-3">
                <div>
                  <CardTitle>Column catalogue</CardTitle>
                  <p className="t-meta text-muted-foreground">
                    Every column across every silo — the raw material the
                    evidence map is built from. Paged and filterable, so a
                    warehouse reads as a catalogue rather than a wall of rows.
                  </p>
                </div>
                <div className="relative">
                  <Search
                    aria-hidden
                    className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
                  />
                  <Input
                    value={catalogueFilter}
                    onChange={(e) => {
                      setCatalogueFilter(e.target.value);
                      setCataloguePage(0);
                    }}
                    placeholder="Filter silo, asset or column…"
                    aria-label="Filter the column catalogue"
                    className="h-8 w-64 pl-7"
                  />
                </div>
              </div>
            </CardHeader>
            <CardContent className="px-0 pb-0 pt-0">
              {silos.loading ? (
                <div className="px-5 pb-5">
                  <SkeletonTable rows={6} cols={4} />
                </div>
              ) : catalogueRows.length === 0 ? (
                <EmptyRow
                  colSpan={4}
                  title="No column matches the filter"
                  description="Clear the filter to see the whole catalogue."
                />
              ) : (
                <>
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
                      {catalogueSlice.map((r) => (
                        <TableRow key={`${r.silo}.${r.asset}.${r.column}`}>
                          <TableCell className="t-mono pl-5">{r.silo}</TableCell>
                          <TableCell className="t-mono text-muted-foreground">
                            {r.asset}
                          </TableCell>
                          <TableCell className="t-mono">{r.column}</TableCell>
                          <TableCell className="t-mono pr-5 text-right">
                            {r.rowCount < 0 ? "—" : r.rowCount.toLocaleString()}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                  <div className="flex flex-wrap items-center justify-between gap-3 border-t border-hairline px-5 py-3">
                    <span className="t-meta text-muted-foreground">
                      {safePage * CATALOGUE_PAGE + 1}–
                      {Math.min((safePage + 1) * CATALOGUE_PAGE, catalogueRows.length)} of{" "}
                      {catalogueRows.length.toLocaleString()} column
                      {catalogueRows.length === 1 ? "" : "s"}
                      {catalogueFilter ? " (filtered)" : ""}
                    </span>
                    <div className="flex items-center gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={safePage === 0}
                        onClick={() => setCataloguePage((p) => Math.max(0, p - 1))}
                      >
                        <ChevronLeft className="h-3.5 w-3.5" />
                        Previous
                      </Button>
                      <span className="t-mono text-muted-foreground">
                        {safePage + 1} / {cataloguePages}
                      </span>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={safePage >= cataloguePages - 1}
                        onClick={() =>
                          setCataloguePage((p) => Math.min(cataloguePages - 1, p + 1))
                        }
                      >
                        Next
                        <ChevronRight className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                </>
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