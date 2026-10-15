"""Direct probe of the SemanticWorker — confirm the pipeline yields evidence."""

import os
import sys
import time

os.environ.pop("MESH_LLM_DISABLED", None)
sys.path.insert(0, ".")
from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import PII, CType, DistSignature
from mesh_silos.matching.workers.base import ColumnMeta
from mesh_silos.matching.workers.semantic_worker import SemanticWorker


def meta(silo, asset, col, ctype=CType.NAME, samples=("Ana",)):
    return ColumnMeta(
        asset=SiloAsset(silo=silo, name=asset, kind="table", columns=(col,), location="mem", row_count=10),
        column=col,
        header=col,
        signature=DistSignature(
            n=1, n_null=0, n_uniq_estimate=1, lang=None, pii=PII.NONE, ctype=ctype, sample_values=samples
        ),
    )


w = SemanticWorker()
print(f"reasoner: {type(w._reasoner).__name__}, max_calls={w._max_calls}")
print(f"reasoner health: {w._reasoner.health()}")
print(f"reasoner model_path: {w._reasoner.model_path}")
print(f"reasoner cache_size: {w._reasoner._cache_size}")

left = meta("banco_es", "clientes", "dni", CType.NAME, ("12345678A",))
right = meta("polizas", "polizas", "nif_titular", CType.NAME, ("12.345.678-A",))
print(f"\ncalling evidence() for {left.column}<->{right.column}...")
t0 = time.time()
evs = list(w.evidence(left, right))
dt = time.time() - t0
print(f"got {len(evs)} evidence in {dt:.2f}s")
for e in evs:
    print(f"  type={e.evidence_type} score={e.score:.2f} extras={e.extras}")
