"use client";

import * as React from "react";
import { Topbar } from "@/components/topbar";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { Badge } from "@/components/ui/badge";
import { Sparkles, FileText, Save, Upload } from "lucide-react";

export default function IntakePage() {
  const [tab, setTab] = React.useState("form");
  return (
    <>
      <Topbar
        title="Knowledge Framework intake"
        subtitle="Capture the company's structure so the orchestrator knows what to look for."
        status={{ label: "draft", tone: "candidate" }}
      />
      <div className="flex-1 p-6 space-y-6">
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
                <Field label="Company name" placeholder="e.g. PABLO-BOLADO Holdings" />
                <Field label="Sectors (comma-separated)" placeholder="commercial-banking, insurance" />
                <Field label="Markets (comma-separated)" placeholder="ES, PT, FR" />
                <Field label="Headcount" placeholder="1200" type="number" />
              </CardContent>
            </Card>

            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">Business processes</CardTitle>
                <CardDescription>The workflow steps the orchestrator should expect to find in the data.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {["alta_cliente", "apertura_cuenta", "operacion_treasury"].map((id, i) => (
                  <div key={id} className="rounded-md border p-3 grid grid-cols-1 md:grid-cols-3 gap-2 text-xs">
                    <Field label="Process id" defaultValue={id} mono />
                    <Field label="Departments" placeholder="sales, compliance" />
                    <Field label="Silos involved" placeholder="crm, core_banking" />
                  </div>
                ))}
                <Button variant="outline" size="sm">+ Add process</Button>
              </CardContent>
            </Card>

            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">Critical entities</CardTitle>
                <CardDescription>Identifiers and shape the orchestrator should look for.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <EntityForm name="cliente" expected={["dni", "cif", "iban", "email"]} />
                <EntityForm name="cuenta" expected={["iban", "swift_bic"]} />
                <Button variant="outline" size="sm">+ Add entity</Button>
              </CardContent>
            </Card>

            <Card className="mt-6">
              <CardHeader>
                <CardTitle className="text-base">Hard exclusions</CardTitle>
                <CardDescription>Silos or tables that must never be materialised. <Badge variant="excluded" className="text-[9px] ml-1">payroll</Badge></CardDescription>
              </CardHeader>
              <CardContent>
                <Field label="Exclude any silo / table / column matching" placeholder="nomina, salario, irpf, …" />
                <p className="text-xs text-muted-foreground mt-2">
                  SILOS ships a built-in payroll catalogue (master prompt §2.6). Override it here for
                  organisation-specific exclusions.
                </p>
              </CardContent>
            </Card>

            <Separator className="my-6" />

            <div className="flex items-center gap-2">
              <Button><Save className="h-4 w-4" /> Save draft</Button>
              <Button variant="outline"><Sparkles className="h-4 w-4" /> Run intake with SLM</Button>
            </div>
          </TabsContent>

          <TabsContent value="yaml">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">YAML editor</CardTitle>
                <CardDescription>Direct edit of <code className="text-xs">framework.yml</code>. The form view is a wrapper around this.</CardDescription>
              </CardHeader>
              <CardContent>
                <textarea
                  className="w-full h-[480px] font-mono text-xs rounded-md border bg-background p-4 focus:outline-none focus:ring-1 focus:ring-ring"
                  defaultValue={`empresa:
  nombre: ""
  sectores: []
  mercados: []
  empleados: 0

procesos_negocio: []

jerarquias:
  cliente: "cliente > cuenta > contrato > movimiento"

entidades_criticas:
  cliente:
    identificadores_esperados: [dni, cif, iban, email]
    forma_legal: "SL|SA|S.L.|Sociedad Limitada|…"

categorias_especiales:
  - tipo: "RGPD-Art-9"
    descripcion: "Datos especialmente protegidos"
    tratamiento: "excluir"

exclusiones_explicitas:
  - "nominas"
  - "salud_laboral"
`}
                />
                <div className="flex items-center gap-2 mt-3">
                  <Button size="sm"><Save className="h-3.5 w-3.5" /> Save</Button>
                  <Button size="sm" variant="outline"><Upload className="h-3.5 w-3.5" /> Load…</Button>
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
                  <Button variant="link" size="sm">browse</Button>
                  <p className="text-xs mt-2">Files stay on this machine. Nothing is uploaded.</p>
                </div>
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      </div>
    </>
  );
}

function Field({ label, placeholder, defaultValue, mono, type }: { label: string; placeholder?: string; defaultValue?: string; mono?: boolean; type?: string }) {
  return (
    <div className="space-y-1.5">
      <label className="text-xs font-medium">{label}</label>
      <Input placeholder={placeholder} defaultValue={defaultValue} type={type} className={mono ? "font-mono text-xs" : ""} />
    </div>
  );
}

function EntityForm({ name, expected }: { name: string; expected: string[] }) {
  return (
    <div className="rounded-md border p-3 space-y-2 text-xs">
      <div className="flex items-center gap-2">
        <Badge variant="default" className="text-[10px]">{name}</Badge>
        <span className="text-muted-foreground">expected identifiers</span>
      </div>
      <div className="flex flex-wrap gap-1">
        {expected.map((e) => <code key={e} className="text-[10px] px-1.5 py-0.5 rounded bg-muted font-mono">{e}</code>)}
      </div>
    </div>
  );
}