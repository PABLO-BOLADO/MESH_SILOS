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
 * The endpoint caps a page at 1000; this screen asks for that and says when the
 * promoted set is larger, rather than quietly dropping rows.
 */

import * as React from "react";
import { Network, PencilRuler } from "lucide-react";
import { toast } from "sonner";

import { PageShell } from "@/components/page-shell";
import { AlertBanner } from "@/components/ui/alert-banner";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyRow } from "@/components/ui/empty-state";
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
import { getPairs, setPairDirection } from "@/lib/api";
import { DIRECTION_GLOSS, DIRECTION_LABEL, DIRECTIONS, PROMO_TONE } from "@/lib/evidence";
import type { CandidatePair, Direction } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Largest page the endpoint will serve. */
const MODEL_LIMIT = 1000;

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

export default function ModelPage() {
    const res = useResource<Awaited<ReturnType<typeof getPairs>>>(
        () => getPairs({ promotion: [...PROMOTED], limit: MODEL_LIMIT }),
        [],
    );
    // Locally-applied overrides so the row updates before the next fetch. The
    // server is the record; this is only what makes the click feel immediate.
    const [overrides, setOverrides] = React.useState<Record<string, Direction>>({});
    const [saving, setSaving] = React.useState<string | null>(null);

    const relationships = React.useMemo(() => res.data?.items ?? [], [res.data]);
    const total = res.data?.total ?? relationships.length;
    const truncated = total > relationships.length;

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

    return (
        <PageShell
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
                    <MetricGrid cols={3}>
                        <Metric
                            size="lg"
                            label="Relationships"
                            value={total}
                            hint="promoted column pairs"
                            icon={Network}
                        />
                        <Metric
                            size="lg"
                            label="Overridden"
                            tone="attention"
                            value={manualCount}
                            hint="cardinality set by hand"
                            icon={PencilRuler}
                        />
                        <Metric
                            size="lg"
                            label="Inferred"
                            value={Math.max(0, relationships.length - manualCount)}
                            hint="measured from the profile"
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
                            it; the rest are not lost.
                        </AlertBanner>
                    )}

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
