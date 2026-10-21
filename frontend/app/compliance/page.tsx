"use client";

/**
 * Compliance dashboard.
 *
 * Client component on purpose. As an async server component this page was
 * evaluated at *build* time (``output: "export"``), so it baked the fixture
 * scores straight into the static HTML and the browser never re-fetched them:
 * a deployment with a live backend still showed the demo numbers, with no
 * warning, forever. It now reads at runtime through ``useResource`` and marks
 * fixture data with ``<DataSourceCallout>`` like every other data screen.
 *
 * HONESTY, and this is the screen where it matters most
 * -------------------------------------------------------
 * A compliance screen that prints a green tick it did not measure is the
 * worst defect this product can ship: the reader is an auditor, and the tick
 * is the thing they will check. So:
 *
 *   - the readiness is read with ``getComplianceVerified``, which **rejects**
 *     instead of returning the demo payload. A failed read is an error state
 *     that names the endpoint — never the demo's seven green ticks;
 *   - the air-gap row is **three-state** (enforced / not enforced /
 *     unverified), because "enforced" and "we could not check" are different
 *     answers and the sidebar's rail already says which one it has;
 *   - the twelve controls are split into the ones the API **measures** and the
 *     ones it does not, and the ones it does not are marked as such instead of
 *     being given a verdict.
 */

import * as React from "react";
import { PageShell } from "@/components/page-shell";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { DataSourceCallout } from "@/components/data-source-notice";
import { ErrorState } from "@/components/ui/error-state";
import { useResource } from "@/components/use-resource";
import { getComplianceVerified } from "@/lib/api";
import catalogue from "@/lib/i18n/routes/compliance.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";
import type { ComplianceReadiness } from "@/lib/types";
import { CheckCircle2, HelpCircle, ShieldAlert } from "lucide-react";
import { ComplianceDownloadButton } from "@/components/compliance-download-button";

registerCatalogue("compliance", catalogue);

