#!/usr/bin/env bash
# MESH_SILOS — Air-gap CI guard.
#
# This script asserts the interpreter refuses outbound sockets.
# Used by ``make air-gap`` and from GitHub Actions.

set -euo pipefail

cd "$(dirname "$0")/.."

python - <<'PY'
import os

  # v0.8.18: this used to set a differently-spelled variant of the hatch
  # with the comment "tests are allowed". That is the spelling the
  # *retired* CLI guard read;
# the canonical guard never saw it, so the line was a no-op that read as
# an opt-out. It is now an explicit assertion instead, because this is
# the check: if the hatch is open the guard is not installed, the probe
# would report blocked=False, and the assertion below would pass while
# proving nothing.
assert "MESH_ALLOW_NETWORK" not in os.environ, (
    "MESH_ALLOW_NETWORK is set — the air-gap guard is disabled, so this "
    "check would pass without testing anything. Unset it and re-run."
)

from mesh_silos.security.air_gap import probe
report = probe()
assert report.guard_installed, "the canonical air-gap guard was not installed"
assert report.escape_hatch is None, f"an escape hatch is open: {report.escape_hatch}"
assert report.ok, f"air-gap guard failed: {report.detail}"
print("[check_air_gap] OK — outbound sockets refused.")
PY