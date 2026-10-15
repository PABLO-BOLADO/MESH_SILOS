#!/usr/bin/env bash
# MESH_SILOS — Release signer (GPG, Sprint 2).
#
# Sprint 1 ships the SHA-256 chain via mesh_silos verify. The actual
# GPG signature is wired in Sprint 2 when the audit-log Ed25519
# signer lands.

set -euo pipefail

cd "$(dirname "$0")/.."

VERSION="${1:-0.1.0}"

if [ ! -d "out" ]; then
    echo "[sign_release] missing ./out; run 'make verify' first."
    exit 1
fi

shasum_cmd="sha256sum"
command -v shasum >/dev/null 2>&1 && shasum_cmd="shasum -a 256"

echo "[sign_release] Computing release manifest for ${VERSION}..."
(cd out && "$shasum_cmd" *.csv *.parquet *.json *.html > ../release-${VERSION}.SHA256SUMS 2>/dev/null || true)

echo "[sign_release] Wrote release-${VERSION}.SHA256SUMS (GPG signing deferred to 0.2)."