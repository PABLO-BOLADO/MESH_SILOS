"use client";

import * as React from "react";
import { motion } from "framer-motion";
import { PageShell } from "@/components/page-shell";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DataSourceCallout } from "@/components/data-source-notice";
import { useDataSource } from "@/components/data-source-provider";
import { useResource } from "@/components/use-resource";
import { downloadArtifact, getArtifacts } from "@/lib/api";
import { Download, FileSpreadsheet, FileCode2, FileJson, FileImage, FileText, RefreshCw } from "lucide-react";
import { toast } from "sonner";

interface Artifact {
  name: string;
  size: number;
  description: string;
  kind: "csv" | "parquet" | "json" | "html" | "yaml" | "txt" | "sql" | "md" | "xlsx";
  sprint: string;
  signed: boolean;
}

const ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  csv: FileSpreadsheet,
  parquet: FileSpreadsheet,
  json: FileJson,
  html: FileImage,
  yaml: FileText,
  txt: FileText,
  sql: FileCode2,
  md: FileText,
};

function describe(name: string): { description: string; kind: Artifact["kind"]; signed: boolean } {
  if (name === "id_crosswalk.csv") return { description: "Promoted crosswalk, ready for BI tools.", kind: "csv", signed: false };
  if (name === "id_crosswalk.parquet") return { description: "Same crosswalk, columnar format.", kind: "parquet", signed: false };
  if (name === "map.html") return { description: "Self-contained interactive evidence map.", kind: "html", signed: false };
  if (name === "weave.json") return { description: "Orchestrator intermediate output.", kind: "json", signed: false };
  // `signed` means "this file's records carry an Ed25519 signature", and it
  // is set from what `mesh_silos verify` actually writes -- measured against a
  // real run, which produced: artefacts.sha256, audit.jsonl,
  // compliance_readiness.html, executive_summary.html, fk_candidates.csv,
  // golden_records.csv, id_crosswalk.csv, id_crosswalk.parquet, map.html,
  // temporal_windows.csv, validation_rules.yaml, weave.json.
  //
  // Three entries this map used to carry named files nothing writes:
  // `candidates.json` (the evidence graph is weave.json), `audit_log.jsonl`
  // (the file is audit.jsonl) and `audit_log.sig`, which no code path
  // creates at all. Dead branches, so they changed nothing on screen -- but
  // they read as a contract, and a reader auditing this file would have
  // believed the product emitted a detached signature it does not emit.
  //
  // `artefacts.sha256` said `signed: true` with the description "Chain of
  // custody for the artefacts above". It is a SHA-256 checksum manifest,
  // not a signature: anyone who can write the artefacts can recompute it.
  // Calling that custody claimed a control the file does not provide.
  if (name === "artefacts.sha256") return { description: "SHA-256 checksums of the artefacts above. A checksum manifest, not a signature: whoever can write an artefact can recompute it.", kind: "txt", signed: false };
  if (name === "audit.jsonl") return { description: "Append-only audit log, one JSON object per line, each Ed25519-signed. Tamper-evident; tamper-proof only when $MESH_AUDIT_PUBLIC_KEY_HEX pins the key.", kind: "json", signed: true };
  if (name.endsWith(".csv")) return { description: "Comma-separated table artefact.", kind: "csv", signed: false };
  if (name.endsWith(".parquet")) return { description: "Columnar binary artefact.", kind: "parquet", signed: false };
  if (name.endsWith(".json")) return { description: "JSON artefact.", kind: "json", signed: false };
  if (name.endsWith(".md")) return { description: "Markdown document.", kind: "md", signed: false };
  if (name.endsWith(".yaml") || name.endsWith(".yml")) return { description: "YAML configuration.", kind: "yaml", signed: false };
  if (name.endsWith(".html")) return { description: "Self-contained HTML report.", kind: "html", signed: false };
  if (name.endsWith(".sql")) return { description: "SQL script (federated views / dbt models).", kind: "sql", signed: false };
  return { description: "Output artefact.", kind: "txt", signed: false };
}

function sprintFor(name: string): string {
  if (["id_crosswalk.csv", "id_crosswalk.parquet", "candidates.json",
       "map.html", "weave.json", "artefacts.sha256"].includes(name)) return "0.1";
  if (name.startsWith("golden_") || name.startsWith("translation_") ||
      name.startsWith("validation_") || name.startsWith("temporal_") ||
      name.startsWith("fk_")) return "0.2";
  if (name.startsWith("dbt_") || name.startsWith("federated_") ||
      name.startsWith("neo4j_")) return "0.4";
  if (name.includes("audit") || name.endsWith(".sig")) return "0.5";
  return "0.1";
}

function fmtSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function toArtifact(r: { name: string; size: number }): Artifact {
  const d = describe(r.name);
  return {
    name: r.name, size: r.size,
    description: d.description, kind: d.kind,
    sprint: sprintFor(r.name), signed: d.signed,
  };
}

