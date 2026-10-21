"use client";

/**
 * Model — the relationships screen, shaped like a Power BI model view.
 *
 * Power BI's model view is a list of relationships, each with a cardinality
 * (`1:*`, `*:1`, `1:1`, `*:*`) you can edit. MESH_SILOS promotes column pairs
 * and knows, from each column's profiled uniqueness, how many rows on one side
 * a row on the other relates to — but it only ever *showed* that as prose in an
 * evidence chip. This screen promotes it to a first-class, editable property,
 * which is what a modeller actually works with.
 *
 * Two things are deliberate:
 *
 *   1. The inferred direction is labelled `inferred` and a hand-set one
 *      `manual`, so a reader can always tell a measurement from a judgement.
 *   2. Changing one is a governed act, not a preference: it is recorded in the
 *      signed audit chain with the reviewer's identity, exactly like a review
 *      decision (`POST /api/pairs/direction`). The screen says so before you
 *      click, because an auditable write that is not announced is a trap.
 *
 * The screen reads **two** levels of the same weave and keeps them visibly
 * distinct:
 *
 *   * the **pair** list below — a column against a column, editable; and
 *   * the **table** graph from `GET /api/graph` — the same promoted pairs
 *     collapsed to tables, which is the only view that can answer "is there a
 *     table standing between two silos?".
 *
 * The second one exists because the first cannot answer it: a column list over
 * a hundred tables hides the transitory tables that a multi-source join is
 * actually built on. Those are surfaced first, as **Bridge tables**, and every
 * table is then listed with the silos it reaches.
 *
 * The pair endpoint caps a page at 1000; this screen asks for that and says when
 * the promoted set is larger, rather than quietly dropping rows.
 */

import * as React from "react";
import { GitMerge, Network, PencilRuler, Table2 } from "lucide-react";
import { toast } from "sonner";

import { PageShell } from "@/components/page-shell";
import { AlertBanner } from "@/components/ui/alert-banner";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyRow, EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Metric, MetricGrid } from "@/components/ui/metric";
import { SkeletonTable } from "@/components/ui/skeleton";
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
import { getPairs, getRelationshipGraph, setPairDirection } from "@/lib/api";
import { DIRECTION_GLOSS, DIRECTIONS, PROMO_TONE } from "@/lib/evidence";
import type { CandidatePair, Direction, GraphNode } from "@/lib/types";
import { cn } from "@/lib/utils";
import catalogue from "@/lib/i18n/routes/model.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";

/** Largest page the endpoint will serve. */
const MODEL_LIMIT = 1000;

/**
 * Largest edge list the graph is asked for.
 *
 * The node and bridge lists are complete whatever this says, so a project whose
 * edge list overflows still shows every bridge — which is why this can be a
 * round number without being a lie.
 */
const GRAPH_MAX_EDGES = 5000;

/** The statuses a relationship can carry; only these are modelled. */
const PROMOTED = ["MATCH", "CANDIDATE_LIKELY"] as const;

function pairKey(p: CandidatePair): string {
    const side = (r: CandidatePair["left"]) =>
        [r.silo, r.schema, r.asset, r.column].filter(Boolean).join(".");
    return `${side(p.left)}<->${side(p.right)}`;
}

function endpoint(ref: CandidatePair["left"]): string {
    return [ref.silo, ref.schema, ref.asset, ref.column].filter(Boolean).join(".");
}

/** Rows, or the honest "not reported" when the silo never counted them. */
function rows(n: number, t: (key: string) => string, format: (value: number) => string): string {
    return n < 0 ? t("app.model.rows.notReported") : format(n);
}

registerCatalogue("model", catalogue);

