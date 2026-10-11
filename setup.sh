#!/usr/bin/env bash
# silos — POSIX bootstrap.
#
# Usage: from the repo root, run ``./setup.sh``.
#
# Steps:
#   1. Locate Python 3.11+ on PATH (or use uv).
#   2. Create a venv under .venv/.
#   3. Install pyarrow + pyyaml.
#   4. Run ``make verify`` to prove the install is solid.

set -euo pipefail

cd "$(dirname "$0")"

PY_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PY_BIN" >/dev/null 2>&1; then
    PY_BIN="python"
fi

if ! "$PY_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "[setup] ERROR: Python 3.11+ required; found $("$PY_BIN" --version 2>&1)."
    exit 1
fi

echo "[setup] Using Python: $("$PY_BIN" --version 2>&1)"

if [ ! -x ".venv/bin/python" ]; then
    echo "[setup] Creating virtualenv under .venv/"
    "$PY_BIN" -m venv .venv
fi

# shellcheck source=/dev/null
source .venv/bin/activate

echo "[setup] Installing pyarrow + pyyaml..."
pip install --upgrade pip >/dev/null
pip install pyarrow pyyaml

if command -v make >/dev/null 2>&1; then
    echo "[setup] Running make verify..."
    make verify
else
    echo "[setup] NOTE: GNU make not on PATH; running steps manually."
    python scripts/run_tests.py
    python -m silos_mesh check-air-gap
    python -m silos_mesh verify --out-dir out
fi

echo "[setup] Done. Outputs are under ./out/"