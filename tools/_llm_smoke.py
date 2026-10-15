"""Real-model smoke check: load the GGUF and run the production prompt.

Run with the venv that has llama-cpp-python:
    .venv-llm\\Scripts\\python.exe tools/_llm_smoke.py
"""
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from mesh_silos.slm.reasoner import SemanticReasoner  # noqa: E402


def col(silo, column, header, ctype, samples):
    return {"silo": silo, "asset": "t", "column": column,
            "header": header, "ctype": ctype, "samples": samples}


CASES = [
    ("MATCH expected", "bank_a", "dni", "dni", "nif_es",
     ("12345678A", "23456789B", "34567890C")),
    ("MATCH expected", "crm", "nif", "nif", "nif_es",
     ("12345678A", "23456789B", "34567890C")),
    ("NO expected", "bank_a", "importe_mensual", "importe mensual",
     "decimal", ("1200.50", "980.00", "1500.25")),
    ("NO expected", "erp", "fecha_cierre", "fecha de cierre",
     "date", ("2024-01-31", "2024-02-29", "2024-03-31")),
    ("UNCERTAIN-ish", "bank_a", "email", "correo", "email",
     ("ana@example.es", "luis@example.es", "marta@example.es")),
    ("NO expected", "hr", "departamento", "departamento",
     "name", ("Ventas", "Finanzas", "Legal")),
]


def main() -> int:
    model = (REPO / "models" / "EuroLLM-1.7B-Instruct.Q4_K_M.gguf")
    r = SemanticReasoner(model_path=str(model))
    diag = r.diagnostics()
    print("diagnostics:", diag)
    if not diag["ready"]:
        print("NOT READY:", r.diagnostics_report())
        return 1

    t0 = time.time()
    ok = 0
    for label, silo, column, header, ctype, samples in CASES:
        t1 = time.time()
        v = r.reason(col(silo, column, header, ctype, samples),
                     col("other", "col_b", "col b", ctype, samples))
        dt = time.time() - t1
        print(f"\n[{label}] {column} ({ctype})")
        print(f"  verdict={v.verdict} conf={v.confidence:.2f} "
              f"elapsed={dt:.1f}s cache={v.extras.get('cache')}")
        print(f"  rationale={v.rationale[:160]}")
        print(f"  raw={v.raw_output[:220]!r}")
        ok += 1
    print(f"\n--- {ok} inferences in {time.time()-t0:.1f}s ---")
    print("cache stats:", r.cache_stats())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())