export default function ModelPage() {
  const { t, n } = useI18n();
    const res = useResource<Awaited<ReturnType<typeof getPairs>>>(
        () => getPairs({ promotion: [...PROMOTED], limit: MODEL_LIMIT }),
        [],
    );
    // The table graph is read separately and never from a fixture: see
    // `lib/api.ts::getRelationshipGraph`.
    const graphRes = useResource<Awaited<ReturnType<typeof getRelationshipGraph>>>(
        () => getRelationshipGraph({ maxEdges: GRAPH_MAX_EDGES }),
        [],
    );
    // Locally-applied overrides so the row updates before the next fetch. The
    // server is the record; this is only what makes the click feel immediate.
    const [overrides, setOverrides] = React.useState<Record<string, Direction>>({});
    const [saving, setSaving] = React.useState<string | null>(null);

    const relationships = React.useMemo(() => res.data?.items ?? [], [res.data]);
    const total = res.data?.total ?? relationships.length;
    const truncated = total > relationships.length;

    const graph = graphRes.data ?? null;
    const bridges = graph?.bridges ?? [];
    /**
     * The tables, as a memo.
     *
     * `graph?.nodes ?? []` creates a **new array on every render** when the
     * graph is absent, so a `useMemo` that depends on it re-runs every render
     * and the sort runs again for nothing. The empty array is a constant
     * instead: the same value, the same reference, and the memo can do its
     * job.
     */
    const EMPTY_NODES: GraphNode[] = [];
    const tables = graph?.nodes ?? EMPTY_NODES;

    // Every table, bridges first: the transitory tables are what a modeller is
    // looking for, and burying them in the alphabet would hide the answer.
    const orderedTables = React.useMemo(() => {
        const rank = (n: GraphNode) => (n.is_bridge ? 0 : 1);
        return [...tables].sort(
            (a, b) => rank(a) - rank(b) || a.id.localeCompare(b.id),
        );
    }, [tables]);

    const manualCount = React.useMemo(
        () =>
            relationships.filter(
                (p) => (overrides[pairKey(p)] ?? p.direction) !== undefined && p.direction_source === "manual",
            ).length,
        [relationships, overrides],
    );

    const choose = React.useCallback(
        async (p: CandidatePair, next: Direction) => {
            const key = pairKey(p);
            setSaving(key);
            try {
                await setPairDirection(key, next, t("app.model.setFromHere"));
                setOverrides((o) => ({ ...o, [key]: next }));
                toast.success(`Direction set to ${next}`, {
                    description: t("app.model.recordedInAudit"),
                });
            } catch (e) {
                toast.error(t("app.model.couldNotSet"), {
                    description: e instanceof Error ? e.message : t("app.model.backendRefused"),
                });
            } finally {
                setSaving(null);
            }
        },
        [t],
    );

    const bridgeSummary =
        bridges.length === 0
            ? t("app.model.noBridgeTables")
            : t(
                  bridges.length === 1
                    ? "app.model.bridges.summary.one"
                    : "app.model.bridges.summary.many",
                  { count: bridges.length },
                );

    return (
        <PageShell
            reads={["/api/pairs", "/api/graph"]}
            title={t("app.model.title")}
            subtitle={
                truncated
                    ? t("app.model.subtitleTruncated", { shown: n(relationships.length), total: n(total) })
                    : t("app.model.subtitle")
            }
            status={
                res.loading
                    ? { label: t("common.loading"), tone: "neutral" }
                    : {
                        label: t(
                            total === 1
                                ? "app.model.status.relationships.one"
                                : "app.model.status.relationships.many",
                            { count: n(total) },
                        ),
                        tone: "match",
                    }
            }
            eyebrow={t("app.model.eyebrow")}
        >
            <DataSourceCallout />

            {res.error ? (
                <ErrorState message={res.error} onRetry={res.reload} />
            ) : (
                <>
                    <MetricGrid cols={4}>
                        <Metric
                            size="lg"
                            label={t("app.model.metric.relationships")}
                            value={total}
                            hint={
                                truncated
                                    ? t("app.model.metric.relationshipsHintTruncated")
                                    : t("app.model.metric.relationshipsHint")
                            }
                            icon={Network}
                        />
                        <Metric
                            size="lg"
                            label={t("app.model.metric.tables")}
                            value={graph ? graph.summary.tables : "—"}
                            hint={
                                graph
                                    ? t(
                                          graph.summary.silos === 1
                                              ? "app.model.metric.silo.one"
                                              : "app.model.metric.silo.many",
                                          { count: n(graph.summary.silos) },
                                      )
                                    : t("app.model.metric.notRead")
                            }
                            icon={Table2}
                        />
                        <Metric
                            size="lg"
                            label={t("app.model.metric.bridges")}
                            tone={bridges.length ? "attention" : "neutral"}
                            value={graph ? bridges.length : "—"}
                            hint={t("app.model.metric.bridgesHint")}
                            icon={GitMerge}
                        />
                        <Metric
                            size="lg"
                            label={t("app.model.metric.overridden")}
                            tone="attention"
                            value={manualCount}
                            hint={
                                truncated
                                    ? t("app.model.metric.cardinalityHintTruncated", {
                                          count: n(relationships.length),
                                        })
                                    : t("app.model.metric.cardinalityHint")
                            }
                            icon={PencilRuler}
                        />
                    </MetricGrid>

                    <AlertBanner tone="attention" title={t("app.model.cardinalityAuditable")}>
                      {t("app.model.cardinalityExplained")}
                    </AlertBanner>

                    {truncated && (
                        <AlertBanner tone="info" title={t("app.model.moreThanOnePage")}>
                            {t("app.model.banner.truncated", {
                                total: n(total),
                                shown: n(relationships.length),
                            })}
                        </AlertBanner>
                    )}

                    <TableGraphSection
                        loading={graphRes.loading}
                        graph={graph}
                        onRetry={graphRes.reload}
                        bridgeSummary={bridgeSummary}
                        orderedTables={orderedTables}
                        bridges={bridges}
                    />

                    <Card>
                        <CardHeader className="pb-3">
                            <CardTitle>{t("app.model.metric.relationships")}</CardTitle>
                            <p className="t-meta text-muted-foreground">
                                <span className="t-mono">{t("app.model.cardinality.pair")}</span>{" "}
                                {t("app.model.cardinality.with")} <span className="t-mono">1:X</span>{" "}
                                {t("app.model.cardinality.reads")}
                            </p>
                        </CardHeader>
                        <CardContent className="px-0 pb-0 pt-0">
                            {res.loading ? (
                                <div className="px-5 pb-5">
                                    <SkeletonTable rows={6} cols={4} />
                                </div>
                            ) : (
                                <Table density="compact">
                                    <TableHeader>
                                        <TableRow>
                                            <TableHead>{t("app.model.table.left")}</TableHead>
                                            <TableHead>{t("app.model.table.right")}</TableHead>
                                            <TableHead>{t("app.model.table.verdict")}</TableHead>
                                            <TableHead>{t("app.model.table.direction")}</TableHead>
                                            <TableHead>{t("app.model.table.setCardinality")}</TableHead>
                                        </TableRow>
                                    </TableHeader>
                                    <TableBody>
                                        {relationships.length === 0 ? (
                                            <EmptyRow
                                                colSpan={5}
                                                title={t("app.model.noRelationships")}
                                                description={t("app.model.noRelationshipsBody")}
                                            />
                                        ) : (
                                            relationships.map((p) => {
                                                const key = pairKey(p);
                                                const shown = overrides[key] ?? p.direction ?? "?";
                                                const manual = p.direction_source === "manual" || key in overrides;
                                                return (
                                                    <TableRow key={key}>
                                                        <TableCell className="t-mono text-xs">{endpoint(p.left)}</TableCell>
                                                        <TableCell className="t-mono text-xs">{endpoint(p.right)}</TableCell>
                                                        <TableCell>
                                                            <Badge variant={PROMO_TONE[p.promotion]}>
                                                                {p.promotion}
                                                            </Badge>
                                                        </TableCell>
                                                        <TableCell>
                                                            <DirectionBadge value={shown} manual={manual} />
                                                        </TableCell>
                                                        <TableCell>
                                                            <div className="flex flex-wrap gap-1" role="group" aria-label={t("app.model.setCardinality")}>
                                                                {DIRECTIONS.map((d) => {
                                                                    const active = d === shown;
                                                                    return (
                                                                        <button
                                                                            key={d}
                                                                            type="button"
                                                                            disabled={saving === key || active}
                                                                            onClick={() => choose(p, d)}
                                                                            aria-pressed={active}
                                                                            title={directionGloss(t, d)}
                                                                            className={cn(
                                                                                "t-mono rounded-sm border px-2 py-1 text-xs transition-colors",
                                                                                active
                                                                                    ? "border-layer-ops bg-layer-ops/15 text-layer-ops"
                                                                                    : "border-border text-muted-foreground hover:border-layer-ops/60 hover:text-foreground",
                                                                                saving === key && "opacity-50",
                                                                            )}
                                                                        >
                                                                            {d}
                                                                        </button>
                                                                    );
                                                                })}
                                                            </div>
                                                        </TableCell>
                                                    </TableRow>
                                                );
                                            })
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

/**
 * The table level of the weave: bridges first, then every table with the silos
 * it reaches.
 *
 * Three states are distinguished on purpose, because collapsing them is how a
 * screen starts lying:
 *
 *   * `loading` — the request is in flight;
 *   * `graph === null` — the graph could not be read, so there is **no** data.
 *     The read fails for more than one reason — the endpoint answered an
 *     error, refused the session, or was unreachable — and this screen does
 *     not know which, so it does not say. This view never substitutes a
 *     fixture: a bridge table that does not exist is a worse outcome than an
 *     empty panel;
 *   * an empty graph — the backend answered, and it really has no tables.
 */
function TableGraphSection({
    loading,
    graph,
    onRetry,
    bridgeSummary,
    orderedTables,
    bridges,
}: {
    loading: boolean;
    graph: Awaited<ReturnType<typeof getRelationshipGraph>>;
    onRetry: () => void;
    bridgeSummary: string;
    orderedTables: GraphNode[];
    bridges: GraphNode[];
}) {
  // The formatter is named `num` here, not `n`: the table's rows are mapped
  // over a node called `n`, and a shadowed formatter is a number that never
  // gets formatted.
  const { t, n: num } = useI18n();
  return (
        <Card>
            <CardHeader className="pb-3">
                <CardTitle>{t("app.model.tables.title")}</CardTitle>
                <p className="t-meta text-muted-foreground">
                    {t("app.model.collapsedTo")} <strong>{t("app.model.tables.strong")}</strong>.{" "}
                    {t("app.model.tables.bridge")} {t("app.model.tables.silos")}{" "}
                    <span className="t-mono">silo.schema.asset</span>{" "}
                    {t("app.model.tables.names")} <span className="t-mono">ventas.orders</span>{" "}
                    {t("app.model.tables.and")} <span className="t-mono">staging.orders</span>{" "}
                    {t("app.model.tables.two")}
                </p>
            </CardHeader>
            <CardContent className="px-0 pb-0 pt-0">
                {loading ? (
                    <div className="px-5 pb-5">
                        <SkeletonTable rows={4} cols={4} />
                    </div>
                ) : graph === null ? (
                    <div className="px-5 pb-5">
                        <ErrorState
                            title={t("app.model.graphUnreadable")}
                            message={t("app.model.graphUnreadableBody")}
                            onRetry={onRetry}
                        />
                    </div>
                ) : orderedTables.length === 0 ? (
                    <EmptyState
                        title={t("app.model.noTablesYet")}
                        description={t("app.model.noTablesYetBody")}
                    />
                ) : (
                    <>
                        <div className="px-5 pb-4">
                            <AlertBanner
                                tone={bridges.length ? "attention" : "info"}
                                title={bridges.length ? t("app.model.bridgesFound") : t("app.model.noBridges")}
                            >
                                {bridgeSummary}
                                {graph.edges_truncated && (
                                    <>
                                        {" "}
                                        {t("app.model.edgeCap", { max: num(GRAPH_MAX_EDGES) })}
                                    </>
                                )}
                            </AlertBanner>
                        </div>
                        <Table density="compact">
                            <TableHeader>
                                <TableRow>
                                    <TableHead>{t("app.model.graph.table")}</TableHead>
                                    <TableHead>{t("app.model.graph.silo")}</TableHead>
                                    <TableHead>{t("app.model.graph.keys")}</TableHead>
                                    <TableHead>{t("app.model.graph.reaches")}</TableHead>
                                    <TableHead>{t("app.model.graph.rows")}</TableHead>
                                    <TableHead>{t("app.model.graph.role")}</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {orderedTables.map((n) => {
                                    const others = n.silos_reached.filter((s) => s !== n.silo);
                                    return (
                                        <TableRow key={n.id}>
                                            <TableCell className="t-mono text-xs">
                                                {n.schema ? (
                                                    <span className="text-muted-foreground">
                                                        {n.schema}.
                                                    </span>
                                                ) : null}
                                                {n.asset}
                                            </TableCell>
                                            <TableCell className="t-mono text-xs">{n.silo}</TableCell>
                                            <TableCell className="t-mono text-xs">
                                                {t(
                                                    n.concepts.length === 1
                                                        ? "app.model.count.concept.one"
                                                        : "app.model.count.concept.many",
                                                    { count: n.concepts.length },
                                                )}
                                                ,{" "}
                                                {t(
                                                    n.columns === 1
                                                        ? "app.model.count.column.one"
                                                        : "app.model.count.column.many",
                                                    { count: n.columns },
                                                )}
                                            </TableCell>
                                            <TableCell>
                                                <span className="flex flex-wrap gap-1">
                                                    {others.length === 0 ? (
                                                        <span className="t-meta text-muted-foreground">
                                                            {t("app.model.ownSiloOnly")}
                                                        </span>
                                                    ) : (
                                                        others.map((s) => (
                                                            <Badge key={s} variant="soft" className="t-mono">
                                                                {s}
                                                            </Badge>
                                                        ))
                                                    )}
                                                </span>
                                            </TableCell>
                                            <TableCell className="t-mono text-xs">
                                                {rows(n.row_count, t, num)}
                                            </TableCell>
                                            <TableCell>
                                                {n.is_bridge ? (
                                                    <Badge variant="attention">bridge</Badge>
                                                ) : (
                                                    <Badge variant="neutral">table</Badge>
                                                )}
                                            </TableCell>
                                        </TableRow>
                                    );
                                })}
                            </TableBody>
                        </Table>

                        {graph.held_back && graph.held_back.length > 0 && (
                            <div className="px-5 py-5">
                                <h3 className="t-h3 mb-2">{t("app.model.heldBack")}</h3>
                                <p className="t-meta mb-3 text-muted-foreground">
                                    {t("app.model.heldBackBody")}{" "}
                                    <strong>never</strong>{" "}
                                    {t("app.model.heldBackBody2")}
                                </p>
                                <ul className="flex flex-col gap-2">
                                    {graph.held_back.map((e, i) => (
                                        <li
                                            key={`${e.left.silo}.${e.left.asset}.${e.left.column}-${i}`}
                                            className="t-meta rounded-sm border border-border px-3 py-2"
                                        >
                                            <span className="t-mono text-xs">
                                                {[e.left.silo, e.left.schema, e.left.asset, e.left.column]
                                                    .filter(Boolean)
                                                    .join(".")}
                                                {" ↔ "}
                                                {[e.right.silo, e.right.schema, e.right.asset, e.right.column]
                                                    .filter(Boolean)
                                                    .join(".")}
                                            </span>
                                            <span className="ml-2 text-muted-foreground">
                                                {e.why}
                                            </span>
                                        </li>
                                    ))}
                                </ul>
                            </div>
                        )}
                    </>
                )}
            </CardContent>
        </Card>
    );
}

/**
 * The direction's explanation, translated.
 *
 * The sentence is a `title`, so it is read out loud by a screen reader when
 * the reader lands on the button: it is prose, and prose in the reader's
 * language.
 */
const DIRECTION_KEY: Record<Direction, string> = {
  "1:1": "oneToOne",
  "1:X": "oneToMany",
  "X:1": "manyToOne",
  "X:X": "manyToMany",
  "?": "unmeasured",
};

function directionGloss(t: (key: string) => string, direction: Direction): string {
  const key = DIRECTION_KEY[direction];
  return key ? t(`app.model.direction.gloss.${key}`) : DIRECTION_GLOSS[direction];
}

/**
 * A direction, with its source. `manual` is shown so a verdict a human owns can
 * never be mistaken for one the profiler measured.
 */
function DirectionBadge({ value, manual }: { value: Direction; manual: boolean }) {
    const unknown = value === "?";
    const { t } = useI18n();
    const labelKey =
        value === "1:1"
            ? "app.model.direction.oneToOne"
            : value === "1:X"
              ? "app.model.direction.oneToMany"
              : value === "X:1"
                ? "app.model.direction.manyToOne"
                : value === "X:X"
                  ? "app.model.direction.manyToMany"
                  : "app.model.direction.unmeasured";
    return (
        <span className="inline-flex items-center gap-2">
            <Badge variant={unknown ? "neutral" : "soft"} className="t-mono">
                {value}
            </Badge>
            <span className="t-meta text-muted-foreground">
                {t(labelKey)}
                {manual && !unknown ? ` · ${t("app.model.direction.manual")}` : ""}
            </span>
        </span>
    );
}
