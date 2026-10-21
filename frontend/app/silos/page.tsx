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
import { useDataSource } from "@/components/data-source-provider";
import { useResource } from "@/components/use-resource";
import { getSiloAssets, getSilos, registerSilo } from "@/lib/api";
import catalogue from "@/lib/i18n/routes/silos.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";
import type { Page, SiloAsset, SiloSummary } from "@/lib/types";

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
 * Assets shown on a silo card.
 *
 * A warehouse holds thousands of tables; rendering every one turns one card
 * into a page nobody can read. The card fetches exactly this many (its own
 * request, bounded), and points at the catalogue for the rest.
 */
const ASSETS_PER_CARD = 8;

/**
 * Rows per page of the column catalogue.
 *
 * This is a **fetch** window now, not only a render window. The catalogue is
 * the one list whose size is a function of the customer's warehouse, and the
 * old design downloaded all of it: measured at 3 000 tables that was a
 * 1 044 KB `/api/silos` response, parsed by the browser to draw 50 rows. The
 * server pages it now (`/api/silos/{name}/assets`), so this number bounds the
 * request as well as the DOM.
 */
const CATALOGUE_PAGE = 50;

const EMPTY_PAGE: Page<SiloAsset> = { items: [], total: 0, count: 0, offset: 0, limit: 0 };

/**
 * Delay a rapidly-changing value.
 *
 * The catalogue filter is applied **server-side**, so without this every
 * keystroke would be a request. 250 ms is under the threshold where a reader
 * notices the lag and well above typing speed.
 */
function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = React.useState(value);
  React.useEffect(() => {
    const id = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(id);
  }, [value, ms]);
  return settled;
}

/** ``schema.name`` when the asset has a namespace, else just ``name``. */
function assetLabel(a: SiloAsset): string {
  return [a.schema, a.name].filter(Boolean).join(".");
}

/**
 * The **name of the file**, and nothing else.
 *
 * A silo's URI is an **absolute** path, and on a real installation it lives
 * inside the operator's home directory. Printing it in a screenshot of the
 * product puts a stranger's home directory in the picture, and it is noise
 * for the operator too.
 *
 * Keeping the last **two** segments (`engines5/clientes.csv`) is tempting and
 * wrong: the parent folder *is* the user's home folder when the file sits in
 * it (`C:\Users\<someone>\report.csv` → `<someone>/report.csv`), so the rule
 * leaks exactly the thing it was written to hide. The front band does not know
 * where the personal part of the path ends — the API reports no project root
 * — so the only slice that cannot leak is the name of the file itself. The
 * silo name is already on the card next to it.
 *
 * The proper fix belongs to the backend: a silo summary should carry a path
 * **relative to the project**. That is declared in `docs/CLOSURE_FRONT.md` §9.
 */
