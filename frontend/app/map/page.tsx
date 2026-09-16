"use client";

import * as React from "react";
import { Topbar } from "@/components/topbar";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { EvidenceMap } from "@/components/evidence-map";
import type { EvidenceMapHandle } from "@/components/evidence-map";
import { getPairs, submitReview } from "@/lib/api";
import type { CandidatePair } from "@/lib/types";
import { RefreshCcw, Search, Maximize2 } from "lucide-react";
import { Input } from "@/components/ui/input";
import { toast } from "sonner";

export default function MapPage() {
  const [pairs, setPairs] = React.useState<CandidatePair[]>([]);
  const [silo, setSilo] = React.useState<string>("__all__");
  const [selected, setSelected] = React.useState<{ silo: string; asset: string; column: string } | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [search, setSearch] = React.useState("");
  const mapRef = React.useRef<EvidenceMapHandle>(null);

  React.useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getPairs().then((p) => {
      if (!cancelled) {
        setPairs(p);
        setLoading(false);
      }
    });
    return () => { cancelled = true; };
  }, []);

  const silos = React.useMemo(() => {
    const set = new Set<string>();
    for (const p of pairs) { set.add(p.left.silo); set.add(p.right.silo); }
    return [...set].sort();
  }, [pairs]);

  const visiblePairs = React.useMemo(() => {
    if (silo === "__all__") return pairs;
    return pairs.filter((p) => p.left.silo === silo || p.right.silo === silo);
  }, [pairs, silo]);

  // Find the matching counterpart of a selected node.
  const relatedPairs = React.useMemo(() => {
    if (!selected) return [];
    return pairs.filter(
      (p) =>
        (p.left.silo === selected.silo && p.left.asset === selected.asset && p.left.column === selected.column) ||
        (p.right.silo === selected.silo && p.right.asset === selected.asset && p.right.column === selected.column),
    );
  }, [pairs, selected]);

  const onDecide = React.useCallback(async (decision: "accept" | "reject" | "unsure") => {
    if (relatedPairs.length === 0) return;
    const p = relatedPairs[0];
    try {
      await submitReview(
        `${p.left.silo}.${p.left.asset}.${p.left.column}<->${p.right.silo}.${p.right.asset}.${p.right.column}`,
        decision,
      );
      toast.success(`Pair ${decision}ed`, {
        description: `${p.left.column} ↔ ${p.right.column}`,
      });
    } catch (e) {
      toast.error("Review not submitted", {
        description: e instanceof Error ? e.message : String(e),
      });
    }
  }, [relatedPairs]);

  return (
    <>
      <Topbar
        title="Evidence map"
        subtitle="Interactive graph of every match decision the orchestrator produced."
        status={{ label: loading ? "loading" : `${visiblePairs.length} visible`, tone: "match" }}
      />
      <div className="flex-1 p-6">
        <div className="grid grid-cols-1 xl:grid-cols-[1fr_360px] gap-4 h-[calc(100vh-9.5rem)]">
          <div className="flex flex-col gap-3 min-h-0">
            <div className="flex items-center gap-3">
              <Select value={silo} onValueChange={setSilo}>
                <SelectTrigger className="w-[200px]">
                  <SelectValue placeholder="Filter by silo" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__all__">All silos</SelectItem>
                  {silos.map((s) => <SelectItem key={s} value={s}>{s}</SelectItem>)}
                </SelectContent>
              </Select>
              <div className="flex-1" />
              <Input
                value={search}
                onChange={(e) => { setSearch(e.target.value); mapRef.current?.search(e.target.value); }}
                placeholder="Search nodes…"
                className="h-8 w-[180px] text-xs"
              />
              <Button variant="outline" size="sm"
                      onClick={() => mapRef.current?.search(search)}
                      disabled={!search.trim()}>
                <Search className="h-3.5 w-3.5" /> Search
              </Button>
              <Button variant="outline" size="sm" onClick={() => mapRef.current?.fit()}>
                <Maximize2 className="h-3.5 w-3.5" /> Fit
              </Button>
              <Button variant="outline" size="sm" onClick={() => location.reload()}><RefreshCcw className="h-3.5 w-3.5" /> Refresh</Button>
            </div>
            <div className="flex-1 min-h-0">
              {loading ? (
                <div className="grid place-items-center h-full rounded-lg border bg-card text-sm text-muted-foreground">
                  Loading evidence graph…
                </div>
              ) : (
                <EvidenceMap ref={mapRef} pairs={visiblePairs} highlightSilo={silo === "__all__" ? undefined : silo} onSelect={setSelected} />
              )}
            </div>
          </div>

          <aside className="space-y-3 overflow-y-auto pr-1">
            <Card>
              <CardHeader>
                <CardTitle className="text-sm">Selection</CardTitle>
                <CardDescription>Click a node to see its matches.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {!selected ? (
                  <p className="text-muted-foreground">No node selected. Click any column node in the graph.</p>
                ) : (
                  <>
                    <Row label="Silo" value={selected.silo} />
                    <Row label="Asset" value={selected.asset} />
                    <Row label="Column" value={selected.column} mono />
                    <div className="pt-2 border-t mt-2">
                      <div className="font-medium mb-1.5">Matches ({relatedPairs.length})</div>
                      <ul className="space-y-1.5">
                        {relatedPairs.map((p, i) => {
                          const other = (p.left.silo === selected.silo && p.left.column === selected.column) ? p.right : p.left;
                          return (
                            <li key={i} className="rounded-md border p-2 bg-background">
                              <div className="flex items-center justify-between gap-2">
                                <code className="text-[11px] truncate">{other.silo}.{other.asset}.{other.column}</code>
                                <Badge variant={p.promotion === "MATCH" ? "match" : p.promotion === "CANDIDATE_LIKELY" ? "candidate" : "neutral"} className="text-[9px]">
                                  {p.promotion}
                                </Badge>
                              </div>
                              <div className="text-muted-foreground mt-1 text-[11px]">{p.evidence[0]?.rationale || "—"}</div>
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  </>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-sm">Promote / reject</CardTitle>
                <CardDescription>Reviewer actions are written to the signed audit log.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2">
                <Button className="w-full" size="sm" disabled={!selected || relatedPairs.length === 0}
                        onClick={() => onDecide("accept")}>
                  Accept selected
                </Button>
                <Button variant="outline" className="w-full" size="sm" disabled={!selected || relatedPairs.length === 0}
                        onClick={() => onDecide("reject")}>
                  Reject selected
                </Button>
                <Button variant="ghost" className="w-full" size="sm" disabled={!selected || relatedPairs.length === 0}
                        onClick={() => onDecide("unsure")}>
                  Mark needs-review
                </Button>
                <p className="text-[10px] text-muted-foreground pt-1">
                  Decisions are written to the signed audit log.
                </p>
              </CardContent>
            </Card>
          </aside>
        </div>
      </div>
    </>
  );
}

function Row({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-muted-foreground">{label}</span>
      <span className={mono ? "font-mono text-[11px]" : "font-medium truncate max-w-[180px]"}>{value}</span>
    </div>
  );
}