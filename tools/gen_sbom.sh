#!/usr/bin/env bash
# silomap — SBOM generator (CycloneDX-lite, JSON).
#
# Sprint 2 will swap this for an officially supported tool (e.g.
# ``cyclonedx-py``). For now we emit a deterministic JSON listing
# every importable top-level package we depend on at runtime.
#
# Usage: ./tools/gen_sbom.sh > sbom.json

set -euo pipefail

cd "$(dirname "$0")/.."

python - <<'PY'
import json
import importlib
import sys

from silomap import __version__

runtime_deps = ("pyarrow", "yaml", "PyYAML")

deps = []
for name in runtime_deps:
    try:
        m = importlib.import_module(name)
        version = getattr(m, "__version__", "unknown")
        deps.append({"name": name, "version": version})
    except Exception as e:
        deps.append({"name": name, "error": str(e)})

sbom = {
    "bomFormat": "CycloneDX",
    "specVersion": "1.5",
    "version": 1,
    "metadata": {
        "timestamp": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "tools": [{"name": "silomap-gen-sbom", "version": __version__}],
        "component": {
            "type": "application",
            "name": "silomap",
            "version": __version__,
            "licence": "EUPL-1.2",
        },
    },
    "components": [{"type": "library", **d} for d in deps],
}

json.dump(sbom, sys.stdout, indent=2, sort_keys=True)
sys.stdout.write("\n")
PY