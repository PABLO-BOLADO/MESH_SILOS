import { Topbar } from "@/components/topbar";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { getSilos } from "@/lib/api";
import { Database, FileSpreadsheet, FileJson, FileCode2, Plus } from "lucide-react";

const ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  table: Database,
  csv: FileSpreadsheet,
  json_records: FileJson,
  json_wrapped: FileJson,
  parquet: FileCode2,
};

export default async function SilosPage() {
  const silos = await getSilos();

  return (
    <>
      <Topbar
        title="Silo registry"
        subtitle="Registered data sources. Read-only — SILOS never writes to user data."
        status={{ label: `${silos.length} silos`, tone: "match" }}
      />
      <div className="flex-1 p-6 space-y-6">
        <div className="flex justify-end">
          <Button><Plus className="h-4 w-4" /> Add silo</Button>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {silos.map((s) => (
            <Card key={s.name}>
              <CardHeader>
                <div className="flex items-start gap-3">
                  <div className="h-10 w-10 rounded-lg bg-primary/10 text-primary grid place-items-center shrink-0">
                    <Database className="h-5 w-5" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <CardTitle className="text-base truncate">{s.name}</CardTitle>
                    <CardDescription className="font-mono text-[11px] truncate" title={s.uri}>{s.uri}</CardDescription>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-3">
                {s.assets.map((a) => {
                  const Icon = ICONS[a.kind] || Database;
                  return (
                    <div key={a.name} className="space-y-2">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <Icon className="h-3.5 w-3.5 text-muted-foreground" />
                          <code className="text-xs font-medium">{a.name}</code>
                          <Badge variant="outline" className="text-[9px]">{a.kind}</Badge>
                        </div>
                        <span className="text-xs text-muted-foreground tabular-nums">{a.row_count.toLocaleString()} rows</span>
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {a.columns.map((c) => (
                          <code key={c} className="text-[10px] px-1.5 py-0.5 rounded bg-muted text-muted-foreground font-mono">
                            {c}
                          </code>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </CardContent>
            </Card>
          ))}
        </div>

        <Separator />

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Asset column catalogue</CardTitle>
            <CardDescription>All columns across all silos, with inferred content type.</CardDescription>
          </CardHeader>
          <CardContent className="px-0 pt-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Silo</TableHead>
                  <TableHead>Asset</TableHead>
                  <TableHead>Column</TableHead>
                  <TableHead>Content type</TableHead>
                  <TableHead>PII level</TableHead>
                  <TableHead className="text-right">Rows</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {silos.flatMap((s) => s.assets.map((a) => (
                  a.columns.map((c) => (
                    <TableRow key={`${s.name}.${a.name}.${c}`}>
                      <TableCell className="font-mono text-xs">{s.name}</TableCell>
                      <TableCell className="font-mono text-xs text-muted-foreground">{a.name}</TableCell>
                      <TableCell className="font-mono text-xs">{c}</TableCell>
                      <TableCell><Badge variant="outline" className="text-[9px]">— inferred —</Badge></TableCell>
                      <TableCell><Badge variant="outline" className="text-[9px]">— inferred —</Badge></TableCell>
                      <TableCell className="text-right tabular-nums">{a.row_count.toLocaleString()}</TableCell>
                    </TableRow>
                  ))
                )))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>
    </>
  );
}