export default function CompliancePage() {
  const { t } = useI18n();
  const res = useResource<ComplianceReadiness>(() => getComplianceVerified(), []);
  const compliance = res.data;

  // Until the read settles there is nothing true to show, so show a
  // placeholder rather than the fixture numbers this page used to bake in.
  if (!compliance) {
    if (res.error) {
      // A failed read is a failed read, not a page that is still loading. The
      // endpoint is named because the reader has to go and look at it.
      return (
        <PageShell
          title={t("app.compliance.title")}
          subtitle={t("app.compliance.subtitle")}
          status={{ label: t("app.compliance.status.notRead"), tone: "excluded" }}
        >
          <ErrorState
            title={t("app.compliance.error.title")}
            message={
              <>
                {/* The backend writes the reason in English: it is declared as
                    such instead of being read with Spanish phonetics. */}
                <span lang="en">{res.error}</span> — {t("app.compliance.error.message")}
              </>
            }
            onRetry={res.reload}
            retryLabel={t("common.retry")}
          />
        </PageShell>
      );
    }
    return (
      <PageShell
        title={t("app.compliance.title")}
        subtitle={t("app.compliance.subtitle")}
        status={{ label: t("app.compliance.status.loading"), tone: "neutral" }}
      >
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} variant="block" className="h-32" />
          ))}
        </div>
      </PageShell>
    );
  }

  const overall = (compliance.rgpd_score + compliance.lopdgdd_score + compliance.eu_ai_act_score + compliance.ens_media_score) / 4;

  return (
    <PageShell
      reads={["/api/compliance"]}
      title={t("app.compliance.title")}
      subtitle={t("app.compliance.subtitle")}
      status={{
        // The badge used to read "67%" with nothing to say what the 67 was a
        // percentage *of*. It is the unweighted mean of four sub-scores, and
        // an unweighted mean of a self-assessment is not a certification —
        // saying which is the whole point of this screen.
        label: t("app.compliance.status.mean", { pct: (overall * 100).toFixed(0) }),
        tone: overall >= 0.85 ? "match" : "candidate",
      }}
    >
      {/* Provenance first: a compliance score read from a fixture is not a
          compliance score. */}
      <DataSourceCallout />
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <FrameworkCard name="RGPD" score={compliance.rgpd_score} region="EU" />
        <FrameworkCard name="LOPDGDD" score={compliance.lopdgdd_score} region="ES" />
        <FrameworkCard name="EU AI Act" score={compliance.eu_ai_act_score} region="EU" />
        <FrameworkCard name="ENS-media" score={compliance.ens_media_score} region="ES" />
      </div>

      <Tabs defaultValue="readiness">
        <TabsList>
          <TabsTrigger value="readiness">{t("app.compliance.tab.readiness")}</TabsTrigger>
          <TabsTrigger value="dpia">DPIA / DPA</TabsTrigger>
          <TabsTrigger value="ai-act">{t("app.compliance.tab.aiAct")}</TabsTrigger>
          <TabsTrigger value="controls">{t("app.compliance.tab.controls")}</TabsTrigger>
        </TabsList>

        <TabsContent value="readiness">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle className="text-base">{t("app.compliance.breakdown.title")}</CardTitle>
                <CardDescription>
                  {t("app.compliance.breakdown.description", { pct: (overall * 100).toFixed(0) })}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {(["rgpd_score", "lopdgdd_score", "eu_ai_act_score", "ens_media_score"] as const).map((k) => {
                  const score = compliance[k];
                  const label = k.replace("_score", "").toUpperCase();
                  return (
                    <div key={k} className="space-y-1.5">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium">{label}</span>
                        <span className="tabular-nums">{(score * 100).toFixed(0)}%</span>
                      </div>
                      <Progress
                        value={score * 100}
                        label={t("app.compliance.progress.readiness", { framework: label })}
                      />
                      <p className="text-xs text-muted-foreground">
                        {score >= 0.9
                          ? t("app.compliance.readiness.ready")
                          : score >= 0.7
                            ? t("app.compliance.readiness.improving")
                            : t("app.compliance.readiness.gaps")}
                      </p>
                    </div>
                  );
                })}
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="text-base">{t("app.compliance.controls.title")}</CardTitle>
                <CardDescription>
                  {t("app.compliance.controls.description")}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                <ControlRow label={t("app.compliance.control.payroll")} ok={compliance.payroll_refused} />
                <ControlRow label={t("app.compliance.control.art9")} ok={compliance.gdpr_art9_reduced} />
                <ControlRow
                  label={t("app.compliance.control.signedAndAnchored")}
                  ok={compliance.audit_log_signed}
                />
                <ControlRow
                  label={t("app.compliance.control.chainVerifies")}
                  ok={compliance.audit_log_chain_intact}
                />
                <ControlRow label={t("app.compliance.control.airGap")} ok={compliance.air_gap_enforced} />
                <ControlRow label={t("app.compliance.control.sbom")} ok={compliance.sbom_present} />
                <ControlRow label={t("app.compliance.control.custody")} ok={compliance.chain_of_custody_present} />
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="dpia">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle className="text-base">{t("app.compliance.dpia.title")}</CardTitle>
                <CardDescription>
                  {t("app.compliance.dpia.description")}
                </CardDescription>
              </div>
              <div className="flex gap-2">
                <ComplianceDownloadButton kind="dpia" label="DPIA.md" />
                <ComplianceDownloadButton kind="dpa" label="DPA.md" />
              </div>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("app.compliance.dpia.column.section")}</TableHead>
                    <TableHead>{t("app.compliance.dpia.column.description")}</TableHead>
                    <TableHead className="w-32">{t("app.compliance.dpia.column.inTemplate")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {DPIA_SECTIONS.map((s) => (
                    <TableRow key={s.id}>
                      <TableCell className="font-medium text-xs" lang="es">{s.id}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">{t(s.descKey)}</TableCell>
                      <TableCell>
                        <Badge variant={s.critical ? "excluded" : "neutral"} size="sm">
                          {s.critical
                            ? t("app.compliance.dpia.badge.required")
                            : t("app.compliance.dpia.badge.standard")}
                        </Badge>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="ai-act">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">{t("app.compliance.annex.title")}</CardTitle>
              <CardDescription>
                {t("app.compliance.annex.description")}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("app.compliance.annex.column.section")}</TableHead>
                    <TableHead>{t("app.compliance.annex.column.topic")}</TableHead>
                    <TableHead>{t("app.compliance.annex.column.evidence")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {ANNEX_IV.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell className="font-mono text-xs">{r.id}</TableCell>
                      {/* The topic and the evidence are the generated file's own
                          words and identifiers — the file the download button
                          produces is in English, so these two columns are
                          declared as English instead of being translated. */}
                      <TableCell className="text-xs" lang="en">{r.topic}</TableCell>
                      <TableCell className="text-xs text-muted-foreground" lang="en">{r.evidence}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="controls">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">{t("app.compliance.controlsTab.title")}</CardTitle>
              <CardDescription>
                {t("app.compliance.controlsTab.description")}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-10">#</TableHead>
                    <TableHead>{t("app.compliance.controlsTab.column.control")}</TableHead>
                    <TableHead className="w-40">{t("app.compliance.controlsTab.column.status")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {MASTER_PROMPT_CONTROLS.map((c) => {
                    const measured = c.measuredBy
                      ? (compliance[c.measuredBy] ?? null)
                      : null;
                    const isMeasured = c.measuredBy !== undefined;
                    return (
                      <TableRow key={c.id}>
                        <TableCell className="font-mono text-xs">{c.id}</TableCell>
                        {/* The name of the control is the interface's own copy:
                            the reader has to be able to act on it, so it is
                            translated. */}
                        <TableCell className="text-xs">{t(c.nameKey)}</TableCell>
                        <TableCell>
                          {isMeasured ? (
                            <Badge variant={measured ? "match" : "excluded"} size="sm">
                              {measured
                                ? t("app.compliance.controlsTab.badge.enforced")
                                : t("app.compliance.controlsTab.badge.notEnforced")}
                            </Badge>
                          ) : (
                            <Badge variant="neutral" size="sm">
                              {t("common.notMeasured")}
                            </Badge>
                          )}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
              <p className="t-meta mt-3 text-muted-foreground">
                {t("app.compliance.controlsTab.note")}
              </p>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </PageShell>
  );
}

function FrameworkCard({ name, score, region }: { name: string; score: number; region: string }) {
  const { t } = useI18n();
  const tone = score >= 0.9 ? "match" : score >= 0.7 ? "candidate" : "reduced";
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardDescription className="text-xs uppercase tracking-wider flex items-center justify-between">
          {name}
          <Badge variant="outline" size="sm">{region}</Badge>
        </CardDescription>
      </CardHeader>
      <CardContent className="pt-0">
        <div className="flex items-baseline gap-2">
          <span className="text-3xl font-semibold tabular-nums">{(score * 100).toFixed(0)}</span>
          <span className="text-xs text-muted-foreground">/ 100</span>
        </div>
        <Progress
          value={score * 100}
          className="mt-2"
          label={t("app.compliance.progress.readiness", { framework: name })}
        />
        <Badge variant={tone} className="mt-2" size="sm">
          {tone === "match"
            ? t("app.compliance.framework.ready")
            : tone === "candidate"
              ? t("app.compliance.framework.improving")
              : t("app.compliance.framework.gaps")}
        </Badge>
      </CardContent>
    </Card>
  );
}

/**
 * One control, and the three answers it can have.
 *
 * `null` is the third state and it is not a decoration: "the control holds"
 * and "we could not check" are different facts, and the sidebar's air-gap rail
 * already prints the second one. A tick that cannot be earned is not printed.
 */
function ControlRow({ label, ok }: { label: string; ok: boolean | null }) {
  const { t } = useI18n();
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-muted-foreground">{label}</span>
      {ok === null ? (
        <span className="flex items-center gap-1 text-muted-foreground">
          <HelpCircle aria-hidden className="h-3.5 w-3.5" />
          <span className="text-[10px]">{t("common.unverified")}</span>
        </span>
      ) : ok ? (
        <CheckCircle2 aria-hidden className="h-3.5 w-3.5 text-[var(--match)]" />
      ) : (
        <ShieldAlert aria-hidden className="h-3.5 w-3.5 text-[var(--excluded)]" />
      )}
    </div>
  );
}

/**
 * The sections of the DPIA template, and what each one is for.
 *
 * The section names are the template's own, and the template is written in
 * Spanish, so they stay exactly as they are: the cell that shows them declares
 * `lang="es"`, which is what WCAG 3.1.2 asks for a passage in another
 * language. The description of each section is prose the reader has to
 * understand, so it is a catalogue key and is translated.
 */
const DPIA_SECTIONS = [
  { id: "1. Descripción", descKey: "app.compliance.dpia.desc.1", critical: false },
  { id: "2. Necesidad", descKey: "app.compliance.dpia.desc.2", critical: false },
  { id: "3. Riesgos", descKey: "app.compliance.dpia.desc.3", critical: true },
  { id: "4. Medidas", descKey: "app.compliance.dpia.desc.4", critical: false },
  { id: "5. Salvaguardas", descKey: "app.compliance.dpia.desc.5", critical: false },
  { id: "6. Anexo", descKey: "app.compliance.dpia.desc.6", critical: false },
];

/**
 * The section map of the generated Annex IV file.
 *
 * `topic` and `evidence` are the generated document's own words and
 * identifiers, so they stay in English and the cells that hold them are
 * declared as English.
 */
const ANNEX_IV = [
  { id: "1", topic: "General description of the AI system", evidence: "Master prompt §4, §10" },
  { id: "2", topic: "Detailed description of elements", evidence: "silos/connectors/, matching/" },
  { id: "3", topic: "Data and data governance", evidence: "DistSignature, EXCLUDED_PATTERNS, SPECIAL_PATTERNS" },
  { id: "4", topic: "Computational resources", evidence: "Makefile, SETUP.bat, Dockerfile (Sprint 2)" },
  { id: "5", topic: "Logging (automatic event logs)", evidence: "audit_log.py, getAuditLog()" },
  { id: "6", topic: "Risk management system", evidence: "AIRGAP guard, payroll refusal, Art. 9 reduction" },
  { id: "7", topic: "Cybersecurity", evidence: "AES-256-GCM (0.2), Argon2id (0.2)" },
  { id: "8", topic: "Post-market monitoring", evidence: "out/artefacts.sha256, signed releases" },
];

/**
 * The twelve non-negotiables, and **which of them the API can measure**.
 *
 * The statuses used to be compile-time constants — `"ok"` and `"partial"` —
 * printed next to a green badge, which is a screen telling an auditor that
 * something was verified when nothing had been read. Now a control names the
 * payload field that measures it, and the ones the API does not report are
 * marked **not measured**, which is a different claim and the honest one.
 *
 * The `name` of each control is the interface's own copy — the reader has to
 * be able to act on it — so it is a catalogue key and is translated.
 */
const MASTER_PROMPT_CONTROLS: {
  id: number;
  nameKey: string;
  measuredBy?: keyof ComplianceReadiness;
}[] = [
  { id: 1, nameKey: "app.compliance.controlsTab.name.1", measuredBy: "air_gap_enforced" },
  { id: 2, nameKey: "app.compliance.controlsTab.name.2" },
  { id: 3, nameKey: "app.compliance.controlsTab.name.3" },
  { id: 4, nameKey: "app.compliance.controlsTab.name.4" },
  { id: 5, nameKey: "app.compliance.controlsTab.name.5" },
  { id: 6, nameKey: "app.compliance.controlsTab.name.6", measuredBy: "payroll_refused" },
  { id: 7, nameKey: "app.compliance.controlsTab.name.7", measuredBy: "gdpr_art9_reduced" },
  { id: 8, nameKey: "app.compliance.controlsTab.name.8" },
  { id: 9, nameKey: "app.compliance.controlsTab.name.9" },
  { id: 10, nameKey: "app.compliance.controlsTab.name.10", measuredBy: "chain_of_custody_present" },
  { id: 11, nameKey: "app.compliance.controlsTab.name.11" },
  { id: 12, nameKey: "app.compliance.controlsTab.name.12" },
];
