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
import catalogue from "@/lib/i18n/routes/intake.en.json";
import { registerCatalogue } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";
import { toast } from "sonner";

interface Process { id: string; departments: string; silos: string }
interface EntityRow { name: string; expected: string[] }

/**
 * The form starts empty, on purpose.
 *
 * It used to start with a fictional bank's processes and entities — `alta
 * cliente`, `apertura cuenta`, `operacion treasury`, and a `cliente` entity
 * with a DNI and an IBAN — so that an operator who opened the page saw
 * another company's structure in the fields they were about to edit, and a
 * saved draft carried it whether or not anyone wanted it.
 *
 * There is no endpoint to read `framework.yml` back: the API exposes
 * `POST /api/intake/save`, `POST /api/intake/document` and
 * `GET /api/intake/capabilities`, and nothing that returns the document. So
 * the honest form is an empty one, and the screen says so out loud rather
 * than inventing a starting point.
 */
const EMPTY_PROCESS: Process = { id: "", departments: "", silos: "" };
const EMPTY_ENTITY: EntityRow = { name: "", expected: [] };

registerCatalogue("intake", catalogue);

export default function IntakePage() {
  const pathname = usePathname();
  const { t } = useI18n();
  const [tab, setTab] = React.useState("form");
  const [company, setCompany] = React.useState({ name: "", sectors: "", markets: "", headcount: "" });
  const [excluded, setExcluded] = React.useState("");
  const [processes, setProcesses] = React.useState<Process[]>([{ ...EMPTY_PROCESS }]);
  const [entities, setEntities] = React.useState<EntityRow[]>([{ ...EMPTY_ENTITY }]);
  const [saving, setSaving] = React.useState(false);

  const buildYaml = React.useCallback(() => {
    // A row nobody filled in is not written out: the document says what the
    // operator entered, and an empty `id:` line is not an entry.
    const procs = processes
      .filter((p) => p.id.trim() !== "")
      .map((p) => ({
        id: p.id,
        departamentos: p.departments.split(",").map((s) => s.trim()).filter(Boolean),
        silos: p.silos.split(",").map((s) => s.trim()).filter(Boolean),
      }));
    const ents = entities
      .filter((e) => e.name.trim() !== "")
      .map((e) => ({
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
${procs.length > 0 ? procs.map((p) => `  - id: ${p.id}\n    departamentos: [${p.departamentos.map((d) => `"${d}"`).join(", ")}]\n    silos: [${p.silos.map((d) => `"${d}"`).join(", ")}]`).join("\n") : "  []"}

jerarquias: {}

entidades_criticas:
${ents.length > 0 ? ents.map((e) => `  ${e.name}:\n    identificadores_esperados: [${e.identificadores_esperados.join(", ")}]`).join("\n") : "  {}"}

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

  /**
   * Writes the document, and says whether it was written.
   *
   * The boolean matters: the callers used to report a success even when the
   * write had failed, because the failure was swallowed here.
   */
  const saveYaml = React.useCallback(async (text: string): Promise<boolean> => {
    setSaving(true);
    try {
      await saveIntake(text);
      return true;
    } catch (e) {
      toast.error(t("app.intake.toast.saveFailed"), {
        description: e instanceof Error ? e.message : String(e),
      });
      return false;
    } finally {
      setSaving(false);
    }
  }, [t]);

  const onSaveForm = React.useCallback(async () => {
    const saved = await saveYaml(generated);
    if (!saved) return;
    setYamlText(generated);
    setYamlEdited(false);
    setConflict(false);
    toast.success(t("app.intake.toast.saved"), {
      description: t("app.intake.toast.savedDescription"),
    });
  }, [saveYaml, generated, t]);

  const onSaveYaml = React.useCallback(async () => {
    const saved = await saveYaml(yamlText);
    if (!saved) return;
    // It is on disk now, so this is no longer unsaved work. A later form edit
    // may regenerate from here without losing anything.
    setYamlEdited(false);
    setConflict(false);
    toast.success(t("app.intake.toast.saved"), {
      description: t("app.intake.toast.savedDescription"),
    });
  }, [saveYaml, yamlText, t]);

  const addProcess = () => {
    // A blank row, like the first one: a row the operator has not named is
    // not written into the document.
    setProcesses((p) => [...p, { ...EMPTY_PROCESS }]);
    toast.info(t("app.intake.toast.processAdded"));
  };
  const removeProcess = (idx: number) => {
    setProcesses((p) => p.filter((_, i) => i !== idx));
  };
  const addEntity = () => {
    setEntities((e) => [...e, { ...EMPTY_ENTITY }]);
    toast.info(t("app.intake.toast.entityAdded"));
  };
  const removeEntity = (idx: number) => {
    setEntities((e) => e.filter((_, i) => i !== idx));
  };

  return (
    <PageTransition routeKey={pathname}>
      <Topbar
        title={t("app.intake.title")}
        subtitle={t("app.intake.subtitle")}
        status={{ label: t("app.intake.status.draft"), tone: "candidate" }}
      />
      <div className="flex-1 p-6 space-y-6">
        {conflict && (
          <AlertBanner
            tone="attention"
            title={t("app.intake.conflict.title")}
            role="alert"
            action={
              <div className="flex gap-2">
                <Button size="sm" variant="outline" onClick={keepYaml}>
                  {t("app.intake.conflict.keepYaml")}
                </Button>
                <Button size="sm" onClick={useFormInstead}>
                  {t("app.intake.conflict.useForm")}
                </Button>
              </div>
            }
          >
            {t("app.intake.conflict.body")}
          </AlertBanner>
        )}
        <Tabs value={tab} onValueChange={setTab}>
          <TabsList>
            <TabsTrigger value="form">{t("app.intake.tab.form")}</TabsTrigger>
            <TabsTrigger value="yaml">{t("app.intake.tab.yaml")}</TabsTrigger>
            <TabsTrigger value="docs">{t("app.intake.tab.docs")}</TabsTrigger>
          </TabsList>

          <TabsContent value="form">
            {/*
              There is no endpoint that returns `framework.yml`, so this form
              cannot show the document that is already on disk. It starts
              empty and says so, instead of opening with another company's
              structure in the fields.
            */}
            <AlertBanner tone="info" title={t("app.intake.empty.title")}>
              {t("app.intake.empty.before")}{" "}
              <span className="t-mono">framework.yml</span>
              {t("app.intake.empty.after")}
            </AlertBanner>
            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">{t("app.intake.company.title")}</CardTitle>
                <CardDescription>{t("app.intake.company.description")}</CardDescription>
              </CardHeader>
              <CardContent className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <Field lang="en" label={t("app.intake.field.companyName")} placeholder="e.g. PABLO-BOLADO Holdings"
                       value={company.name}
                       onChange={(v) => setCompany((c) => ({ ...c, name: v }))}></Field>
                <Field lang="en" label={t("app.intake.field.sectors")} placeholder="commercial-banking, insurance"
                       value={company.sectors}
                       onChange={(v) => setCompany((c) => ({ ...c, sectors: v }))}></Field>
                <Field label={t("app.intake.field.markets")} placeholder="ES, PT, FR"
                       value={company.markets}
                       onChange={(v) => setCompany((c) => ({ ...c, markets: v }))} />
                <Field label={t("app.intake.field.headcount")} placeholder="1200" type="number"
                       value={company.headcount}
                       onChange={(v) => setCompany((c) => ({ ...c, headcount: v }))} />
              </CardContent>
            </Card>

            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">{t("app.intake.processes.title")}</CardTitle>
                <CardDescription>{t("app.intake.processes.description")}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {processes.map((proc, i) => (
                  <div key={i} className="rounded-md border p-3 grid grid-cols-1 md:grid-cols-4 gap-2 text-xs items-end">
                    <Field label={t("app.intake.field.processId")} defaultValue={proc.id} mono
                           onChange={(v) => setProcesses((arr) => arr.map((p, j) => j === i ? { ...p, id: v } : p))} />
                    <Field lang="en" label={t("app.intake.field.departments")} placeholder="sales, compliance" value={proc.departments}
                           onChange={(v) => setProcesses((arr) => arr.map((p, j) => j === i ? { ...p, departments: v } : p))}></Field>
                    <Field lang="en" label={t("app.intake.field.silos")} placeholder="crm, core_banking" value={proc.silos}
                           onChange={(v) => setProcesses((arr) => arr.map((p, j) => j === i ? { ...p, silos: v } : p))}></Field>
                    <Button variant="ghost" size="sm"
                            aria-label={t("app.intake.process.remove", {
                              id: proc.id || t("app.intake.row", { row: i + 1 }),
                            })}
                            onClick={() => removeProcess(i)}
                            disabled={processes.length <= 1}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                ))}
                <Button variant="outline" size="sm" onClick={addProcess}>
                  <Plus className="h-3.5 w-3.5" /> {t("app.intake.process.add")}
                </Button>
              </CardContent>
            </Card>

            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">{t("app.intake.entities.title")}</CardTitle>
                <CardDescription>{t("app.intake.entities.description")}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {entities.map((ent, i) => (
                  <div key={i} className="rounded-md border p-3 flex items-center gap-3 text-xs">
                    <div className="flex-1 space-y-1.5">
                      <Field label={t("app.intake.field.entityName")} defaultValue={ent.name} mono
                             onChange={(v) => setEntities((arr) => arr.map((e, j) => j === i ? { ...e, name: v } : e))} />
                      <Field lang="en" label={t("app.intake.field.expectedIdentifiers")}
                             placeholder="dni, cif, iban, email"
                             value={ent.expected.join(", ")}
                             onChange={(v) => setEntities((arr) => arr.map((e, j) =>
                               j === i ? { ...e, expected: v.split(",").map((s) => s.trim()).filter(Boolean) } : e))}></Field>
                    </div>
                    <Button variant="ghost" size="sm"
                            aria-label={t("app.intake.entity.remove", {
                              id: ent.name || t("app.intake.row", { row: i + 1 }),
                            })}
                            onClick={() => removeEntity(i)}
                            disabled={entities.length <= 1}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                ))}
                <Button variant="outline" size="sm" onClick={addEntity}>
                  <Plus className="h-3.5 w-3.5" /> {t("app.intake.entity.add")}
                </Button>
              </CardContent>
            </Card>

            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">{t("app.intake.exclusions.title")}</CardTitle>
                <CardDescription>
                  {t("app.intake.exclusions.description")}{" "}
                  <Badge variant="excluded" className="ml-1" size="sm">payroll</Badge>
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Field lang="en" label={t("app.intake.field.excludeMatching")} placeholder="nomina, salario, irpf, …"
                       value={excluded}
                       onChange={setExcluded}></Field>
                <p className="text-xs text-muted-foreground mt-2">
                  {t("app.intake.exclusions.note")}
                </p>
              </CardContent>
            </Card>

            <Separator className="my-6" />

            <div className="flex items-center gap-2">
              <Button onClick={onSaveForm} disabled={saving}>
                <Save className="h-4 w-4" /> {saving ? t("app.intake.saving") : t("app.intake.saveDraft")}
              </Button>
              {/*
                The SLM-1 arbiter is not bundled in this build, so there is
                nothing to run and nothing to queue. The button said "Run
                intake with SLM" and the toast behind it said "SLM-1 arbiter
                queued" while the only thing behind either was a file write.
                The review screen already states this the same way: "Not
                bundled in this build."
              */}
              <Button variant="outline" disabled>
                <Sparkles className="h-4 w-4" /> {t("app.intake.runSlm")}
              </Button>
            </div>
            <p className="t-meta mt-2 text-muted-foreground">
              {t("app.intake.slmNote.before")}{" "}
              <span className="t-mono">framework.yml</span>{" "}
              {t("app.intake.slmNote.after")}
            </p>
          </TabsContent>

          <TabsContent value="yaml">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">{t("app.intake.yaml.title")}</CardTitle>
                <CardDescription>
                  {t("app.intake.yaml.before")} <code className="text-xs">framework.yml</code>{" "}
                  {t("app.intake.yaml.after")}
                </CardDescription>
              </CardHeader>
              <CardContent>
                <label htmlFor="framework-yaml" className="sr-only">
                  {t("app.intake.yaml.sourceLabel")}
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
                    <Save className="h-3.5 w-3.5" /> {saving ? t("app.intake.saving") : t("app.intake.yaml.save")}
                  </Button>
                  <Button size="sm" variant="outline" disabled>
                    <Upload className="h-3.5 w-3.5" /> {t("app.intake.yaml.load")}
                  </Button>
                  <span className="text-xs text-muted-foreground ml-auto">
                    {yamlEdited ? t("app.intake.yaml.edited") : t("app.intake.yaml.matches")}
                  </span>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="docs">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">{t("app.intake.docs.title")}</CardTitle>
                <CardDescription>{t("app.intake.docs.description")}</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="border-2 border-dashed rounded-lg p-10 text-center text-muted-foreground text-sm">
                  <FileText className="h-8 w-8 mx-auto mb-2" />
                  {t("app.intake.docs.drop")}{" "}
                  <Button variant="link" size="sm" disabled>{t("app.intake.docs.browse")}</Button>
                  <p className="text-xs mt-2">{t("app.intake.docs.local")}</p>
                </div>
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      </div>
    </PageTransition>
  );
}

function Field({ label, placeholder, defaultValue, mono, type, value, onChange, lang }: {
  label: string;
  placeholder?: string;
  defaultValue?: string;
  mono?: boolean;
  type?: string;
  value?: string;
  onChange?: (v: string) => void;
  /**
   * The language of the example this field shows.
   *
   * The placeholders are example values, not prose: a company name, a list
   * of sector codes, a list of column patterns the backend matches. They are
   * shown as they are and declared, so a screen reader does not pronounce
   * them with the wrong voice.
   */
  lang?: string;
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
      <div lang={lang}>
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
    </div>
  );
}