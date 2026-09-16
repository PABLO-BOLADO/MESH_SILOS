"use client";

import * as React from "react";
import { Topbar } from "@/components/topbar";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { getPairs } from "@/lib/api";
import type { CandidatePair } from "@/lib/types";
import { CheckCircle2, XCircle, MessageSquareWarning, Sparkles } from "lucide-react";
import { submitReview } from "@/lib/api";
import { toast } from "sonner";

export default function ReviewPage() {
  const [pairs, setPairs] = React.useState<CandidatePair[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [reviewed, setReviewed] = React.useState<Record<number, "accept" | "reject" | "unsure">>({});
  const [submitting, setSubmitting] = React.useState<number | null>(null);

  const decide = React.useCallback(async (i: number, pair: CandidatePair, decision: "accept" | "reject" | "unsure") => {
    setSubmitting(i);
    setReviewed((r) => ({ ...r, [i]: decision }));
    try {
      await submitReview(
        `${pair.left.silo}.${pair.left.asset}.${pair.left.column}<->${pair.right.silo}.${pair.right.asset}.${pair.right.column}`,
        decision,
      );
      toast.success(`Pair ${decision}ed`, {
        description: `${pair.left.column} ↔ ${pair.right.column}`,
      });
    } catch (e) {
      toast.error("Review not submitted", {
        description: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setSubmitting(null);
    }
  }, []);

  React.useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getPairs().then((p) => {
      if (!cancelled) {
        // For the review queue, surface CANDIDATE_LIKELY first, then low-confidence MATCH.
        const sorted = [...p].sort((a, b) => {
          const order = { CANDIDATE_LIKELY: 0, MATCH: 1, NO: 2, REDUCED: 3, EXCLUDED: 4 } as const;
          const oa = order[a.promotion];
          const ob = order[b.promotion];
          if (oa !== ob) return oa - ob;
          return a.best_score - b.best_score;
        });
        setPairs(sorted);
        setLoading(false);
      }
    });
    return () => { cancelled = true; };
  }, []);

  const queue = pairs.filter((p) => p.promotion !== "EXCLUDED" && p.promotion !== "REDUCED");
  const pending = queue.filter((_, i) => !reviewed[i]).length;

  return (
    <>
      <Topbar
        title="Review queue"
        subtitle="Pairs the orchestrator could not commit on — your decision feeds the audit log."
        status={{ label: `${pending} pending`, tone: pending > 0 ? "candidate" : "match" }}
      />
      <div className="flex-1 p-6 space-y-6">
        <div className="grid grid-cols-3 gap-4">
          <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">Pending</CardDescription></CardHeader><CardContent className="pt-0"><span className="text-2xl font-semibold tabular-nums">{pending}</span></CardContent></Card>
          <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">Accepted</CardDescription></CardHeader><CardContent className="pt-0"><span className="text-2xl font-semibold tabular-nums text-[var(--match)]">{Object.values(reviewed).filter((v) => v === "accept").length}</span></CardContent></Card>
          <Card><CardHeader className="pb-2"><CardDescription className="text-xs uppercase tracking-wider">Rejected</CardDescription></CardHeader><CardContent className="pt-0"><span className="text-2xl font-semibold tabular-nums text-[var(--excluded)]">{Object.values(reviewed).filter((v) => v === "reject").length}</span></CardContent></Card>
        </div>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Pairs awaiting review</CardTitle>
            <CardDescription>Sorted by promotion (uncertain first) then by score (low first).</CardDescription>
          </CardHeader>
          <CardContent className="px-0 pt-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-24">Promotion</TableHead>
                  <TableHead className="w-16 text-right">Score</TableHead>
                  <TableHead>Pair</TableHead>
                  <TableHead>Rationale</TableHead>
                  <TableHead className="w-72 text-right">Decision</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading ? (
                  <TableRow><TableCell colSpan={5} className="text-center py-12 text-muted-foreground text-sm">Loading…</TableCell></TableRow>
                ) : queue.length === 0 ? (
                  <TableRow><TableCell colSpan={5} className="text-center py-12 text-muted-foreground text-sm">No pairs to review.</TableCell></TableRow>
                ) : (
                  queue.map((p, i) => (
                    <TableRow key={i} className={reviewed[i] === "accept" ? "opacity-60" : reviewed[i] === "reject" ? "opacity-40" : ""}>
                      <TableCell>
                        <Badge variant={p.promotion === "MATCH" ? "match" : p.promotion === "CANDIDATE_LIKELY" ? "candidate" : "neutral"} className="text-[9px]">{p.promotion}</Badge>
                      </TableCell>
                      <TableCell className="text-right tabular-nums font-mono text-xs">{p.best_score.toFixed(2)}</TableCell>
                      <TableCell>
                        <div className="font-mono text-xs">{p.left.silo}.{p.left.asset}.{p.left.column}</div>
                        <div className="text-muted-foreground text-xs">↔ {p.right.silo}.{p.right.asset}.{p.right.column}</div>
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground max-w-[420px] truncate" title={p.evidence[0]?.rationale || ""}>
                        {p.evidence[0]?.rationale || "—"}
                      </TableCell>
                      <TableCell className="text-right">
                        <div className="inline-flex gap-1">
                          <Button size="sm" variant="outline"
                                  disabled={!!reviewed[i] || submitting === i}
                                  onClick={() => decide(i, p, "accept")}>
                            <CheckCircle2 className="h-3.5 w-3.5 text-[var(--match)]" /> Accept
                          </Button>
                          <Button size="sm" variant="outline"
                                  disabled={!!reviewed[i] || submitting === i}
                                  onClick={() => decide(i, p, "reject")}>
                            <XCircle className="h-3.5 w-3.5 text-[var(--excluded)]" /> Reject
                          </Button>
                          <Button size="sm" variant="ghost"
                                  disabled={!!reviewed[i] || submitting === i}
                                  onClick={() => decide(i, p, "unsure")}>
                            <MessageSquareWarning className="h-3.5 w-3.5" /> Unsure
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))
                )}
              </TableBody>
            </Table>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base flex items-center gap-2"><Sparkles className="h-4 w-4" /> SLM-1 referee (Sprint 3)</CardTitle>
            <CardDescription>For the hardest pairs, the SLM can suggest a verdict. Audit-logged end-to-end.</CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" disabled>Suggest verdict (offline · SLM not bundled yet)</Button>
          </CardContent>
        </Card>
      </div>
    </>
  );
}