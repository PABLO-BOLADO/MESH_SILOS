"use client";

import * as React from "react";
import { motion } from "framer-motion";
import { PageShell } from "@/components/page-shell";
import { staggerContainer, staggerItem } from "@/components/page-transition";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { TableSkeleton } from "@/components/skeleton-strip";
import { getPairs, aggregateByPromotion, uniqueSilosFromPairs } from "@/lib/api";
import type { CandidatePair, Promotion } from "@/lib/types";
import { Download, Filter, Search, Copy, RefreshCw } from "lucide-react";
import { toast } from "sonner";

export default function ResultsPage() {
  const [pairs, setPairs] = React.useState<CandidatePair[] | null>(null);
  const [search, setSearch] = React.useState("");
  const [promotion, setPromotion] = React.useState<Promotion | "__all__">("__all__");
  const [silo, setSilo] = React.useState<string>("__all__");

  const reload = React.useCallback(async () => {
    const resp = await getPairs({
      promotion: promotion === "__all__" ? undefined : promotion,
      search: search || undefined,
      offset: page * 50,
      limit: 50,
    });
    setPairs(resp.items);
    setTotal(resp.total);
  }, [promotion, search, page]);

  React.useEffect(() => {
    reload();
  }, [reload]);

  const list = pairs ?? [];
  const counts = React.useMemo(() => aggregateByPromotion(list), [list]);
  const silos = React.useMemo(() => uniqueSilosFromPairs(list), [list]);
  // Client-side refinement on top of the server's page: we already
  // applied promotion + search server-side, but ``silo`` is purely
  // cosmetic here.
  const visiblePairs = React.useMemo(() => {
    return list.filter((p) => {
      if (silo !== "__all__" && p.left.silo !== silo && p.right.silo !== silo) return false;
      return true;
    });
  }, [list, silo]);

  const onDownload = React.useCallback(() => {
    const csv = [
      ["promotion", "left_silo", "left_asset", "left_column",
       "right_silo", "right_asset", "right_column", "score"].join(","),
      ...visiblePairs.map((p) =>
        [p.promotion, p.left.silo, p.left.asset, p.left.column,
         p.right.silo, p.right.asset, p.right.column,
         (p.best_score ?? 0).toFixed(3)].map((v) =>
          `"${String(v).replace(/"/g, '""')}"`).join(",")
      ),
    ].join("\n");
    const blob = new Blob([csv], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = `crosswalk-${promotion}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success(`Downloaded ${visiblePairs.length} rows`);
  }, [visiblePairs, promotion]);

  const onCopyJson = React.useCallback(async () => {
    await navigator.clipboard.writeText(JSON.stringify(visiblePairs, null, 2));
    toast.success(`Copied ${visiblePairs.length} pairs to clipboard`);
  }, [visiblePairs]);

  return (
    <PageShell
      title="Promoted crosswalk"
      subtitle="Pairs the orchestrator has classified. Filter, search and export."
      status={{ label: `${list.length} pairs`, tone: "match" }}
    >
      <motion.div variants={staggerContainer} initial="hidden" animate="show"
                  className="grid grid-cols-2 lg:grid-cols-5 gap-4">
        {(["MATCH", "CANDIDATE_LIKELY", "NO", "EXCLUDED", "REDUCED"] as Promotion[]).map((k) => (
          <motion.div key={k} variants={staggerItem}>
            <Card>
              <CardContent className="p-4">
                <Badge variant={k.toLowerCase() as "match" | "candidate" | "neutral" | "excluded" | "reduced"}
                       className="uppercase text-[10px] mb-2">{k}</Badge>
                <div className="text-2xl font-semibold tabular-nums">{counts[k] ?? 0}</div>
              </CardContent>
            </Card>
          </motion.div>
        ))}
      </motion.div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Filters</CardTitle>
          <CardDescription>Narrow the crosswalk down by promotion, silo or text.</CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
          <div className="space-y-1.5 md:col-span-2">
            <label className="text-xs font-medium"><Search className="inline h-3 w-3 mr-1" />Search</label>
            <Input value={search} onChange={(e) => setSearch(e.target.value)}
                   placeholder="silo / asset / column" />
          </div>
          <div className="space-y-1.5">
            <label className="text-xs font-medium"><Filter className="inline h-3 w-3 mr-1" />Promotion</label>
            <Select value={promotion} onValueChange={(v) => setPromotion(v as Promotion | "__all__")}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">All</SelectItem>
                <SelectItem value="MATCH">MATCH</SelectItem>
                <SelectItem value="CANDIDATE_LIKELY">CANDIDATE_LIKELY</SelectItem>
                <SelectItem value="NO">NO</SelectItem>
                <SelectItem value="EXCLUDED">EXCLUDED</SelectItem>
                <SelectItem value="REDUCED">REDUCED</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label className="text-xs font-medium">Silo</label>
            <Select value={silo} onValueChange={setSilo}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">All</SelectItem>
                {silos.map((s) => <SelectItem key={s} value={s}>{s}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
        </CardContent>
      </Card>

      <div className="flex justify-end gap-2">
        <motion.div whileHover={{ scale: 1.03 }} whileTap={{ scale: 0.97 }}>
          <Button variant="outline" size="sm" onClick={reload}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        </motion.div>
        <motion.div whileHover={{ scale: 1.03 }} whileTap={{ scale: 0.97 }}>
          <Button variant="outline" size="sm" onClick={onCopyJson}>
            <Copy className="h-3.5 w-3.5" /> Copy JSON
          </Button>
        </motion.div>
        <motion.div whileHover={{ scale: 1.03 }} whileTap={{ scale: 0.97 }}>
          <Button size="sm" onClick={onDownload} disabled={visiblePairs.length === 0}>
            <Download className="h-3.5 w-3.5" /> Download CSV
          </Button>
        </motion.div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Crosswalk table</CardTitle>
          <CardDescription>
            {total} pairs total · page {page + 1} of {Math.max(1, Math.ceil(total / 50))}
          </CardDescription>
        </CardHeader>
        <CardContent className="px-0 pt-0">
          {pairs === null ? (
            <div className="p-6"><TableSkeleton rows={8} cols={6} /></div>
          ) : visiblePairs.length === 0 ? (
            <div className="p-12 text-center text-muted-foreground text-sm">
              No pairs match the current filters.
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Promotion</TableHead>
                  <TableHead>Left silo</TableHead>
                  <TableHead>Left asset.column</TableHead>
                  <TableHead>Right silo</TableHead>
                  <TableHead>Right asset.column</TableHead>
                  <TableHead className="text-right">Score</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {visiblePairs.slice(0, 200).map((p, idx) => (
                  <motion.tr
                    key={`${p.left.silo}.${p.left.asset}.${p.left.column} <-> ${p.right.silo}.${p.right.asset}.${p.right.column}`}
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ delay: Math.min(idx * 0.005, 0.5), duration: 0.18 }}
                    className="border-b transition-colors hover:bg-muted/50"
                  >
                    <TableCell>
                      <Badge variant={p.promotion.toLowerCase() as "match" | "candidate" | "neutral" | "excluded" | "reduced"}>
                        {p.promotion}
                      </Badge>
                    </TableCell>
                    <TableCell className="font-mono text-xs">{p.left.silo}</TableCell>
                    <TableCell className="font-mono text-xs">{p.left.asset}.{p.left.column}</TableCell>
                    <TableCell className="font-mono text-xs">{p.right.silo}</TableCell>
                    <TableCell className="font-mono text-xs">{p.right.asset}.{p.right.column}</TableCell>
                    <TableCell className="text-right tabular-nums">{(p.best_score ?? 0).toFixed(3)}</TableCell>
                  </motion.tr>
                ))}
              </TableBody>
            </Table>
          )}
          <div className="flex items-center justify-between p-4 border-t">
            <Button
              size="sm" variant="outline"
              onClick={() => setPage((p) => Math.max(0, p - 1))}
              disabled={page === 0}
            >
              ← Previous
            </Button>
            <span className="text-xs text-muted-foreground">
              Showing {list.length} of {total} on this page
            </span>
            <Button
              size="sm" variant="outline"
              onClick={() => setPage((p) => p + 1)}
              disabled={(page + 1) * 50 >= total}
            >
              Next →
            </Button>
          </div>
        </CardContent>
      </Card>
    </PageShell>
  );
}