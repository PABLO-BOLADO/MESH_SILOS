"""The API secret must announce itself when it is not pinned.

``mesh_silos.backend.auth._secret()`` reads ``$MESH_API_SECRET`` and, when it is
unset, mints a random secret for the lifetime of the process. That is
fine for a quick local run and wrong for anything that outlives it: every
token dies on the next restart, and a second worker process rejects the
first worker's tokens.

``/healthz/deep`` reports the condition as ``checks.auth.secret_pinned``,
but an operator who never polls that endpoint would otherwise learn of it
only when their sessions start dying. So the first resolution logs a
single warning, with the remediation.

These tests drive a **real interpreter** on purpose. The warning is
emitted from an ``lru_cache``d function — once per process — and a
same-process test would have to clear that cache and then restore it,
which risks handing a reloaded random secret to a later test in the same
run. A subprocess observes the once-per-process behaviour honestly and
cannot leak into the rest of the suite.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: Resolve the secret without issuing a token: enough to reach the branch.
_RESOLVE = "import mesh_silos.backend.auth as a\nprint(a._secret().hex()[:8])\n"
#: Resolve it several times, to prove the warning is not per call.
_RESOLVE_THRICE = "import mesh_silos.backend.auth as a\nfor _ in range(3):\n    a._secret()\n"

_MARKER = "MESH_API_SECRET is unset"


def _run(snippet: str, *, secret: str | None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO)
    env.pop("MESH_API_SECRET", None)  # ignore whatever the suite pinned
    if secret is not None:
        env["MESH_API_SECRET"] = secret
    return subprocess.run(
        [sys.executable, "-c", snippet],
        capture_output=True,
        text=True,
        cwd=str(REPO),
        env=env,
        timeout=60,
    )


class TestUnpinnedSecretIsAnnounced(unittest.TestCase):

    def test_unpinned_secret_logs_a_warning(self):
        proc = _run(_RESOLVE, secret=None)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        self.assertIn(_MARKER, proc.stderr)

    def test_pinned_secret_stays_silent(self):
        proc = _run(_RESOLVE, secret="pinned-secret-for-test")  # allowlist-secret: test value, pins the warning off
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        self.assertNotIn(_MARKER, proc.stderr)

    def test_warning_is_emitted_once_per_process(self):
        proc = _run(_RESOLVE_THRICE, secret=None)
        self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
        self.assertEqual(
            proc.stderr.count(_MARKER), 1,
            msg="an lru_cache'd resolver must warn once, not on every call",
        )

    def test_two_unpinned_processes_mint_different_secrets(self):
        """Sanity: the warning describes a real hazard, not a cosmetic one.

        If both processes produced the same secret the message would be
        wrong — a random per-process secret is precisely what makes it
        worth warning about.
        """
        a = _run(_RESOLVE, secret=None)
        b = _run(_RESOLVE, secret=None)
        self.assertEqual(a.returncode, 0, a.stderr[-400:])
        self.assertEqual(b.returncode, 0, b.stderr[-400:])
        self.assertNotEqual(a.stdout.strip(), b.stdout.strip())


if __name__ == "__main__":
    unittest.main()
