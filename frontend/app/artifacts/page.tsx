import { Topbar } from "@/components/topbar";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Download, FileSpreadsheet, FileCode2, FileJson, FileImage, FileText, Hash } from "lucide-react";

interface Artifact {
  name: string;
  description: string;
  size: string;
  kind: "csv" | "parquet" | "json" | "html" | "yaml" | "txt" | "sql";
  sprint: "0.1" | "0.2" | "0.3" | "0.4";
  signed: boolean;
}

const ARTIFACTS: Artifact[] = [
  { name: "id_crosswalk.csv", description: "Promoted crosswalk, ready for BI tools.", size: "2.9 KB", kind: "csv", sprint: "0.1", signed: false },
  { name: "id_crosswalk.parquet", description: "Same crosswalk, columnar format.", size: "3.6 KB", kind: "parquet", sprint: "0.1", signed: false },
  { name: "candidates.json", description: "Full evidence graph (all promotions).", size: "24 KB", kind: "json", sprint: "0.1", signed: false },
  { name: "map.html", description: "Self-contained interactive evidence map.", size: "20 KB", kind: "html", sprint: "0.1", signed: false },
  { name: "weave.json", description: "Orchestrator intermediate output.", size: "24 KB", kind: "json", sprint: "0.1", signed: false },
  { name: "artefacts.sha256", description: "Chain of custody for the four artefacts above.", size: "326 B", kind: "txt", sprint: "0.1", signed: true },

  { name: "golden_records.csv", description: "Multi-silo entity provenance — one row per entity.", size: "TBD", kind: "csv", sprint: "0.2", signed: false },
  { name: "translation_tables/", description: "Code mappings per concept (one CSV per concept).", size: "TBD", kind: "csv", sprint: "0.2", signed: false },
  { name: "validation_rules.yaml", description: "Great-Expectations-style expectations.", size: "TBD", kind: "yaml", sprint: "0.2", signed: false },
  { name: "temporal_windows.csv", description: "Propagation-lag histograms per column.", size: "TBD", kind: "csv", sprint: "0.2", signed: false },
  { name: "fk_candidates.csv", description: "Foreign-key candidates via shared identifiers.", size: "TBD", kind: "csv", sprint: "0.2", signed: false },

  { name: "dbt_project/", description: "Full dbt project (sources · models · tests · docs).", size: "TBD", kind: "sql", sprint: "0.4", signed: false },
  { name: "federated_postgres.sql", description: "Federated view definitions for Postgres.", size: "TBD", kind: "sql", sprint: "0.4", signed: false },
  { name: "federated_snowflake.sql", description: "Federated view definitions for Snowflake.", size: "TBD", kind: "sql", sprint: "0.4", signed: false },
  { name: "neo4j.cypher", description: "Knowledge graph: :Entity, :SiloAsset, :Match, :Route.", size: "TBD", kind: "sql", sprint: "0.4", signed: false },
];

const ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  csv: FileSpreadsheet,
  parquet: FileSpreadsheet,
  json: FileJson,
  html: FileImage,
  yaml: FileText,
  txt: FileText,
  sql: FileCode2,
};

export default function ArtifactsPage() {
  return (
    <>
      <Topbar
        title="Artefacts"
        subtitle="Downloadable outputs the orchestrator produces. Each release pins a SHA-256 manifest."
        status={{ label: `${ARTIFACTS.length} artefacts`, tone: "match" }}
      />
      <div className="flex-1 p-6 space-y-6">
        {["0.1", "0.2", "0.3", "0.4"].map((sprint) => {
          const items = ARTIFACTS.filter((a) => a.sprint === sprint);
          if (items.length === 0) return null;
          return (
            <Card key={sprint}>
              <CardHeader>
                <CardTitle className="text-base">Sprint {sprint}</CardTitle>
                <CardDescription>
                  {sprint === "0.1" ? "Currently shipped. 5 output artefacts + chain of custody." : "Roadmap — see master prompt §14."}
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
                  {items.map((a) => {
                    const Icon = ICONS[a.kind];
                    return (
                      <div key={a.name} className="rounded-lg border p-3 flex items-start gap-3 hover:bg-accent/30 transition-colors">
                        <div className="h-9 w-9 rounded-md bg-primary/10 text-primary grid place-items-center shrink-0">
                          <Icon className="h-4 w-4" />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <code className="text-xs font-mono truncate">{a.name}</code>
                            {a.signed && <Hash className="h-3 w-3 text-[var(--match)]" />}
                          </div>
                          <p className="text-[11px] text-muted-foreground mt-0.5 line-clamp-2">{a.description}</p>
                          <div className="flex items-center justify-between mt-1.5">
                            <Badge variant="outline" className="text-[9px]">{a.size}</Badge>
                            <Button variant="ghost" size="sm" disabled={sprint !== "0.1"} className="h-6 px-2">
                              <Download className="h-3 w-3" />
                            </Button>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>
    </>
  );
}