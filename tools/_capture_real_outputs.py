"""Capture real outputs from the European model on representative pairs.

Records the raw text the model emits so we can (1) design a parser
that handles the actual style and (2) build a regression test suite.
"""

import json
import os
import sys
import time
from pathlib import Path

# Don't disable — we WANT to see the model's real behaviour.
os.environ.pop("SILOS_LLM_DISABLED", None)
from silos_mesh.slm.reasoner import SemanticReasoner

PROBE_PAIRS = [
    # (left, right, expected_verdict)
    (
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "dni",
            "header": "dni",
            "ctype": "nif_es",
            "samples": ("12345678A", "23456789B"),
        },
        {
            "silo": "polizas",
            "asset": "polizas",
            "column": "nif_titular",
            "header": "nif_titular",
            "ctype": "nif_es",
            "samples": ("12.345.678-A", "23.456.789-B"),
        },
        "MATCH",
    ),
    (
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "iban",
            "header": "iban",
            "ctype": "iban_es",
            "samples": ("ES7621000418401234560123",),
        },
        {
            "silo": "polizas",
            "asset": "polizas",
            "column": "prima_anual_eur",
            "header": "prima_anual_eur",
            "ctype": "money_eur",
            "samples": ("1500.00", "2300.00"),
        },
        "NO",
    ),
    (
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "email",
            "header": "email",
            "ctype": "email",
            "samples": ("ana@example.com", "bruno@example.com"),
        },
        {
            "silo": "asegurados",
            "asset": "asegurados",
            "column": "correo",
            "header": "correo",
            "ctype": "email",
            "samples": ("ana@example.com", "bruno@example.com"),
        },
        "MATCH",
    ),
    (
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "nombre",
            "header": "nombre",
            "ctype": "name",
            "samples": ("Ana García", "Bruno López"),
        },
        {
            "silo": "banco_pt",
            "asset": "clientes_pt",
            "column": "nome",
            "header": "nome",
            "ctype": "name",
            "samples": ("Ana Garcia", "Bruno Lopes"),
        },
        "MATCH",
    ),
    (
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "fecha_alta",
            "header": "fecha_alta",
            "ctype": "date_iso",
            "samples": ("2024-01-15", "2024-02-20"),
        },
        {
            "silo": "polizas",
            "asset": "polizas",
            "column": "fecha_emision",
            "header": "fecha_emision",
            "ctype": "date_iso",
            "samples": ("15/01/2024", "20/02/2024"),
        },
        "MATCH",
    ),
    (
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "telefono",
            "header": "telefono",
            "ctype": "phone_es",
            "samples": ("+34612345678", "+34623456789"),
        },
        {
            "silo": "asegurados",
            "asset": "asegurados",
            "column": "movil",
            "header": "movil",
            "ctype": "phone_es",
            "samples": ("612345678", "623456789"),
        },
        "MATCH",
    ),
    (
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "salario",
            "header": "salario_bruto_anual",
            "ctype": "money_eur",
            "samples": ("45000.00",),
        },
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "direccion",
            "header": "direccion",
            "ctype": "address",
            "samples": ("Calle Mayor 1, Madrid",),
        },
        "NO",
    ),
    (
        {
            "silo": "asegurados",
            "asset": "asegurados",
            "column": "nif",
            "header": "nif",
            "ctype": "nif_es",
            "samples": ("12345678A",),
        },
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "dni",
            "header": "dni",
            "ctype": "nif_es",
            "samples": ("12345678A",),
        },
        "MATCH",
    ),
    (
        {
            "silo": "salud_publica",
            "asset": "pacientes",
            "column": "cip",
            "header": "cip",
            "ctype": "sip_es",
            "samples": ("SIP-A12345678",),
        },
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "dni",
            "header": "dni",
            "ctype": "nif_es",
            "samples": ("12345678A",),
        },
        "NO",
    ),
    (
        {
            "silo": "banco_es",
            "asset": "clientes",
            "column": "id_cliente",
            "header": "id_cliente",
            "ctype": "id_int",
            "samples": ("1001", "1002"),
        },
        {
            "silo": "banco_pt",
            "asset": "clientes_pt",
            "column": "id_cliente",
            "header": "id_cliente",
            "ctype": "id_int",
            "samples": ("1001", "1002"),
        },
        "UNCERTAIN",
    ),
]
from os import path as _path  # noqa: E402 — after the env mutations

if not _path.exists("models/EuroLLM-1.7B-Instruct.Q4_K_M.gguf"):
    print("model missing", file=sys.stderr)
    raise SystemExit(2)

r = SemanticReasoner(model_path="models/EuroLLM-1.7B-Instruct.Q4_K_M.gguf", n_ctx=2048, n_threads=4)
r._ensure_loaded()
print("model loaded\n", file=sys.stderr)

results = []
for left, right, expected in PROBE_PAIRS:
    t0 = time.time()
    v = r.reason(left, right)
    dt = time.time() - t0
    results.append(
        {
            "left": {"silo": left["silo"], "col": left["column"], "ctype": left["ctype"]},
            "right": {"silo": right["silo"], "col": right["column"], "ctype": right["ctype"]},
            "expected": expected,
            "got_verdict": v.verdict,
            "confidence": round(v.confidence, 2),
            "elapsed_s": round(dt, 2),
            "rationale": v.rationale[:120],
            "raw_output": v.raw_output[:600],
        }
    )

out_path = Path("out/bench/real_model_outputs.json")
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"wrote {out_path}", file=sys.stderr)
print(f"\n{'=' * 70}")
for i, r in enumerate(results, 1):
    print(
        f"\n[{i}/{len(results)}] expected={r['expected']} got={r['got_verdict']} ({r['confidence']}) {r['elapsed_s']}s"
    )
    print(f"  L: {r['left']['silo']}.{r['left']['col']}  ({r['left']['ctype']})")
    print(f"  R: {r['right']['silo']}.{r['right']['col']}  ({r['right']['ctype']})")
    print(f"  rationale: {r['rationale']}")
    print(f"  RAW: {r['raw_output'][:400]}")

correct = sum(
    1
    for r in results
    if (r["got_verdict"] == r["expected"])
    or (r["expected"] == "UNCERTAIN" and r["got_verdict"] in ("MATCH", "NO", "UNCERTAIN"))
)
print(
    f"\n{'=' * 70}\nAccuracy (incl. UNCERTAIN-as-correct): {correct}/{len(results)} = {correct * 100 // len(results)}%"
)
