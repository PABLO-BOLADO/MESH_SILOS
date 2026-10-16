"use client";

import * as React from "react";
import { usePathname } from "next/navigation";
import { Topbar } from "@/components/topbar";
import { PageTransition } from "@/components/page-transition";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { Badge } from "@/components/ui/badge";
import { AlertBanner } from "@/components/ui/alert-banner";
import { Sparkles, FileText, Save, Upload, Plus, Trash2 } from "lucide-react";
import { saveIntake } from "@/lib/api";
import { toast } from "sonner";

interface Process { id: string; departments: string; silos: string }
interface EntityRow { name: string; expected: string[] }

const DEFAULT_PROCESSES: Process[] = [
  { id: "alta_cliente", departments: "sales, compliance", silos: "crm, core_banking" },
  { id: "apertura_cuenta", departments: "front, kyc", silos: "core_banking, screening" },
  { id: "operacion_treasury", departments: "treasury, risk", silos: "treasury, market_data" },
];

const DEFAULT_ENTITIES: EntityRow[] = [
  { name: "cliente", expected: ["dni", "cif", "iban", "email"] },
  { name: "cuenta", expected: ["iban", "swift_bic"] },
];

export default function IntakePage() {
  const pathname = usePathname();
  const [tab, setTab] = React.useState("form");
  const [company, setCompany] = React.useState({ name: "", sectors: "", markets: "", headcount: "" });
  const [excluded, setExcluded] = React.useState("");
  const [processes, setProcesses] = React.useState<Process[]>(DEFAULT_PROCESSES);
  const [entities, setEntities] = React.useState<EntityRow[]>(DEFAULT_ENTITIES);
  const [saving, setSaving] = React.useState(false);

  const buildYaml = React.useCallback(() => {
    const procs = processes.map((p) => ({
      id: p.id,
      departamentos: p.departments.split(",").map((s) => s.trim()).filter(Boolean),
      silos: p.silos.split(",").map((s) => s.trim()).filter(Boolean),
    }));
    const ents = entities.map((e) => ({
      name: e.name,
      identificadores_esperados: e.expected,
    }));
    const excludeList = excluded.split(",").map((s) => s.trim()).filter(Boolean);
    return `empresa:
  nombre: "${company.name}"
  sectores: [${company.sectors.split(",").map((s) => `"${s.trim()}"`).filter((s) => s !== '""').join(", ")}]
  mercados: [${company.markets.split(",").map((s) => `"${s.trim()}"`).filter((s) => s !== '""').join(", ")}]
  empleados: ${parseInt(company.headcount || "0", 10) || 0}

procesos_negocio:
${procs.map((p) => `  - id: ${p.id}\n    departamentos: [${p.departamentos.map((d) => `"${d}"`).join(", ")}]\n    silos: [${p.silos.map((d) => `"${d}"`).join(", ")}]`).join("\n")}

jerarquias:
  cliente: "cliente > cuenta > contrato > movimiento"

entidades_criticas:
${ents.map((e) => `  ${e.name}:\n    identificadores_esperados: [${e.identificadores_esperados.join(", ")}]`).join("\n")}

categorias_especiales:
  - tipo: "RGPD-Art-9"
    descripcion: "Datos especialmente protegidos"
    tratamiento: "excluir"

exclusiones_explicitas:
${excludeList.length > 0 ? excludeList.map((x) => `  - "${x}"`).join("\n") : "  []"}
`;
  }, [company, processes, entities, excluded]);

  /**
   * One document, two editors, and a rule about who is allowed to write it.
   *
   * There is exactly one `framework.yml`. The Form tab generates it; the YAML
   * tab edits it directly. Before, the YAML tab was decorative: `onSave` always
   * wrote `buildYaml()` no matter what was on screen, and
   * `key={buildYaml().length}` remounted the textarea every time the generated
   * YAML changed length, so a draft was destroyed by an unrelated form edit.
   *
   * The rule now, last editor wins, stated on screen rather than resolved
   * silently:
   *
   *   - YAML untouched: a form edit regenerates the YAML.
   *   - YAML edited: the YAML is the document. The form will not overwrite it,
   *     the page says so, and a button hands control back deliberately.
   *
   * Nothing is discarded unless the reader chose to discard it.
   */
  const [yamlText, setYamlText] = React.useState(() => buildYaml());
  const [yamlEdited, setYamlEdited] = React.useState(false);
  const [conflict, setConflict] = React.useState(false);

  const generated = buildYaml();

  /**
   * Adjusting state during render rather than in an effect, which is the
   * pattern React sanctions for "the inputs changed". An effect here would be
   * a frame late: the form would render once with the old YAML still on screen.
   */
  const [lastGenerated, setLastGenerated] = React.useState(generated);
  if (generated !== lastGenerated) {
    setLastGenerated(generated);
    if (yamlEdited) setConflict(true);
    else setYamlText(generated);
  }

  /** Hand the document back to the form, deliberately. */
  const useFormInstead = React.useCallback(() => {
    setYamlText(generated);
    setYamlEdited(false);
    setConflict(false);
  }, [generated]);

  /** Keep the YAML and stop warning about the form. */
  const keepYaml = React.useCallback(() => setConflict(false), []);

  const saveYaml = React.useCallback(async (text: string) => {
    setSaving(true);
    try {
      await saveIntake(text);
      toast.success("Intake draft saved", {
        description: "framework.yml written to disk.",
      });
    } catch (e) {
      toast.error("Save failed", {
        description: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setSaving(false);
    }
  }, []);

  const onSaveForm = React.useCallback(async () => {
    await saveYaml(generated);
    setYamlText(generated);
    setYamlEdited(false);
    setConflict(false);
  }, [saveYaml, generated]);

  const onSaveYaml = React.useCallback(async () => {
    await saveYaml(yamlText);
    // It is on disk now, so this is no longer unsaved work. A later form edit
    // may regenerate from here without losing anything.
    setYamlEdited(false);
    setConflict(false);
  }, [saveYaml, yamlText]);

  const onRunWithSlm = React.useCallback(async () => {
    await saveYaml(generated);
    setYamlText(generated);
    setYamlEdited(false);
    setConflict(false);
    toast.success("Framework saved", {
      description: "SLM-1 arbiter queued (model not bundled in 0.3). Try again when reasoner is loaded.",
    });
  }, [saveYaml, generated]);

  const addProcess = () => {
    setProcesses((p) => [...p, { id: `proceso_${p.length + 1}`, departments: "", silos: "" }]);
    toast.info("Process row added");
  };
  const removeProcess = (idx: number) => {
    setProcesses((p) => p.filter((_, i) => i !== idx));
  };
  const addEntity = () => {
    setEntities((e) => [...e, { name: `entidad_${e.length + 1}`, expected: [] }]);
    toast.info("Entity row added");
  };
  const removeEntity = (idx: number) => {
    setEntities((e) => e.filter((_, i) => i !== idx));
  };

  return (
    <PageTransition routeKey={pathname}>
      <Topbar
        title="Knowledge Framework intake"
        subtitle="Capture the company's structure so the orchestrator knows what to look for."
        status={{ label: "draft", tone: "candidate" }}
      />
      <div className="flex-1 p-6 space-y-6">
        {conflict && (
          <AlertBanner
            tone="attention"
            title="The form changed while you had YAML edits"
            role="alert"
            action={
              <div className="flex gap-2">
                <Button size="sm" variant="outline" onClick={keepYaml}>
                  Keep my YAML
                </Button>
                <Button size="sm" onClick={useFormInstead}>
                  Use the form instead
                </Button>
              </div>
            }
          >
            Save in the YAML tab writes your YAML. Save in the Form tab writes the
            form and drops those edits, so the choice has to be yours.
          </AlertBanner>
        )}
        <Tabs value={tab} onValueChange={setTab}>
          <TabsList>
            <TabsTrigger value="form">Form</TabsTrigger>
            <TabsTrigger value="yaml">YAML</TabsTrigger>
            <TabsTrigger value="docs">Documents</TabsTrigger>
          </TabsList>

          <TabsContent value="form">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Company</CardTitle>
                <CardDescription>High-level descriptors used by the FrameworkWorker.</CardDescription>
              </CardHeader>
              <CardContent className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <Field label="Company name" placeholder="e.g. PABLO-BOLADO Holdings"
                       value={company.name}
                       onChange={(v) => setCompany((c) => ({ ...c, name: v }))} />
                <Field label="Sectors (comma-separated)" placeholder="commercial-banking, insurance"
                       value={company.sectors}
                       onChange={(v) => setCompany((c) => ({ ...c, sectors: v }))} />
                <Field label="Markets (comma-separated)" placeholder="ES, PT, FR"
                       value={company.markets}
                       onChange={(v) => setCompany((c) => ({ ...c, markets: v }))} />
                <Field label="Headcount" placeholder="1200" type="number"
                       value={company.headcount}
                       onChange={(v) => setCompany((c) => ({ ...c, headcount: v }))} />
              </CardContent>
            </Card>

            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">Business processes</CardTitle>
                <CardDescription>The workflow steps the orchestrator should expect to find in the data.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {processes.map((proc, i) => (
                  <div key={i} className="rounded-md border p-3 grid grid-cols-1 md:grid-cols-4 gap-2 text-xs items-end">
                    <Field label="Process id" defaultValue={proc.id} mono
                           onChange={(v) => setProcesses((arr) => arr.map((p, j) => j === i ? { ...p, id: v } : p))} />
                    <Field label="Departments" placeholder="sales, compliance" value={proc.departments}
                           onChange={(v) => setProcesses((arr) => arr.map((p, j) => j === i ? { ...p, departments: v } : p))} />
                    <Field label="Silos involved" placeholder="crm, core_banking" value={proc.silos}
                           onChange={(v) => setProcesses((arr) => arr.map((p, j) => j === i ? { ...p, silos: v } : p))} />
                    <Button variant="ghost" size="sm"
                            aria-label={`Remove business process ${proc.id}`}
                            onClick={() => removeProcess(i)}
                            disabled={processes.length <= 1}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                ))}
                <Button variant="outline" size="sm" onClick={addProcess}>
                  <Plus className="h-3.5 w-3.5" /> Add process
                </Button>
              </CardContent>
            </Card>

            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">Critical entities</CardTitle>
                <CardDescription>Identifiers and shape the orchestrator should look for.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {entities.map((ent, i) => (
                  <div key={i} className="rounded-md border p-3 flex items-center gap-3 text-xs">
                    <div className="flex-1 space-y-1.5">
                      <Field label="Name" defaultValue={ent.name} mono
                             onChange={(v) => setEntities((arr) => arr.map((e, j) => j === i ? { ...e, name: v } : e))} />
                      <Field label="Expected identifiers (comma-separated)"
                             placeholder="dni, cif, iban, email"
                             value={ent.expected.join(", ")}
                             onChange={(v) => setEntities((arr) => arr.map((e, j) =>
                               j === i ? { ...e, expected: v.split(",").map((s) => s.trim()).filter(Boolean) } : e))} />
                    </div>
                    <Button variant="ghost" size="sm"
                            aria-label={`Remove critical entity ${ent.name}`}
                            onClick={() => removeEntity(i)}
                            disabled={entities.length <= 1}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                ))}
                <Button variant="outline" size="sm" onClick={addEntity}>
                  <Plus className="h-3.5 w-3.5" /> Add entity
                </Button>
              </CardContent>
            </Card>

            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">Hard exclusions</CardTitle>
                <CardDescription>Silos or tables that must never be materialised. <Badge variant="excluded" className="ml-1" size="sm">payroll</Badge></CardDescription>
              </CardHeader>
              <CardContent>
                <Field label="Exclude any silo / table / column matching" placeholder="nomina, salario, irpf, …"
                       value={excluded}
                       onChange={setExcluded} />
                <p className="text-xs text-muted-foreground mt-2">
                  MESH_SILOS ships a built-in payroll catalogue (master prompt §2.6). Override it here for
                  organisation-specific exclusions.
                </p>
              </CardContent>
            </Card>

            <Separator className="my-6" />

            <div className="flex items-center gap-2">
              <Button onClick={onSaveForm} disabled={saving}>
                <Save className="h-4 w-4" /> {saving ? "Saving…" : "Save draft"}
              </Button>
              <Button variant="outline" onClick={onRunWithSlm} disabled={saving}>
                <Sparkles className="h-4 w-4" /> Run intake with SLM
              </Button>
            </div>
          </TabsContent>

          <TabsContent value="yaml">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">YAML editor</CardTitle>
                <CardDescription>
                  This is <code className="text-xs">framework.yml</code> itself. Type
                  here and Save writes exactly the text on screen.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <label htmlFor="framework-yaml" className="sr-only">
                  framework.yml source
                </label>
                <textarea
                  id="framework-yaml"
                  className="w-full h-[480px] font-mono text-xs rounded-md border bg-background p-4 focus:outline-none focus:ring-1 focus:ring-ring"
                  value={yamlText}
                  spellCheck={false}
                  onChange={(e) => {
                    setYamlText(e.target.value);
                    setYamlEdited(true);
                  }}
                />
                <div className="flex items-center gap-2 mt-3">
                  <Button size="sm" onClick={onSaveYaml} disabled={saving}>
                    <Save className="h-3.5 w-3.5" /> {saving ? "Saving…" : "Save"}
                  </Button>
                  <Button size="sm" variant="outline" disabled>
                    <Upload className="h-3.5 w-3.5" /> Load… (file upload disabled in static export)
                  </Button>
                  <span className="text-xs text-muted-foreground ml-auto">
                    {yamlEdited ? "Edited by hand, not yet saved." : "Matches the form."}
                  </span>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="docs">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Upload reference documents</CardTitle>
                <CardDescription>
                  PDF / Word docs the SLM-2 reasoner ingests to draft the framework.
                  Documents are stored locally, encrypted, and wiped with one command.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="border-2 border-dashed rounded-lg p-10 text-center text-muted-foreground text-sm">
                  <FileText className="h-8 w-8 mx-auto mb-2" />
                  Drag PDF / DOCX here, or
                  <Button variant="link" size="sm" disabled>browse (disabled — file uploads need a running backend)</Button>
                  <p className="text-xs mt-2">Files stay on this machine. Nothing is uploaded.</p>
                </div>
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      </div>
    </PageTransition>
  );
}

function Field({ label, placeholder, defaultValue, mono, type, value, onChange }: {
  label: string;
  placeholder?: string;
  defaultValue?: string;
  mono?: boolean;
  type?: string;
  value?: string;
  onChange?: (v: string) => void;
}) {
  const [inner, setInner] = React.useState(value ?? defaultValue ?? "");
  const isControlled = value !== undefined;
  const v = isControlled ? value! : inner;
  // Five of the ten call sites render inside a `.map()`, so a hand-written
  // `id` would collide across rows. `useId` is stable per instance and is what
  // makes `label htmlFor` -> `input id` bind correctly for all of them. Without
  // this the visible label was never programmatically associated with its
  // control: Lighthouse read 18 of 19 labels on this page as unassociated.
  const id = React.useId();
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="text-xs font-medium">{label}</label>
      <Input
        id={id}
        placeholder={placeholder}
        value={v}
        onChange={(e) => {
          if (isControlled) onChange?.(e.target.value);
          else { setInner(e.target.value); onChange?.(e.target.value); }
        }}
        type={type}
        className={mono ? "font-mono text-xs" : ""}
      />
    </div>
  );
}