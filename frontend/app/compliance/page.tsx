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
import type { ComplianceReadiness } from "@/lib/types";
import { CheckCircle2, HelpCircle, ShieldAlert } from "lucide-react";
import { ComplianceDownloadButton } from "@/components/compliance-download-button";

// Declared once: the loading branch and the loaded branch both render a header,
// and a second hardcoded copy is a second thing to forget to update.
const TITLE = "Compliance dashboard";
const SUBTITLE = "Designed for (not yet certified to) the four EU frameworks.";

export default function CompliancePage() {
  const res = useResource<ComplianceReadiness>(() => getComplianceVerified(), []);
  const compliance = res.data;

  // Until the read settles there is nothing true to show, so show a
  // placeholder rather than the fixture numbers this page used to bake in.
  if (!compliance) {
    if (res.error) {
      // A failed read is a failed read, not a page that is still loading. The
      // endpoint is named because the reader has to go and look at it.
      return (
        <PageShell title={TITLE} subtitle={SUBTITLE} status={{ label: "not read", tone: "excluded" }}>
          <ErrorState
            title="The compliance state could not be read"
            message={`${res.error} — this is a failed read of /api/compliance, not an empty report. Nothing on this page is measured until it succeeds.`}
            onRetry={res.reload}
          />
        </PageShell>
      );
    }
    return (
      <PageShell title={TITLE} subtitle={SUBTITLE} status={{ label: "loading", tone: "neutral" }}>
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
      title={TITLE}
      subtitle={SUBTITLE}
      status={{
        // The badge used to read "67%" with nothing to say what the 67 was a
        // percentage *of*. It is the unweighted mean of four sub-scores, and
        // an unweighted mean of a self-assessment is not a certification —
        // saying which is the whole point of this screen.
        label: `${(overall * 100).toFixed(0)}% mean of four`,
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
          <TabsTrigger value="readiness">Readiness</TabsTrigger>
          <TabsTrigger value="dpia">DPIA / DPA</TabsTrigger>
          <TabsTrigger value="ai-act">AI Act Annex IV</TabsTrigger>
          <TabsTrigger value="controls">Controls</TabsTrigger>
        </TabsList>

        <TabsContent value="readiness">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle className="text-base">Framework breakdown</CardTitle>
                <CardDescription>
                  Each line is a control surface the auditor will inspect. The{" "}
                  {(overall * 100).toFixed(0)}% in the header is the plain mean
                  of these four — not a weighted score and not a
                  certification. Read the lines, not the mean.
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
                      <Progress value={score * 100} label={`${label} readiness`} />
                      <p className="text-xs text-muted-foreground">
                        {score >= 0.9 ? "Ready for auditor walk-through." : score >= 0.7 ? "Improvements documented; gaps in audit log + release signing." : "Material gaps; do not claim certification."}
                      </p>
                    </div>
                  );
                })}
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Quick controls</CardTitle>
                <CardDescription>
                  Each row is the value the API returned, on the read above. A
                  row that could not be read says so instead of showing a tick.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                <ControlRow label="Payroll refusal enforced" ok={compliance.payroll_refused} />
                <ControlRow label="GDPR Art. 9 reduced" ok={compliance.gdpr_art9_reduced} />
                <ControlRow
                  label="Audit log signed AND anchored (Ed25519)"
                  ok={compliance.audit_log_signed}
                />
                <ControlRow
                  label="Audit log chain verifies (against the anchor when one is pinned)"
                  ok={compliance.audit_log_chain_intact}
                />
                <ControlRow label="Air-gap enforced" ok={compliance.air_gap_enforced} />
                <ControlRow label="SBOM present per release" ok={compliance.sbom_present} />
                <ControlRow label="Chain of custody (SHA-256)" ok={compliance.chain_of_custody_present} />
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="dpia">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle className="text-base">DPIA / DPA generator</CardTitle>
                <CardDescription>
                  Article 35 RGPD · LOPDGDD §77. The download below is produced
                  from the latest run; the table is the template&apos;s own table
                  of contents, not a measurement of this installation.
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
                    <TableHead>Section</TableHead>
                    <TableHead>Description</TableHead>
                    <TableHead className="w-32">In the template</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {DPIA_SECTIONS.map((s) => (
                    <TableRow key={s.id}>
                      <TableCell className="font-medium text-xs">{s.id}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">{s.desc}</TableCell>
                      <TableCell>
                        <Badge variant={s.critical ? "excluded" : "neutral"} size="sm">
                          {s.critical ? "required" : "standard"}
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
              <CardTitle className="text-base">EU AI Act · Annex IV technical file</CardTitle>
              <CardDescription>
                The section map of the Annex IV file the run produces, and where
                each section finds its evidence. This is the product&apos;s own
                map of its own document — it is not a measurement of this
                installation, and the file it maps is the one the download
                button produces.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Annex IV §</TableHead>
                    <TableHead>Topic</TableHead>
                    <TableHead>Where the evidence is</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {ANNEX_IV.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell className="font-mono text-xs">{r.id}</TableCell>
                      <TableCell className="text-xs">{r.topic}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">{r.evidence}</TableCell>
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
              <CardTitle className="text-base">Master prompt §2 controls</CardTitle>
              <CardDescription>
                The twelve non-negotiables of the product&apos;s design. Four of
                them are reported by the API and carry the value it returned;
                the other eight cannot be measured from this screen, and are
                marked as unmeasured rather than given a verdict.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-10">#</TableHead>
                    <TableHead>Control</TableHead>
                    <TableHead className="w-40">Status</TableHead>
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
                        <TableCell className="text-xs">{c.name}</TableCell>
                        <TableCell>
                          {isMeasured ? (
                            <Badge variant={measured ? "match" : "excluded"} size="sm">
                              {measured ? "enforced" : "not enforced"}
                            </Badge>
                          ) : (
                            <Badge variant="neutral" size="sm">
                              not measured
                            </Badge>
                          )}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
              <p className="t-meta mt-3 text-muted-foreground">
                &quot;Not measured&quot; means the API does not report it — not
                that the control is absent. The product&apos;s design is
                described in the master prompt; what this installation did is
                reported by the API, and only that is a verdict.
              </p>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </PageShell>
  );
}

function FrameworkCard({ name, score, region }: { name: string; score: number; region: string }) {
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
        <Progress value={score * 100} className="mt-2" label={`${name} readiness`} />
        <Badge variant={tone} className="mt-2" size="sm">
          {tone === "match" ? "ready for auditor" : tone === "candidate" ? "improvements logged" : "gaps open"}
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
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-muted-foreground">{label}</span>
      {ok === null ? (
        <span className="flex items-center gap-1 text-muted-foreground">
          <HelpCircle aria-hidden className="h-3.5 w-3.5" />
          <span className="text-[10px]">unverified</span>
        </span>
      ) : ok ? (
        <CheckCircle2 aria-hidden className="h-3.5 w-3.5 text-[var(--match)]" />
      ) : (
        <ShieldAlert aria-hidden className="h-3.5 w-3.5 text-[var(--excluded)]" />
      )}
    </div>
  );
}

const DPIA_SECTIONS = [
  { id: "1. Descripción", desc: "Nature, scope, context and purposes of the processing.", critical: false },
  { id: "2. Necesidad", desc: "Necessity and proportionality of the processing.", critical: false },
  { id: "3. Riesgos", desc: "Risks to the rights and freedoms of data subjects.", critical: true },
  { id: "4. Medidas", desc: "Measures envisaged to address the risks.", critical: false },
  { id: "5. Salvaguardas", desc: "Safeguards, security measures, mechanisms to ensure RGPD compliance.", critical: false },
  { id: "6. Anexo", desc: "Annex: data flows, processors, transfers, retention.", critical: false },
];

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
 */
const MASTER_PROMPT_CONTROLS: {
  id: number;
  name: string;
  measuredBy?: keyof ComplianceReadiness;
}[] = [
  { id: 1, name: "Local-first (no outbound network)", measuredBy: "air_gap_enforced" },
  { id: 2, name: "Read-only on user data" },
  { id: 3, name: "No migration by default" },
  { id: 4, name: "Match by content, not by header" },
  { id: 5, name: "Deterministic orchestrator + SLM arbiter" },
  { id: 6, name: "Never payroll (hard-excluded)", measuredBy: "payroll_refused" },
  { id: 7, name: "GDPR special categories explicit", measuredBy: "gdpr_art9_reduced" },
  { id: 8, name: "EU AI Act transparency (logging)" },
  { id: 9, name: "No telemetry" },
  { id: 10, name: "Verifiable chain of custody", measuredBy: "chain_of_custody_present" },
  { id: 11, name: "Auditor-first explanations" },
  { id: 12, name: "User owns everything (wipe on command)" },
];
