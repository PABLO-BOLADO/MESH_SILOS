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
import catalogue from "@/lib/i18n/routes/artifacts.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";
import { getArtifactsVerified } from "@/lib/verified-api";
import { Download, FileSpreadsheet, FileCode2, FileJson, FileImage, FileText, RefreshCw } from "lucide-react";
import { toast } from "sonner";

interface Artifact {
  name: string;
  size: number;
  /**
   * The catalogue key of the description, not the description itself.
   *
   * The description is a sentence the reader has to understand, so it is
   * translated like any other prose. Keeping the key here leaves `describe()`
   * pure and keeps the API read free of any language dependency.
   */
  descriptionKey: string;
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
function describe(name: string): { descriptionKey: string; kind: Artifact["kind"] } {
  if (name === "id_crosswalk.csv") return { descriptionKey: "app.artifacts.desc.crosswalkCsv", kind: "csv" };
  if (name === "id_crosswalk.parquet") return { descriptionKey: "app.artifacts.desc.crosswalkParquet", kind: "parquet" };
  if (name === "map.html") return { descriptionKey: "app.artifacts.desc.mapHtml", kind: "html" };
  if (name === "weave.json") return { descriptionKey: "app.artifacts.desc.weaveJson", kind: "json" };
  // `artefacts.sha256` used to say `signed: true` with the description "Chain of
  // custody for the artefacts above". It is a SHA-256 checksum manifest, not a
  // signature: anyone who can write the artefacts can recompute it. Calling
  // that custody claimed a control the file does not provide.
  if (name === "artefacts.sha256") return { descriptionKey: "app.artifacts.desc.checksums", kind: "txt" };
  // The signing of the audit log is the writer's design, not a property this
  // screen checked. The endpoint reports a name and a size, so the badge that
  // used to say "signed" — a verdict on a file nobody verified — is gone, and
  // the description says what is and is not known.
  if (name === "audit.jsonl") return { descriptionKey: "app.artifacts.desc.auditLog", kind: "json" };
  if (name.endsWith(".csv")) return { descriptionKey: "app.artifacts.desc.csv", kind: "csv" };
  if (name.endsWith(".parquet")) return { descriptionKey: "app.artifacts.desc.parquet", kind: "parquet" };
  if (name.endsWith(".json")) return { descriptionKey: "app.artifacts.desc.json", kind: "json" };
  if (name.endsWith(".md")) return { descriptionKey: "app.artifacts.desc.md", kind: "md" };
  if (name.endsWith(".yaml") || name.endsWith(".yml")) return { descriptionKey: "app.artifacts.desc.yaml", kind: "yaml" };
  if (name.endsWith(".html")) return { descriptionKey: "app.artifacts.desc.html", kind: "html" };
  if (name.endsWith(".sql")) return { descriptionKey: "app.artifacts.desc.sql", kind: "sql" };
  return { descriptionKey: "app.artifacts.desc.output", kind: "txt" };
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
    descriptionKey: d.descriptionKey, kind: d.kind,
  };
}

registerCatalogue("artifacts", catalogue);

