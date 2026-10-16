"use client";

/**
 * The question the graph could not answer: **which tables connect these two
 * engines, and on what key?**
 *
 * The canvas cannot answer it. It shows that two things are joined and how
 * strongly, but a reader has to trace lines back to hubs and decode a colour
 * to learn anything about the *kind* of system on each end. On a real warehouse
 * that is thousands of nodes and no answer.
 *
 * So this panel answers it directly, from the same payload the graph draws:
 * `GraphEdge` carries `left`, `right`, `concept` and `evidence`, and the engine
 * of each end comes from the silo the table lives in. The `concept` is the
 * shared identifier that produced the link, which is the "why this column"
 * half of the question. `evidence` is shown verbatim under it, because it is the
 * backend's own wording and paraphrasing it would be inventing a reason.
 *
 * Groups are ordered so that **cross-engine links come first**. A link inside
 * one engine is almost never the interesting one; a link that crosses from
 * duckdb into postgres is the whole reason the graph exists.
 */

import * as React from "react";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { PROMOTION_DASH } from "@/components/graph-legend";
import type { EngineRef } from "@/lib/engines";
import { engineFor } from "@/lib/engines";
import { useResolvedTokens } from "@/lib/token-colors";
import type { GraphEdge, GraphNode } from "@/lib/types";

interface EnginePair {
  key: string;
  engines: string[];
  edges: Array<{ edge: GraphEdge; left: GraphNode | null; right: GraphNode | null }>;
  crosses: boolean;
}

const TOKENS = ["--match", "--candidate", "--neutral", "--attention"] as const;

export interface ConnectionPanelProps {
  edges: GraphEdge[];
  nodes: GraphNode[];
  engines: Map<string, EngineRef>;
}

export function ConnectionPanel({ edges, nodes, engines }: ConnectionPanelProps) {
  const tokens = useResolvedTokens(TOKENS);
  const byId = React.useMemo(() => {
    const m = new Map<string, GraphNode>();
    for (const n of nodes) m.set(n.id, n);
    return m;
  }, [nodes]);

  const groups = React.useMemo<EnginePair[]>(() => {
    const acc = new Map<string, EnginePair>();
    for (const e of edges) {
      const left = byId.get(e.left) ?? null;
      const right = byId.get(e.right) ?? null;
      const lEngine = engineFor(engines, left?.silo);
      const rEngine = engineFor(engines, right?.silo);
      // Order-independent, so a duckdb↔postgres link and a postgres↔duckdb one
      // are the same group rather than two halves of it.
      const key = [lEngine.id, rEngine.id].sort().join("::");
      let g = acc.get(key);
      if (!g) {
        g = { key, engines: [lEngine.label, rEngine.label], edges: [], crosses: lEngine.id !== rEngine.id };
        acc.set(key, g);
      }
      g.edges.push({ edge: e, left, right });
    }
    return [...acc.values()].sort((a, b) => {
      if (a.crosses !== b.crosses) return a.crosses ? -1 : 1;
      return b.edges.length - a.edges.length;
    });
  }, [edges, byId, engines]);

  const total = groups.reduce((n, g) => n + g.edges.length, 0);
  const crosses = groups.filter((g) => g.crosses).reduce((n, g) => n + g.edges.length, 0);

  if (total === 0) return null;

  const verdictColor = (p: GraphEdge["promotion"]) =>
    p === "MATCH"
      ? tokens["--match"] ?? undefined
      : p === "CANDIDATE_LIKELY"
        ? tokens["--candidate"] ?? undefined
        : tokens["--neutral"] ?? undefined;

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle>What connects what</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="t-meta text-muted-foreground">
          {total} table link{total === 1 ? "" : "s"}, {crosses} of them crossing
          between two different engines. Each line names the shared key that
          produced the link.
        </p>

        <ul className="space-y-3">
          {groups.map((g) => (
            <li key={g.key} className="rounded-md bg-surface-1 p-2">
              <div className="flex flex-wrap items-center gap-1.5">
                {g.engines[0]}
                <span aria-hidden className="text-muted-foreground">↔</span>
                <span className="sr-only">to</span>
                {g.engines[1]}
                {g.crosses && (
                  <Badge size="sm" variant="attention">
                    cross-engine
                  </Badge>
                )}
                <span className="t-mono text-[10px] text-muted-foreground">
                  {g.edges.length}
                </span>
              </div>
              <ul className="mt-1.5 space-y-1">
                {g.edges.map((row, i) => (
                  <li
                    key={`${row.edge.left}->${row.edge.right}::${row.edge.concept}:${i}`}
                    className="flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5 text-xs"
                  >
                    <code className="t-mono">
                      {row.left?.is_bridge ? "◆ " : ""}
                      {row.edge.left}
                    </code>
                    <span aria-hidden className="text-muted-foreground">—</span>
                    <span className="sr-only">shares the key</span>
                    <span className="t-mono font-semibold">
                      {row.edge.concept}
                    </span>
                    <span aria-hidden className="text-muted-foreground">with—</span>
                    <span className="sr-only">with</span>
                    <code className="t-mono">
                      {row.right?.is_bridge ? "◆ " : ""}
                      {row.edge.right}
                    </code>
                    <span className="inline-flex items-center gap-1">
                      <span
                        aria-hidden
                        className="inline-block h-0 w-3.5 border-t-2"
                        style={{
                          borderTopColor: verdictColor(row.edge.promotion),
                          borderTopStyle: PROMOTION_DASH[row.edge.promotion]
                            ? "dashed"
                            : "solid",
                        }}
                      />
                      <span className="t-mono text-[10px]">
                        {row.edge.promotion}
                      </span>
                    </span>
                    {row.edge.evidence.length > 0 && (
                      <span className="t-meta basis-full text-muted-foreground">
                        {row.edge.evidence.join(" · ")}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}