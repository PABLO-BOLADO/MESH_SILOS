"use client";

import * as React from "react";
import { motion } from "framer-motion";
import { PageShell } from "@/components/page-shell";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/error-state";
import { DataSourceCallout } from "@/components/data-source-notice";
import { useDataSource } from "@/components/data-source-provider";
import { useResource } from "@/components/use-resource";
import { downloadArtifact } from "@/lib/api";
import { getArtifactsVerified } from "@/lib/verified-api";
import { Download, FileSpreadsheet, FileCode2, FileJson, FileImage, FileText, RefreshCw } from "lucide-react";
import { toast } from "sonner";

interface Artifact {
  name: string;
  size: number;
  description: string;
  kind: "csv" | "parquet" | "json" | "html" | "yaml" | "txt" | "sql" | "md" | "xlsx";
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

/**
 * What the screen may say about each artefact.
 *
 * `GET /api/artifacts` publishes a name, a size and nothing else: no
 * signature state, no checksum state, no release, no sprint. So the
 * descriptions here describe what a file *is* — its format and its purpose —
 * and never state a property of the copy on disk that the endpoint did not
 * report.
 */
function describe(name: string): { description: string; kind: Artifact["kind"] } {
  if (name === "id_crosswalk.csv") return { description: "Promoted crosswalk, ready for BI tools.", kind: "csv" };
  if (name === "id_crosswalk.parquet") return { description: "Same crosswalk, columnar format.", kind: "parquet" };
  if (name === "map.html") return { description: "Self-contained interactive evidence map.", kind: "html" };
  if (name === "weave.json") return { description: "Orchestrator intermediate output.", kind: "json" };
  // `artefacts.sha256` used to say `signed: true` with the description "Chain of
  // custody for the artefacts above". It is a SHA-256 checksum manifest, not a
  // signature: anyone who can write the artefacts can recompute it. Calling
  // that custody claimed a control the file does not provide.
  if (name === "artefacts.sha256") return { description: "SHA-256 checksums of the artefacts above. A checksum manifest, not a signature: whoever can write an artefact can recompute it.", kind: "txt" };
  // The signing of the audit log is the writer's design, not a property this
  // screen checked. The endpoint reports a name and a size, so the badge that
  // used to say "signed" — a verdict on a file nobody verified — is gone, and
  // the description says what is and is not known.
  if (name === "audit.jsonl") return { description: "Append-only audit log, one JSON object per line. The writer signs each record with Ed25519; this screen read the name and the size, and checked no signature.", kind: "json" };
  if (name.endsWith(".csv")) return { description: "Comma-separated table artefact.", kind: "csv" };
  if (name.endsWith(".parquet")) return { description: "Columnar binary artefact.", kind: "parquet" };
  if (name.endsWith(".json")) return { description: "JSON artefact.", kind: "json" };
  if (name.endsWith(".md")) return { description: "Markdown document.", kind: "md" };
  if (name.endsWith(".yaml") || name.endsWith(".yml")) return { description: "YAML configuration.", kind: "yaml" };
  if (name.endsWith(".html")) return { description: "Self-contained HTML report.", kind: "html" };
  if (name.endsWith(".sql")) return { description: "SQL script (federated views / dbt models).", kind: "sql" };
  return { description: "Output artefact.", kind: "txt" };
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
  };
}

export default function ArtifactsPage() {
  const { unverified } = useDataSource();
  // The other eleven routes read through this primitive, so loading, refresh and
  // failure behave identically here instead of drifting. This page hand-rolled
  // its own fetch, and that is precisely how the "no artefacts yet" lie survived:
  // nothing in the local version could tell an empty result from a failed read.
  //
  // The read rejects rather than falling back to `[]`, because an empty list
  // and a failed list are different facts and this screen states facts about
  // the artefacts on disk. `res.error` is what tells them apart, and it was
  // declared here and never read.
  const res = useResource<Artifact[]>(
    () => getArtifactsVerified().then((raw) => raw.map(toArtifact)),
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

  const listed = React.useMemo(() => items ?? [], [items]);

  return (
    <PageShell
      reads={["/api/artifacts"]}
      title="Artefacts"
      subtitle="Downloadable outputs, as listed by GET /api/artifacts. The endpoint publishes names and sizes only: it reports no signature, no checksum and no release state, so this screen shows none."
      status={{
        // A failed read is not an empty output directory, so the count is only
        // printed when the read answered.
        label: res.loading
          ? "loading"
          : res.error
            ? "not read"
            : unverified
              ? "unverified"
              : `${items?.length ?? 0} artefacts`,
        tone: res.loading || res.error || unverified || !items?.length ? "neutral" : "match",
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

      {res.error ? (
        <Card>
          <CardContent className="p-12 text-center text-muted-foreground text-sm">
            <ErrorState
              title="The artefact list could not be read"
              message={
                <>
                  {res.error} This is a failed read, not an empty output
                  directory: nothing below says what the project has produced.
                </>
              }
              onRetry={res.reload}
            />
          </CardContent>
        </Card>
      ) : null}

      {!res.loading && !res.error && items !== null && items.length === 0 && (
        <Card>
          <CardContent className="p-12 text-center text-muted-foreground text-sm space-y-2">
            {/* The read answers with the list itself, so an empty list here can
                only mean the endpoint reported no artefacts. Asserting that is
                safe; asserting it after a failed read never was. */}
            <p>No artefacts yet.</p>
            <p className="text-xs">Click <strong>Run weave</strong> in the topbar to generate the orchestrator output.</p>
          </CardContent>
        </Card>
      )}

      {listed.length > 0 && (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
        >
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Artefacts</CardTitle>
              <CardDescription>
                {listed.length} file{listed.length === 1 ? "" : "s"} as reported by
                GET /api/artifacts. The endpoint reports no signature, no checksum
                and no release state for any of them.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
                {listed.map((a) => {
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
      )}
    </PageShell>
  );
}