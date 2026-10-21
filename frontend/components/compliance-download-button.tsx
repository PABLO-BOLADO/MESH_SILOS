"use client";

import * as React from "react";
import { FileDown } from "lucide-react";
import { Button } from "@/components/ui/button";
import { toast } from "sonner";
import { downloadComplianceDoc } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

export function ComplianceDownloadButton({ kind, label }: { kind: "dpia" | "dpa"; label: string }) {
  const { t } = useI18n();
  const [busy, setBusy] = React.useState(false);
  return (
    <Button
      variant="outline" size="sm" disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          await downloadComplianceDoc(kind);
          toast.success(`Downloaded ${label}`);
        } catch (e) {
          toast.error(t("app.components.downloadFailed"), {
            description: e instanceof Error ? e.message : String(e),
          });
        } finally {
          setBusy(false);
        }
      }}
    >
      <FileDown className="h-3.5 w-3.5" /> {busy ? "…" : label}
    </Button>
  );
}