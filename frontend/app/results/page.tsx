"use client";

import * as React from "react";
import { Topbar } from "@/components/topbar";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { getPairs } from "@/lib/api";
import { aggregateByPromotion, uniqueSilosFromPairs } from "@/lib/api";
import type { CandidatePair, Promotion } from "@/lib/types";
import { Download, Filter, Search } from "lucide-react";

export default function ResultsPage() {
  const [pairs, setPairs] = React.useState<CandidatePair[]>([]);
  const [search, setSearch] = React.useState("");
  const [promotion, setPromotion] = React.useState<Promotion | "__all__">("__all__");
  const [silo, setSilo] = React.useState<string>("__all__");
  const [loading, setLoading] = React.useState(true);

  React.useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getPairs().then((p) => { if (!cancelled) { setPairs(p); setLoading(false); } });
    return () => { cancelled = true; };
  }, []);

  const counts = React.useMemo(() => aggregateByPromotion(pairs), [pairs]);
  const silos = React.useMemo(() => uniqueSilosFromPairs(pairs), [pairs]);

  const filtered = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    return pairs.filter((p) => {
      if (promotion !== "__all__" && p.promotion !== promotion) return false;
      if (silo !== "__all__" && p.left.silo !== silo && p.right.silo !== silo) return false;
      if (!q) return true;
      const hay = `${p.left.silo}.${p.left.asset}.${p.left.column} ${p.right.silo}.${p.right.asset}.${p.right.column}`.toLowerCase();
      return hay.includes(q);
    });
  }, [pairs, search, promotion, silo]);

  return (
    <>
      <Topbar
        title="Promoted crosswalk"
        subtitle="Every pair the orchestrator emitted, with its evidence summary."
        status={{ label: `${filtered.length} / ${pairs.length}`, tone: "match" }}
      />
      <div className="flex-1 p-6 space-y-6">
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
          {(["MATCH", "CANDIDATE_LIKELY", "NO", "REDUCED", "EXCLUDED"] as const).map((k) => (
            <Card key={k}>
              <CardHeader className="pb-1">
                <CardDescription className="text-[10px] uppercase tracking-wider">{k}</CardDescription>
              </CardHeader>
              <CardContent className="pt-0">
                <div className="flex items-baseline gap-1.5">
                  <span className="text-2xl font-semibold tabular-nums">{counts[k]}</span>
                  <Badge variant={k.toLowerCase() as "match" | "candidate" | "neutral" | "reduced" | "excluded"} className="text-[9px]">
                    {k.replace("_", " ")}
                  </Badge>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>

        <Card>
          <CardHeader className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
            <div>
              <CardTitle className="text-base">Pairs</CardTitle>
              <CardDescription>Use the filters to narrow down. Click a row to open the evidence detail.</CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
                <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search columns…" className="pl-8 w-[240px]" />
              </div>
              <Select value={promotion} onValueChange={(v) => setPromotion(v as Promotion | "__all__")}>
                <SelectTrigger className="w-[160px]"><Filter className="h-3.5 w-3.5 mr-1" /><SelectValue placeholder="Promotion" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="__all__">All promotions</SelectItem>
                  <SelectItem value="MATCH">MATCH</SelectItem>
                  <SelectItem value="CANDIDATE_LIKELY">CANDIDATE_LIKELY</SelectItem>
                  <SelectItem value="NO">NO</SelectItem>
                  <SelectItem value="REDUCED">REDUCED</SelectItem>
                  <SelectItem value="EXCLUDED">EXCLUDED</SelectItem>
                </SelectContent>
              </Select>
              <Select value={silo} onValueChange={setSilo}>
                <SelectTrigger className="w-[180px]"><SelectValue placeholder="Silo" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="__all__">All silos</SelectItem>
                  {silos.map((s) => <SelectItem key={s} value={s}>{s}</SelectItem>)}
                </SelectContent>
              </Select>
              <Button variant="outline" size="sm"><Download className="h-3.5 w-3.5" /> Export CSV</Button>
            </div>
          </CardHeader>
          <CardContent className="px-0 pt-0">
            <div className="overflow-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-20">Promotion</TableHead>
                    <TableHead className="w-16 text-right">Score</TableHead>
                    <TableHead>Left column</TableHead>
                    <TableHead className="w-10"></TableHead>
                    <TableHead>Right column</TableHead>
                    <TableHead>Evidence</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {loading ? (
                    <TableRow><TableCell colSpan={6} className="text-center py-12 text-muted-foreground text-sm">Loading…</TableCell></TableRow>
                  ) : filtered.length === 0 ? (
                    <TableRow><TableCell colSpan={6} className="text-center py-12 text-muted-foreground text-sm">No pairs match the current filter.</TableCell></TableRow>
                  ) : (
                    filtered.map((p, i) => (
                      <TableRow key={i}>
                        <TableCell>
                          <Badge variant={p.promotion === "MATCH" ? "match" : p.promotion === "CANDIDATE_LIKELY" ? "candidate" : p.promotion === "REDUCED" ? "reduced" : p.promotion === "EXCLUDED" ? "excluded" : "neutral"} className="text-[9px]">
                            {p.promotion}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right tabular-nums font-mono text-xs">{p.best_score.toFixed(2)}</TableCell>
                        <TableCell>
                          <div className="font-mono text-xs">{p.left.silo}</div>
                          <div className="text-muted-foreground text-xs">{p.left.asset}.{p.left.column}</div>
                        </TableCell>
                        <TableCell className="text-center text-muted-foreground">↔</TableCell>
                        <TableCell>
                          <div className="font-mono text-xs">{p.right.silo}</div>
                          <div className="text-muted-foreground text-xs">{p.right.asset}.{p.right.column}</div>
                        </TableCell>
                        <TableCell className="text-xs text-muted-foreground max-w-[320px] truncate" title={p.evidence[0]?.rationale || ""}>
                          {p.evidence[0]?.rationale || "—"}
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      </div>
    </>
  );
}