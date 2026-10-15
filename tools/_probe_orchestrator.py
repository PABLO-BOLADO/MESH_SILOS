"""Probe the full orchestrator with the LLM enabled."""

import os
import sys
import tempfile

os.environ.pop("MESH_LLM_DISABLED", None)
sys.path.insert(0, ".")

# Use a temp project dir like the bench does.
import shutil
from pathlib import Path

project_root = Path(tempfile.mkdtemp(prefix="probe-orch-"))
(project_root / "mesh_silos.json").write_text('{"silos": []}', encoding="utf-8")

# Use absolute model path so cwd doesn't matter.
import os as _os

_os.environ["MESH_LLM_MODEL_PATH"] = str(
    Path(__file__).resolve().parent.parent / "models" / "EuroLLM-1.7B-Instruct.Q4_K_M.gguf"
)
_os.environ["MESH_LLM_MAX_CALLS"] = "4"

import mesh_silos.connectors.csv_connector  # noqa: F401
import mesh_silos.connectors.json_connector  # noqa: F401
import mesh_silos.connectors.parquet_connector  # noqa: F401

# Import connectors so they register their schemes.
import mesh_silos.connectors.sqlite_connector  # noqa: F401
import mesh_silos.connectors.xlsx_connector  # noqa: F401
from mesh_silos.connectors import open_silo
from mesh_silos.connectors.base import SiloAsset
from mesh_silos.matching.orchestrator import DEFAULT_WORKERS, OrchestratorConfig, weave
from tests.fixtures.synthetic_bank.build_fixture import build as build_bank

fx_dir = Path(tempfile.mkdtemp(prefix="probe-fx-"))
build_bank(fx_dir)

cfg = OrchestratorConfig(
    workers=tuple(w() if w.__name__ != "SemanticWorker" else w(max_calls_per_run=4) for w in DEFAULT_WORKERS),
)

# Register a couple of silos
for s in [
    ("polizas", "csv", "polizas.csv"),
    ("banco_es", "sqlite", "banco_es.sqlite"),
    ("asegurados", "json", "asegurados.json"),
]:
    if (fx_dir / s[2]).exists():
        # We don't have a multi_vertical fixture — skip individual ones.
        pass

print("no multi_vertical fixture — instead, run real fixtures from out/fixtures_mv")
fx_dir2 = Path("out/fixtures_mv").resolve()
project_root2 = Path(tempfile.mkdtemp(prefix="probe-orch2-"))
(project_root2 / "mesh_silos.json").write_text('{"silos": []}', encoding="utf-8")
import json

for s in json.loads((fx_dir2 / "fixture.json").read_text())["silos"]:
    uri = f"{s['format']}:{fx_dir2 / s['path']}"
    asset = open_silo(uri, s["name"])
    print(f"  registered {s['name']}")

# Add silos to project.
from mesh_silos.cli import _register_silo_via_api  # type: ignore

print("Running weave...")
graph = weave(cfg, on_progress=lambda m: print(f"  >> {m}"))

# Check semantic evidence count.
n_sem = 0
total = 0
for pair in graph.all_pairs():
    total += 1
    for ev in pair.evidence:
        if ev.evidence_type.name == "SEMANTIC":
            n_sem += 1

print(f"\ntotal pairs: {total}")
print(f"SEMANTIC evidence count: {n_sem}")
for pair in graph.all_pairs():
    if pair.evidence:
        sem = [e for e in pair.evidence if e.evidence_type.name == "SEMANTIC"]
        if sem:
            for e in sem[:1]:
                print(
                    f"  {pair.left.silo}.{pair.left.column}<->{pair.right.silo}.{pair.right.column}: "
                    f"verdict={e.extras.get('verdict')} "
                    f"conf={e.extras.get('confidence')}"
                )
            break
