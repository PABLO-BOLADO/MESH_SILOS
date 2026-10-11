#!/usr/bin/env bash
# silos - SBOM generator (CycloneDX-lite, JSON).
#
# Emits a deterministic JSON listing every direct runtime dependency
# declared in ``pyproject.toml``, with the resolved version from the
# importable top-level package. We don't use ``cyclonedx-py`` yet to
# keep the dependency tree minimal - Sprint 2 can swap it in.
#
# Usage:  ./tools/gen_sbom.sh > sbom.json
#         PY=path/to/venv/python ./tools/gen_sbom.sh > sbom.json

set -euo pipefail

cd "$(dirname "$0")/.."

PY=${PY:-python}

"$PY" - <<'PY'
import importlib
import json
import re
import sys
from datetime import datetime, timezone

from silos_mesh import __version__

# Direct runtime dependencies - mirrors [project.dependencies] in
# pyproject.toml. The ``module`` is the importable name; ``name`` is
# what we publish.
RUNTIME_DEPS = [
    {"name": "pyarrow", "module": "pyarrow"},
    {"name": "PyYAML", "module": "yaml"},
    {"name": "SQLAlchemy", "module": "sqlalchemy"},
]

# Optional extras - reported with ``optional: true`` and only included
# if the package is importable.
OPTIONAL_DEPS = [
    {"name": "snowflake-connector-python", "module": "snowflake.connector"},
    {"name": "google-cloud-bigquery", "module": "google.cloud.bigquery"},
    {"name": "databricks-sql-connector", "module": "databricks.sql"},
    {"name": "fastapi", "module": "fastapi"},
    {"name": "uvicorn", "module": "uvicorn"},
    {"name": "cryptography", "module": "cryptography"},
]

components = []
for dep in RUNTIME_DEPS:
    try:
        m = importlib.import_module(dep["module"])
        components.append({
            "type": "library",
            "name": dep["name"],
            "version": getattr(m, "__version__", "unknown"),
        })
    except Exception as e:  # pragma: no cover - SBOM is best-effort
        components.append({
            "type": "library",
            "name": dep["name"],
            "error": str(e),
        })

for dep in OPTIONAL_DEPS:
    try:
        m = importlib.import_module(dep["module"])
        components.append({
            "type": "library",
            "name": dep["name"],
            "version": getattr(m, "__version__", "unknown"),
            "optional": True,
        })
    except ImportError:
        # Optional dep missing - record presence but mark as optional & absent.
        components.append({
            "type": "library",
            "name": dep["name"],
            "optional": True,
            "present": False,
        })

sbom = {
    "bomFormat": "CycloneDX",
    "specVersion": "1.5",
    "version": 1,
    "metadata": {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "tools": [{"name": "silos-gen-sbom", "version": __version__}],
        "component": {
            "type": "application",
            "name": "silos",
            "version": __version__,
            "licence": "EUPL-1.2",
        },
    },
    "components": components,
}

json.dump(sbom, sys.stdout, indent=2, sort_keys=True)
sys.stdout.write("\n")
PY