function fileName(uri: string): string {
  const parts = uri.split(/[\\/]/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : uri;
}

/**
 * The first few assets of one silo, for its card.
 *
 * Its own request rather than a slice of a shared catalogue: the card renders
 * at most ``ASSETS_PER_CARD`` assets, so that is all it asks for. Before, the
 * card was a view over a list the page already held in full — which is exactly
 * the design that made the payload scale with the warehouse.
 */
function SiloCardAssets({ silo }: { silo: SiloSummary }) {
  const { t, n } = useI18n();
  const page = useResource<Page<SiloAsset>>(
    () => getSiloAssets(silo.name, { limit: ASSETS_PER_CARD, offset: 0 }),
    [silo.name],
  );

  if (page.loading) {
    return (
      <div className="space-y-2">
        <Skeleton className="h-14 w-full" variant="block" />
        <Skeleton className="h-14 w-full" variant="block" />
      </div>
    );
  }

  const items = page.data?.items ?? [];
  const hidden = (page.data?.total ?? 0) - items.length;

  return (
    <>
      {items.map((a) => {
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
              {t("app.silos.asset.columns", {
                count: n(a.columns.length),
                noun: a.columns.length === 1
                  ? t("app.silos.noun.column")
                  : t("app.silos.noun.columns"),
              })} ·{" "}
              {/*
                "not read" and "unavailable" are different facts and are
                worded differently: the first is a policy on a silo this large
                (one COUNT(*) per table is what makes a warehouse unusable),
                the second is a table the source would not answer for.
                Collapsing them would report a decision as a failure.
              */}
              {a.row_count >= 0
                ? t("app.silos.asset.rows", { count: n(a.row_count) })
                : a.extras?.row_count_deferred
                  ? t("app.silos.asset.rowsDeferred")
                  : t("app.silos.asset.rowsUnavailable")}
            </p>
            {/*
              The keys the *source* declares, when it declares any. Reported
              only when reflecting the catalogue actually happened
              (`keys_reflected`): a CSV and an unkeyed table both have an empty
              key list, and printing "no keys" for a file that has no
              constraints to declare would be a finding the connector never
              made.
            */}
            {(a.primary_key?.length || a.foreign_keys?.length) ? (
              <p className="t-meta mt-1 flex flex-wrap items-center gap-1">
                <KeyRound aria-hidden className="h-3 w-3 shrink-0 text-muted-foreground" />
                {a.primary_key?.length ? (
                  <span className="t-mono">PK {a.primary_key.join(", ")}</span>
                ) : null}
                {a.foreign_keys?.length ? (
                  <span className="t-mono text-muted-foreground">
                    {a.primary_key?.length ? "· " : ""}
                    {t("app.silos.asset.declaredFk", {
                      count: n(a.foreign_keys.length),
                      noun: a.foreign_keys.length === 1
                        ? t("app.silos.asset.fkNoun.one")
                        : t("app.silos.asset.fkNoun.many"),
                    })}
                  </span>
                ) : null}
              </p>
            ) : a.extras?.keys_reflected ? (
              <p className="t-meta mt-1 text-muted-foreground/70">{t("app.silos.asset.noKeys")}</p>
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
                  {t("app.silos.asset.moreColumns", { count: n(a.columns.length - 12) })}
                </span>
              )}
            </div>
          </div>
        );
      })}
      {hidden > 0 && (
        <a
          href="#catalogue"
          className="t-meta block w-full rounded-md border border-hairline px-2 py-1 text-center text-muted-foreground transition-colors hover:text-foreground"
        >
          {t("app.silos.asset.moreInCatalogue", { count: n(hidden) })}
        </a>
      )}
    </>
  );
}

registerCatalogue("silos", catalogue);

