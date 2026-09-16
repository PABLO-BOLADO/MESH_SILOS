#!/usr/bin/env bash
# silomap — Air-gap CI guard.
#
# This script asserts the interpreter refuses outbound sockets.
# Used by ``make air-gap`` and from GitHub Actions.

set -euo pipefail

cd "$(dirname "$0")/.."

python - <<'PY'
import os
os.environ.setdefault("SILOMAP_ALLOW_NETWORK", "1")  # tests are allowed

from silomap.security.air_gap import probe
report = probe()
assert report.ok, f"air-gap guard failed: {report.detail}"
print("[check_air_gap] OK — outbound sockets refused.")
PY