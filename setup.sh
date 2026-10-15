#!/usr/bin/env bash
# MESH_SILOS — POSIX bootstrap.
#
# Usage: from the repo root, run ``./setup.sh``.
#
# Steps:
#   1. Locate Python 3.11+ on PATH (or use uv).
#   2. Create a venv under .venv/.
#   3. Install the product AND every dependency it declares (pip install .).
#   4. Prove it: check-air-gap then verify.
#
# Want no Python and no install at all? Build the standalone folder instead:
#   python tools/build_standalone.py   ->  dist/silos-standalone/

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

# v0.8.56: this used to install only "pyarrow pyyaml", which is not what the
# product needs -- the core requires fastapi/uvicorn/starlette/pydantic,
# cryptography, argon2-cffi, sqlalchemy and openpyxl too. Installing the
# package installs exactly its declared dependencies, by construction.
echo "[setup] Installing the product and its dependencies..."
pip install --upgrade pip >/dev/null
pip install .

echo "[setup] Proving the install (air-gap, then verify)..."
python -m mesh_silos check-air-gap
python -m mesh_silos verify --out-dir out

echo "[setup] Done. Outputs are under ./out/"
echo "[setup] Start the UI:  .venv/bin/python -m mesh_silos"