export default function ArtifactsPage() {
  const { unverified } = useDataSource();
  // The other eleven routes read through this primitive, so loading, refresh and
  // failure behave identically here instead of drifting. This page hand-rolled
  // its own fetch, and that is precisely how the "no artefacts yet" lie survived:
  // nothing in the local version could tell an empty result from a failed read.
  const res = useResource<Artifact[]>(
    () => getArtifacts().then((raw) => raw.map(toArtifact)),
    [],
  );
  const items = res.data;
  const [downloading, setDownloading] = React.useState<string | null>(null);

  const onDownload = React.useCallback(async (name: string) => {
    setDownloading(name);
    try {
      await downloadArtifact(name);
      toast.success(`Downloaded ${name}`);
    } catch (e) {
      toast.error("Download failed", {
        description: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setDownloading(null);
    }
  }, []);

  const grouped = React.useMemo(() => {
    if (!items) return [] as Array<{ sprint: string; items: Artifact[] }>;
    const map = new Map<string, Artifact[]>();
    for (const a of items) {
      const list = map.get(a.sprint) ?? [];
      list.push(a);
      map.set(a.sprint, list);
    }
    return [...map.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([sprint, list]) => ({ sprint, items: list }));
  }, [items]);

  return (
    <PageShell
      reads={["/api/artifacts"]}
      title="Artefacts"
      subtitle="Downloadable outputs the orchestrator produces. Each release pins a SHA-256 manifest."
      status={{
        // When the read fell back to fixtures, the count is not a count. Saying
        // "0 artefacts" in the header contradicts the banner directly above it.
        label: res.loading
          ? "loading"
          : unverified ? "not read"
          : `${items?.length ?? 0} artefacts`,
        tone: res.loading || unverified || !items?.length ? "neutral" : "match",
      }}
    >
      <DataSourceCallout />

      <div className="flex justify-end">
        <Button variant="outline" size="sm" onClick={res.reload} disabled={res.loading}>
          <RefreshCw className={res.loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} /> Refresh
        </Button>
      </div>

      {res.loading && (
        <Card>
          <CardContent className="p-12 text-center text-muted-foreground text-sm">
            Loading artefacts…
          </CardContent>
        </Card>
      )}

      {!res.loading && items !== null && items.length === 0 && (
        <Card>
          <CardContent className="p-12 text-center text-muted-foreground text-sm space-y-2">
            {/* `getArtifacts()` falls back to `[]` on any failure, so an empty
                list here is ambiguous: it can mean "there are none" or "we
                could not ask". Asserting the first one directly under a banner
                that says the figures are not trustworthy is the one thing this
                screen must not do. Only claim emptiness when the read was real. */}
            {unverified ? (
              <>
                <p>No artefact list could be read.</p>
                <p className="text-xs">
                  This is not a statement about your artefacts — the backend did
                  not return them. The status above says why.
                </p>
              </>
            ) : (
              <>
                <p>No artefacts yet.</p>
                <p className="text-xs">Click <strong>Run weave</strong> in the topbar to generate the orchestrator output.</p>
              </>
            )}
          </CardContent>
        </Card>
      )}

      {grouped.map(({ sprint, items: list }) => (
        <motion.div
          key={sprint}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
        >
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Sprint {sprint} outputs</CardTitle>
              <CardDescription>
                {sprint === "0.1" ? "Currently shipped. Crosswalk + evidence graph + checksum manifest." : "Live orchestrator output."}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
                {list.map((a) => {
                  const Icon = ICONS[a.kind] ?? FileText;
                  return (
                    <motion.div
                      key={a.name}
                      whileHover={{ y: -2 }}
                      transition={{ type: "spring", stiffness: 280, damping: 22 }}
                      className="rounded-lg border p-3 flex items-start gap-3 hover:bg-accent/30 transition-colors"
                    >
                      <div className="h-9 w-9 rounded-md bg-primary/10 text-primary grid place-items-center shrink-0">
                        <Icon className="h-4 w-4" />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <code className="text-xs font-mono truncate">{a.name}</code>
                          {a.signed && <Badge variant="match" size="sm">signed</Badge>}
                        </div>
                        <p className="text-xs text-muted-foreground mt-0.5 line-clamp-2">{a.description}</p>
                        <div className="flex items-center justify-between mt-1.5">
                          <Badge variant="outline" size="sm">{fmtSize(a.size)}</Badge>
                          <Button
                            variant="ghost" size="sm"
                            className="h-6 px-2"
                            onClick={() => onDownload(a.name)}
                            disabled={downloading === a.name}
                          >
                            <Download className="h-3 w-3 mr-1" />
                            {downloading === a.name ? "…" : "Download"}
                          </Button>
                        </div>
                      </div>
                    </motion.div>
                  );
                })}
              </div>
            </CardContent>
          </Card>
        </motion.div>
      ))}
    </PageShell>
  );
}