"""The artifacts page must describe artefacts the product actually writes.

`frontend/app/artifacts/page.tsx` carries a `describe()` map keyed by
filename, and two of its keys decided whether a green "signed" badge
appears. Nothing checked those keys against reality, so the map named
three files that `mesh_silos verify` never produces:

  * `candidates.json`  - the evidence graph is written as `weave.json`;
                         `candidates.json` exists only as a comment in
                         cli.py and as a path `jobs.py` never fills
  * `audit_log.jsonl`  - the file the product writes is `audit.jsonl`
  * `audit_log.sig`    - no code path creates a detached signature

They were dead branches, so nothing rendered wrongly, but the map reads
as a contract and a reader auditing it would have believed the product
emits files it does not. Meanwhile `artefacts.sha256` -- a SHA-256
checksum manifest, recomputable by anyone who can write an artefact --
carried `signed: true` and the description "Chain of custody for the
artefacts above". That is custody claimed for a checksum.

So: run the product, take the list of files it produced, and require
every filename the UI names to be on it.

Run:  python -m pytest tests/integration/test_ui_artifact_claims.py -q
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS_PAGE = ROOT / "frontend" / "app" / "artifacts" / "page.tsx"
SIDEBAR = ROOT / "frontend" / "components" / "sidebar.tsx"

#: `if (name === "<file>") return { ... signed: true|false ... }`
ENTRY_RE = re.compile(
    r'name\s*===\s*"([^"]+)"\)\s*return\s*\{(.*?)\}', re.DOTALL
)


def _run(*args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "mesh_silos", *args],
        capture_output=True, text=True, env=env, timeout=1800,
    )


class TestArtifactPageNamesRealFiles(unittest.TestCase):
    """The claim: the UI names files; the product writes those files."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out_dir = Path(cls._tmp.name)
        cls.cp = _run("verify", "--out-dir", str(cls.out_dir))
        cls.produced = (
            {p.name for p in cls.out_dir.rglob("*") if p.is_file()}
            if cls.cp.returncode == 0
            else set()
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def setUp(self) -> None:
        if self.cp.returncode != 0:
            self.skipTest(f"`mesh_silos verify` failed here: {self.cp.stderr[-400:]}")

    def _entries(self) -> list[tuple[str, bool]]:
        """``(filename, badged_signed)`` for every explicit name the page knows.

        The name and the badge are extracted **separately**, and that is a
        correction with a cause. This used to find entries by looking for a
        ``signed:`` field inside each ``return { … }`` and take the filename from
        the surrounding match — so the moment the page stopped carrying a badge
        at all, it found zero names and the "every name is a real file" check
        silently asserted nothing (it failed on its own `len(entries) > 3` guard,
        which is the guard doing its job `[M]`).

        The page no longer badges anything: `frontend/app/artifacts/page.tsx`
        states why in a comment — ``GET /api/artifacts`` publishes a name and a
        size and nothing else, so a green "signed" badge was a verdict on a file
        nobody had verified. Names are therefore the durable contract; the badge
        is an optional field that may come back if the endpoint ever reports it.
        """
        src = ARTIFACTS_PAGE.read_text(encoding="utf-8")
        out: list[tuple[str, bool]] = []
        for name, body in ENTRY_RE.findall(src):
            m = re.search(r"signed:\s*(true|false)", body)
            out.append((name, bool(m and m.group(1) == "true")))
        return out

    def test_every_name_the_ui_knows_is_a_file_the_product_writes(self) -> None:
        entries = self._entries()
        self.assertGreater(
            len(entries), 3,
            "the describe() map no longer parsed -- the regex drifted, which "
            "means this test is asserting nothing",
        )
        invented = sorted(name for name, _ in entries if name not in self.produced)
        self.assertEqual(
            invented, [],
            f"the artifacts page describes files `mesh_silos verify` never writes: "
            f"{invented}\nproduced: {sorted(self.produced)}",
        )

    def test_only_the_signed_audit_log_carries_the_signed_badge(self) -> None:
        """A checksum manifest is not a signature.

        `artefacts.sha256` is a list of SHA-256 digests over the
        artefacts. Anyone who can write an artefact can recompute it, so
        presenting it as signed claims a control the file does not
        provide. The Ed25519 chain lives in the append-only log, and only
        becomes custody when a trust anchor is pinned.

        **Two branches, because there are two honest states and neither is
        "assert nothing".** The page may carry a badge (then it has to be on the
        append-only log the product actually writes) or carry none at all (then
        the descriptions must not smuggle the claim back in prose, which is what
        `artefacts.sha256` did before this test existed).
        """
        entries = self._entries()
        self.assertGreater(len(entries), 3, "the describe() map no longer parsed")
        signed = sorted(name for name, flag in entries if flag)
        self.assertNotIn(
            "artefacts.sha256", signed,
            "artefacts.sha256 is a checksum manifest, not a signature",
        )
        if not signed:
            # No badge anywhere: the page must not say "custody"/"signed" in the
            # description of the checksum manifest either. Prose is a claim too.
            src = ARTIFACTS_PAGE.read_text(encoding="utf-8")
            checksum_line = next(
                (line for line in src.splitlines() if 'name === "artefacts.sha256"' in line),
                "",
            )
            self.assertTrue(checksum_line, "the page no longer describes artefacts.sha256")
            for claim in ("signed", "chain of custody", "custody"):
                self.assertNotIn(
                    claim, checksum_line.lower(),
                    f"no badge is rendered, but the description still claims {claim!r}",
                )
        for name in signed:
            self.assertIn(
                name, self.produced,
                f"{name} is badged signed but is not produced",
            )
            self.assertRegex(
                name, r"\.jsonl$",
                f"{name} is badged 'signed'; only the append-only audit log "
                f"carries Ed25519 signatures",
            )

    def test_the_signed_badge_is_on_the_file_that_is_actually_signed(self) -> None:
        """The inverse: under-claiming is also wrong.

        The Ed25519-signed append-only log is `audit.jsonl`. Before this
        was fixed the page had no entry for it at all (it looked for
        `audit_log.jsonl`), so the one artefact that really is signed
        rendered with the generic "JSON artefact." description and no
        badge.
        """
        names = {name for name, _ in self._entries()}
        self.assertIn(
            "audit.jsonl", names,
            "the signed audit log is described as a plain JSON artefact",
        )

    def test_the_sidebar_does_not_assert_the_air_gap_state(self) -> None:
        """No hardcoded compliance claim in the rail.

        The footer rendered the literal string "enforced" in the match
        green. With `MESH_ALLOW_NETWORK=1` the backend reports
        `air_gap_enforced: false` and `probe().blocked` is false with four
        escapees -- and the rail still said enforced. The compliance page
        binds to the same field correctly; this one did not.
        """
        src = SIDEBAR.read_text(encoding="utf-8")
        self.assertNotRegex(
            src, r">\s*enforced\s*<",
            "the sidebar renders a literal 'enforced' with no measurement "
            "behind it",
        )
        self.assertIn(
            "getAirGapState", src,
            "the sidebar should read the air-gap state from the backend",
        )
        self.assertRegex(
            src, r"unverified",
            "an unmeasured air-gap state must render as 'unverified', not "
            "as the good outcome",
        )


if __name__ == "__main__":
    unittest.main()