export default function ArtifactsPage() {
  const { t, n } = useI18n();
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
  const res = useResource<{ items: Artifact[]; produced: string[]; missing: string[] }>(
    () =>
      getArtifactsVerified().then((raw) => ({
        items: raw.items.map(toArtifact),
        produced: raw.produced_groups ?? [],
        missing: raw.missing_groups ?? [],
      })),
    [],
  );
  const items = res.data?.items;
  const producedGroups = res.data?.produced ?? [];
  const missingGroups = res.data?.missing ?? [];
  const [downloading, setDownloading] = React.useState<string | null>(null);

  const onDownload = React.useCallback(async (name: string) => {
    setDownloading(name);
    try {
      await downloadArtifact(name);
      toast.success(t("app.artifacts.toast.downloaded", { name }));
    } catch (e) {
      toast.error(t("app.artifacts.toast.failed"), {
        // The message comes from the backend, which writes in English, so it is
        // declared as English instead of being read with Spanish phonetics.
        description: <span lang="en">{e instanceof Error ? e.message : String(e)}</span>,
      });
    } finally {
      setDownloading(null);
    }
  }, [t]);

  const listed = React.useMemo(() => items ?? [], [items]);

  return (
    <PageShell
      reads={["/api/artifacts"]}
      title={t("app.artifacts.title")}
      subtitle={t("app.artifacts.subtitle")}
      status={{
        // A failed read is not an empty output directory, so the count is only
        // printed when the read answered.
        label: res.loading
          ? t("app.artifacts.status.loading")
          : res.error
            ? t("app.artifacts.status.notRead")
            : unverified
              ? t("common.unverified")
              : t("app.artifacts.status.count", {
                count: n(items?.length ?? 0),
                noun: (items?.length ?? 0) === 1
                  ? t("app.artifacts.noun.artefact")
                  : t("app.artifacts.noun.artefacts"),
              }),
        tone: res.loading || res.error || unverified || !items?.length ? "neutral" : "match",
      }}
    >
      <DataSourceCallout />

      <div className="flex justify-end">
        <Button variant="outline" size="sm" onClick={res.reload} disabled={res.loading}>
          <RefreshCw className={res.loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} /> {t("common.refresh")}
        </Button>
      </div>

      {res.loading && (
        <Card>
          <CardContent className="p-12 text-center text-muted-foreground text-sm">
            {t("app.artifacts.loading")}
          </CardContent>
        </Card>
      )}

      {res.error ? (
        <Card>
          <CardContent className="p-12 text-center text-muted-foreground text-sm">
            <ErrorState
              title={t("app.artifacts.error.title")}
              message={
                <>
                  {/* The backend writes the reason in English: it is declared as
                      such instead of being read with Spanish phonetics. */}
                  <span lang="en">{res.error}</span> {t("app.artifacts.error.message")}
                </>
              }
              onRetry={res.reload}
              retryLabel={t("common.retry")}
            />
          </CardContent>
        </Card>
      ) : null}

      {!res.loading && !res.error && items !== undefined && items.length === 0 && (
        <Card>
          <CardContent className="p-12 text-center text-muted-foreground text-sm space-y-2">
            {/* The read answers with the list itself, so an empty list here can
                only mean the endpoint reported no artefacts. Asserting that is
                safe; asserting it after a failed read never was. */}
            <p>{t("app.artifacts.empty.title")}</p>
            <p className="text-xs">{t("app.artifacts.empty.hint")}</p>
          </CardContent>
        </Card>
      )}

      {/*
        The groups this run did **not** produce.

        The endpoint reports them, so the screen can say it: "this project
        produced no translation tables" is a different sentence from "there is
        nothing to see", and a reader who cannot tell them apart will read a
        missing artefact as a missing feature. The list of groups comes from
        the backend's one definition of the artefact set; the client does not
        keep a second copy of it.
      */}
      {!res.loading && !res.error && missingGroups.length > 0 && (
        <Card tone="well">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">{t("app.artifacts.missing.title")}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1 text-xs text-muted-foreground">
            <p>{t("app.artifacts.missing.body")}</p>
            <ul className="flex flex-wrap gap-1.5 pt-1">
              {missingGroups.map((g) => (
                <li key={g}>
                  <Badge size="sm" variant="neutral" className="t-mono">
                    {g}
                  </Badge>
                </li>
              ))}
            </ul>
            {producedGroups.length > 0 && (
              <p className="pt-2 text-muted-foreground">
                {t("app.artifacts.missing.produced")}{" "}
                <span className="t-mono">{producedGroups.join(", ")}</span>
              </p>
            )}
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
              <CardTitle className="text-base">{t("app.artifacts.title")}</CardTitle>
              <CardDescription>
                {t("app.artifacts.card.description", {
                  count: n(listed.length),
                  noun: listed.length === 1
                    ? t("app.artifacts.noun.file")
                    : t("app.artifacts.noun.files"),
                })}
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
                        <p className="text-xs text-muted-foreground mt-0.5 line-clamp-2">{t(a.descriptionKey)}</p>
                        <div className="flex items-center justify-between mt-1.5">
                          <Badge variant="outline" size="sm">{fmtSize(a.size)}</Badge>
                          <Button
                            variant="ghost" size="sm"
                            className="h-6 px-2"
                            onClick={() => onDownload(a.name)}
                            disabled={downloading === a.name}
                          >
                            <Download className="h-3 w-3 mr-1" />
                            {downloading === a.name ? "…" : t("app.artifacts.download")}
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