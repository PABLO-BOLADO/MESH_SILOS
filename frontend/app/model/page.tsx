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
import { DIRECTION_GLOSS, DIRECTION_LABEL, DIRECTIONS, PROMO_TONE } from "@/lib/evidence";
import type { CandidatePair, Direction, GraphNode } from "@/lib/types";
import { cn } from "@/lib/utils";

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
function rows(n: number): string {
    return n < 0 ? "not reported" : n.toLocaleString();
}

export default function ModelPage() {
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
                await setPairDirection(key, next, "Set from the Model screen");
                setOverrides((o) => ({ ...o, [key]: next }));
                toast.success(`Direction set to ${next}`, {
                    description: "Recorded in the signed audit log.",
                });
            } catch (e) {
                toast.error("Could not set the direction", {
                    description: e instanceof Error ? e.message : "The backend refused it.",
                });
            } finally {
                setSaving(null);
            }
        },
        [],
    );

    const bridgeSummary =
        bridges.length === 0
            ? "No table links two other silos in this run."
            : `${bridges.length} table(s) link silos that share no column of their own.`;

    return (
        <PageShell
            reads={["/api/pairs", "/api/graph"]}
            title="Model"
            subtitle={
                truncated
                    ? `Showing the first ${relationships.length.toLocaleString()} of ${total.toLocaleString()} promoted relationships. Changing a direction is written to the signed audit log.`
                    : "Promoted relationships, with the cardinality between the two columns. Changing a direction is written to the signed audit log."
            }
            status={
                res.loading
                    ? { label: "loading", tone: "neutral" }
                    : { label: `${total.toLocaleString()} relationship(s)`, tone: "match" }
            }
            eyebrow="Model"
        >
            <DataSourceCallout />

            {res.error ? (
                <ErrorState message={res.error} onRetry={res.reload} />
            ) : (
                <>
                    <MetricGrid cols={4}>
                        <Metric
                            size="lg"
                            label="Relationships"
                            value={total}
                            hint={
                                truncated
                                    ? "promoted column pairs in the set"
                                    : "promoted column pairs"
                            }
                            icon={Network}
                        />
                        <Metric
                            size="lg"
                            label="Tables"
                            value={graph ? graph.summary.tables : "—"}
                            hint={graph ? `${graph.summary.silos} silo(s)` : "not read"}
                            icon={Table2}
                        />
                        <Metric
                            size="lg"
                            label="Bridges"
                            tone={bridges.length ? "attention" : "neutral"}
                            value={graph ? bridges.length : "—"}
                            hint="tables linking 2+ silos"
                            icon={GitMerge}
                        />
                        <Metric
                            size="lg"
                            label="Overridden"
                            tone="attention"
                            value={manualCount}
                            hint={
                                truncated
                                    ? `of the ${relationships.length.toLocaleString()} loaded`
                                    : "cardinality set by hand"
                            }
                            icon={PencilRuler}
                        />
                    </MetricGrid>

                    <AlertBanner tone="attention" title="A cardinality change is auditable">
                        Setting the direction records a signed entry with your identity. The
                        inference comes from how many distinct values the profiler saw in each
                        column, so a small sample can read as unique when the full column
                        repeats — override it when you know better.
                    </AlertBanner>

                    {truncated && (
                        <AlertBanner tone="info" title="More relationships than one page">
                            The promoted set is {total.toLocaleString()} and this screen holds{" "}
                            {relationships.length.toLocaleString()}. Filter the crosswalk to narrow
                            it; the rest are not lost. The overridden cardinality above is counted
                            over the {relationships.length.toLocaleString()} loaded here, not over
                            the whole set.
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
                            <CardTitle>Relationships</CardTitle>
                            <p className="t-meta text-muted-foreground">
                                <span className="t-mono">Left ↔ Right</span> with the inferred
                                cardinality. <span className="t-mono">1:X</span> reads left-to-right:
                                the left column is the &ldquo;1&rdquo;.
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
                                            <TableHead>Left</TableHead>
                                            <TableHead>Right</TableHead>
                                            <TableHead>Verdict</TableHead>
                                            <TableHead>Direction</TableHead>
                                            <TableHead>Set the cardinality</TableHead>
                                        </TableRow>
                                    </TableHeader>
                                    <TableBody>
                                        {relationships.length === 0 ? (
                                            <EmptyRow
                                                colSpan={5}
                                                title="No promoted relationships yet"
                                                description="Run a weave, then come back — promoted pairs become relationships here."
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
                                                            <div className="flex flex-wrap gap-1" role="group" aria-label="Set cardinality">
                                                                {DIRECTIONS.map((d) => {
                                                                    const active = d === shown;
                                                                    return (
                                                                        <button
                                                                            key={d}
                                                                            type="button"
                                                                            disabled={saving === key || active}
                                                                            onClick={() => choose(p, d)}
                                                                            aria-pressed={active}
                                                                            title={DIRECTION_GLOSS[d]}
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
    return (
        <Card>
            <CardHeader className="pb-3">
                <CardTitle>Tables &amp; bridges</CardTitle>
                <p className="t-meta text-muted-foreground">
                    The same promoted pairs collapsed to <strong>tables</strong>. A{" "}
                    <em>bridge</em> is a table that reaches two or more silos other than its own
                    — the transitory table a multi-silo join is built on. Silos reached are{" "}
                    <span className="t-mono">silo.schema.asset</span> names; the schema is part
                    of the identity, so <span className="t-mono">ventas.orders</span> and{" "}
                    <span className="t-mono">staging.orders</span> are two tables.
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
                            title="The graph could not be read"
                            message="GET /api/graph did not return a graph. This screen does not know why — the endpoint may have answered an error, refused the session, or been unreachable — and it does not guess. The gap is left empty on purpose: a bridge table that does not exist would be worse than an empty panel."
                            onRetry={onRetry}
                        />
                    </div>
                ) : orderedTables.length === 0 ? (
                    <EmptyState
                        title="No tables in the graph yet"
                        description="Run a weave — promoted pairs become table-to-table links here."
                    />
                ) : (
                    <>
                        <div className="px-5 pb-4">
                            <AlertBanner
                                tone={bridges.length ? "attention" : "info"}
                                title={bridges.length ? "Bridge tables found" : "No bridge tables"}
                            >
                                {bridgeSummary}
                                {graph.edges_truncated && (
                                    <>
                                        {" "}
                                        The edge list was capped at{" "}
                                        {GRAPH_MAX_EDGES.toLocaleString()} for display; the bridge
                                        list is complete regardless.
                                    </>
                                )}
                            </AlertBanner>
                        </div>
                        <Table density="compact">
                            <TableHeader>
                                <TableRow>
                                    <TableHead>Table</TableHead>
                                    <TableHead>Silo</TableHead>
                                    <TableHead>Keys in play</TableHead>
                                    <TableHead>Reaches</TableHead>
                                    <TableHead>Rows</TableHead>
                                    <TableHead>Role</TableHead>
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
                                                {n.concepts.length} concept(s), {n.columns} column(s)
                                            </TableCell>
                                            <TableCell>
                                                <span className="flex flex-wrap gap-1">
                                                    {others.length === 0 ? (
                                                        <span className="t-meta text-muted-foreground">
                                                            own silo only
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
                                                {rows(n.row_count)}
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
                                <h3 className="t-h3 mb-2">Held back for a human</h3>
                                <p className="t-meta mb-3 text-muted-foreground">
                                    These weak pairs would merge two already-confident identifier
                                    concepts. They are reported and <strong>never</strong>{" "}
                                    joined, because transitive closure would tie two unrelated
                                    routes together on a single soft signal.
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
 * A direction, with its source. `manual` is shown so a verdict a human owns can
 * never be mistaken for one the profiler measured.
 */
function DirectionBadge({ value, manual }: { value: Direction; manual: boolean }) {
    const unknown = value === "?";
    return (
        <span className="inline-flex items-center gap-2">
            <Badge variant={unknown ? "neutral" : "soft"} className="t-mono">
                {value}
            </Badge>
            <span className="t-meta text-muted-foreground">
                {DIRECTION_LABEL[value]}
                {manual && !unknown ? " · manual" : ""}
            </span>
        </span>
    );
}