export default function SilosPage() {
  const { t, n } = useI18n();
  const silos = useResource<Page<SiloSummary>>(() => getSilos(), []);
  const { unverified } = useDataSource();

  const [showForm, setShowForm] = React.useState(false);
  const [name, setName] = React.useState("");
  const [uri, setUri] = React.useState("");
  const [submitting, setSubmitting] = React.useState(false);

  // The catalogue is server-paged: which silo, which page, and the filter the
  // server applies. There is no client-side copy of the catalogue any more.
  const [catalogueSilo, setCatalogueSilo] = React.useState("");
  const [catalogueFilter, setCatalogueFilter] = React.useState("");
  const [cataloguePage, setCataloguePage] = React.useState(0);

  const list = React.useMemo(() => silos.data?.items ?? [], [silos.data]);

  const totals = React.useMemo(() => {
    let assets = 0;
    let columns = 0;
    let rows = 0;
    for (const s of list) {
      assets += s.assets;
      columns += s.columns;
      rows += s.rows;
    }
    return { assets, columns, rows };
  }, [list]);

  const activeSilo = catalogueSilo || list[0]?.name || "";
  const filter = useDebounced(catalogueFilter, 250);
  const catalogue = useResource<Page<SiloAsset>>(
    () =>
      activeSilo
        ? getSiloAssets(activeSilo, {
          limit: CATALOGUE_PAGE,
          offset: cataloguePage * CATALOGUE_PAGE,
          q: filter,
        })
        : Promise.resolve(EMPTY_PAGE),
    [activeSilo, cataloguePage, filter],
  );

  const catalogueRows = React.useMemo(() => {
    const rows: { silo: string; asset: string; column: string; rowCount: number }[] = [];
    for (const a of catalogue.data?.items ?? []) {
      const label = assetLabel(a);
      for (const c of a.columns) {
        rows.push({ silo: a.silo || activeSilo, asset: label, column: c, rowCount: a.row_count });
      }
    }
    return rows;
  }, [catalogue.data, activeSilo]);

  // `total` from the server is a count **after every filter**, and it counts
  // assets rather than columns, because assets are what the route pages over.
  const catalogueTotal = catalogue.data?.total ?? 0;
  const cataloguePages = Math.max(1, Math.ceil(catalogueTotal / CATALOGUE_PAGE));
  // Clamp: a reload that shrinks the catalogue must not leave the reader on a
  // page that no longer exists.
  const safePage = Math.min(cataloguePage, cataloguePages - 1);

  const onSubmit = React.useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      if (!name.trim() || !uri.trim()) return;
      setSubmitting(true);
      try {
        await registerSilo(name.trim(), uri.trim());
        toast.success(t("app.silos.toast.registered"), {
          // The name of the file, not the path the operator typed: a toast
          // outlives the form, so an absolute path echoed here would sit in
          // the DOM — and in the screenshot — long after the form closed.
          description: `${name.trim()} → ${fileName(uri.trim())}`,
        });
        setName("");
        setUri("");
        setShowForm(false);
        silos.reload();
      } catch (err) {
        toast.error(t("app.silos.toast.failed"), {
          // The message comes from the backend, which writes in English, so it
          // is declared as English instead of being read with Spanish phonetics.
          description: <span lang="en">{err instanceof Error ? err.message : String(err)}</span>,
        });
      } finally {
        setSubmitting(false);
      }
    },
    [name, uri, silos, t],
  );

  return (
    <PageShell
      reads={["/api/silos"]}
      title={t("app.silos.title")}
      subtitle={t("app.silos.subtitle")}
      status={
        silos.loading
          ? { label: t("app.silos.status.loading"), tone: "neutral" }
          : unverified
            ? { label: t("app.silos.status.notRead"), tone: "neutral" }
            : {
              label: t("app.silos.status.count", {
                count: n(list.length),
                noun: list.length === 1 ? t("app.silos.noun.silo") : t("app.silos.noun.silos"),
              }),
              tone: list.length ? "match" : "neutral",
            }
      }
      showRunWeave={false}
    >
      <DataSourceCallout />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold">{t("app.silos.section.registered")}</h2>
          <p className="t-meta text-muted-foreground">
            {t("app.silos.section.schemaNote")}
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
            {t("common.refresh")}
          </Button>
          <Button size="sm" onClick={() => setShowForm((v) => !v)} aria-expanded={showForm}>
            {showForm ? (
              <X aria-hidden className="h-3.5 w-3.5" />
            ) : (
              <Plus aria-hidden className="h-3.5 w-3.5" />
            )}
            {showForm ? t("app.silos.cancel") : t("app.silos.addSilo")}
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
          title={t("app.silos.empty.title")}
          description={t("app.silos.empty.description")}
          action={
            <Button size="sm" onClick={() => setShowForm(true)}>
              <Plus aria-hidden className="h-3.5 w-3.5" />
              {t("app.silos.empty.action")}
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
                      {/*
                        The name of the file, never the path.

                        The API answers with the **absolute** path of the file,
                        which on a real installation is inside the operator's
                        home directory: `C:\Users\<someone>\…`. Printing that
                        in a screenshot of the product puts a stranger's home
                        directory in the picture, and it is noise for the
                        operator too — the silo's name, already on the card,
                        is what identifies it.

                        The `title` carries the same safe string, so a label
                        the box cuts short can still be read whole, without
                        the path ever entering the DOM.
                      */}
                      <p className="t-mono truncate text-muted-foreground" title={fileName(s.uri)}>
                        {fileName(s.uri)}
                      </p>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="flex-1 space-y-2.5">
                  <SiloCardAssets silo={s} />
                </CardContent>
              </Card>
            </motion.div>
          ))}
        </motion.div>
      )}

      {list.length > 0 && (
        <>
          <MetricGrid cols={4}>
            <Metric size="md" label={t("app.silos.metric.silos")} value={list.length} icon={Database} />
            <Metric size="md" label={t("app.silos.metric.assets")} value={totals.assets} />
            <Metric size="md" label={t("app.silos.metric.columns")} value={n(totals.columns)} />
            <Metric
              size="md"
              label={t("app.silos.metric.rows")}
              value={n(totals.rows)}
              hint={t("app.silos.metric.rowsHint")}
            />
          </MetricGrid>

          <Card>
            <CardHeader>
              <div
                id="catalogue"
                className="flex flex-wrap items-end justify-between gap-3"
              >
                <div>
                  <CardTitle>{t("app.silos.catalogue.title")}</CardTitle>
                  <p className="t-meta text-muted-foreground">
                    {t("app.silos.catalogue.description")}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <label className="sr-only" htmlFor="catalogue-silo">
                    {t("app.silos.catalogue.siloLabel")}
                  </label>
                  <select
                    id="catalogue-silo"
                    value={activeSilo}
                    onChange={(e) => {
                      setCatalogueSilo(e.target.value);
                      setCataloguePage(0);
                    }}
                    className="t-mono h-8 rounded-md border border-hairline bg-surface-1 px-2 text-foreground"
                  >
                    {list.map((s) => (
                      <option key={s.name} value={s.name}>
                        {t("app.silos.catalogue.option", {
                          name: s.name,
                          count: n(s.assets),
                          noun: s.assets === 1 ? t("app.silos.noun.asset") : t("app.silos.noun.assets"),
                        })}
                      </option>
                    ))}
                  </select>
                  <div className="relative">
                    <Search
                      aria-hidden
                      className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
                    />
                    <Input
                      id="catalogue-filter"
                      name="catalogue-filter"
                      type="search"
                      value={catalogueFilter}
                      onChange={(e) => {
                        setCatalogueFilter(e.target.value);
                        setCataloguePage(0);
                      }}
                      placeholder={t("app.silos.catalogue.filterPlaceholder")}
                      aria-label={t("app.silos.catalogue.filterLabel")}
                      autoComplete="off"
                      className="h-8 w-56 pl-7"
                    />
                  </div>
                </div>
              </div>
            </CardHeader>
            <CardContent className="px-0 pb-0 pt-0">
              {catalogue.loading ? (
                <div className="px-5 pb-5">
                  <SkeletonTable rows={6} cols={4} />
                </div>
              ) : catalogue.loading === false && catalogue.error ? (
                <div className="px-5 pb-5">
                  <ErrorState message={catalogue.error} onRetry={catalogue.reload} />
                </div>
              ) : catalogueRows.length === 0 ? (
                <EmptyRow
                  colSpan={4}
                  title={
                    catalogueTotal === 0 && !filter
                      ? t("app.silos.catalogue.empty.noAssets")
                      : t("app.silos.catalogue.empty.noMatch")
                  }
                  description={t("app.silos.catalogue.empty.clear")}
                />
              ) : (
                <>
                  <Table density="compact">
                    <TableHeader>
                      <TableRow>
                        <TableHead className="pl-5">{t("app.silos.column.silo")}</TableHead>
                        <TableHead>{t("app.silos.column.asset")}</TableHead>
                        <TableHead>{t("app.silos.column.column")}</TableHead>
                        <TableHead className="text-right">{t("app.silos.column.rows")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {catalogueRows.map((r) => (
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
                      {/*
                        `total` counts **assets**, because assets are what the
                        route pages over, and it is after every filter. The
                        column count on this page is a different and smaller
                        number, so it is named separately rather than folded
                        into "of N" — the old text said "of N columns" over a
                        list of all of them, which nothing could check.
                      */}
                      {t("app.silos.catalogue.summary", {
                        from: n(safePage * CATALOGUE_PAGE + 1),
                        to: n(safePage * CATALOGUE_PAGE + (catalogue.data?.count ?? 0)),
                        total: n(catalogueTotal),
                        filtered: filter ? t("app.silos.catalogue.filtered") : "",
                        count: n(catalogueRows.length),
                        noun: catalogueRows.length === 1
                          ? t("app.silos.noun.column")
                          : t("app.silos.noun.columns"),
                      })}
                    </span>
                    <div className="flex items-center gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={safePage === 0}
                        onClick={() => setCataloguePage((p) => Math.max(0, p - 1))}
                      >
                        <ChevronLeft className="h-3.5 w-3.5" />
                        {t("app.silos.previous")}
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
                        {t("app.silos.next")}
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
  const { t } = useI18n();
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
                  {t("app.silos.form.name")}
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
                {submitting ? t("app.silos.form.registering") : t("app.silos.form.register")}
              </Button>
            </form>
            <AlertBanner tone="info" className="mt-4">
              {t("app.silos.form.schemesLabel")}{" "}
              {SCHEMES.map((s, i) => (
                <code key={s} className="t-mono">
                  {s}
                  {i < SCHEMES.length - 1 ? " " : ""}
                </code>
              ))}
              . {t("app.silos.form.schemesNote")}
            </AlertBanner>
          </CardContent>
        </Card>
      </motion.div>
    </AnimatePresence>
  );
}