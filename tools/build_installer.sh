#!/usr/bin/env bash
# MESH_SILOS one-click installer builder (POSIX / macOS / Linux).
# Produces dist/silos — a single-file executable that boots the API
# on 127.0.0.1 and opens the UI in the default browser.
#
# Usage:
#   bash tools/build_installer.sh

set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

echo "[installer] checking prerequisites..."
for cmd in python3 npm pyinstaller; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "[installer] ERROR: $cmd not on PATH"
        exit 1
    fi
done

echo "[installer] installing Python deps..."
python3 -m pip install --upgrade pip
python3 -m pip install -e ".[all]" pyinstaller

echo "[installer] building Next.js frontend..."
(cd frontend && npm ci --no-audit --no-fund && npm run build)

echo "[installer] running PyInstaller..."
pyinstaller mesh_silos.spec --clean --noconfirm

echo "[installer] SUCCESS — dist/silos"
echo "[installer] ./dist/silos to launch the UI."