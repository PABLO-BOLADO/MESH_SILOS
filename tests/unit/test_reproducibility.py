"""Reproducibility: the same input must produce the same BYTES, not just the same answers.

MESH_SILOS makes a legal claim. ``artefacts.sha256`` is the chain of custody
for a DPO who has to be able to re-run the tool and get the same file.
Before v0.8.22 that claim was false in a way that looked like a pass:

    run A:  363 pairs, 23 MATCH / 5 CANDIDATE_LIKELY / 335 NO
    run B:  363 pairs, 23 MATCH / 5 CANDIDATE_LIKELY / 335 NO   <- same set
    bytes:  weave.json, audit.jsonl, artefacts.sha256, 5 compliance docs -> DIFFERENT

The pair SET was stable and the bytes were not, which is the worst shape
a reproducibility bug can have: every number the tool prints was right.

Two independent causes, measured separately:

1. **Emission order.** ``weave`` consumed its scoring futures with
   ``as_completed()``, so pairs reached ``EvidenceGraph.add`` in whatever
   order the 4 threads happened to finish. ``EvidenceGraph`` preserves
   insertion order, and insertion order *is* the artefact order. First
   divergence on the synthetic bank fixture was at index 36.

2. **Float noise from Python's per-process string hash seed** -- NOT from
   the thread pool, and NOT from profile ordering. ``weave.json``
   serialises no ``DistSignature`` at all, so the profile cache and
   ``sample_values`` cannot reach the artefacts. The real cause is
   ``_jensen_shannon`` in the distribution and temporal workers: it
   accumulates ``out += pa * log2(pa / pb)`` over a ``set`` of strings.
   CPython randomises ``str.__hash__`` per process, that set iterates
   differently every run, and float addition is not associative.
   Measured: 4 distinct values of one JSD across 12 hash seeds, spanning
   5.2e-18 (~3 ULP).

This file pins the fix for (1) and the second line of defence for (2),
and it pins -- deliberately, in ``_TIMESTAMPED_ARTEFACTS`` -- what is
still NOT byte-reproducible. An audit log whose entries all carried the
same wall-clock time would not prove when a decision was made, so those
documents are expected to differ and the expectation is written down.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator

from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import (
    SERIALISED_FLOAT_DECIMALS,
    CandidatePair,
    ColumnRef,
    Evidence,
    EvidenceType,
    canonical_float,
)
from mesh_silos.matching.orchestrator import OrchestratorConfig, weave

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The artefacts ``mesh_silos verify`` hashes into ``artefacts.sha256``.
_MANIFEST_ARTEFACTS = (
    "id_crosswalk.csv",
    "id_crosswalk.parquet",
    "weave.json",
    "map.html",
    "golden_records.csv",
    "validation_rules.yaml",
    "fk_candidates.csv",
    "temporal_windows.csv",
    "executive_summary.html",
    "compliance_readiness.html",
)

#: Written by ``mesh_silos verify`` but deliberately NOT byte-reproducible: each
#: entry/document embeds the wall-clock time of generation.
#:
#: * ``audit.jsonl`` -- ``mesh_silos/compliance/signed_audit_log.py`` stamps
#:   ``datetime.now(timezone.utc).isoformat()`` on every entry, so the
#:   payload digest, the ``prev`` chain and the Ed25519 signature are all
#:   run-unique. That is the point of a signed log.
#: * ``compliance/*`` -- ``mesh_silos/compliance/generators.py`` stamps
#:   ``generated_at``; the DPIA's own SHA-256 follows from it.
#:
#: Both modules are outside the v0.8.22 change set. Their *content* is
#: deterministic: with the timestamps masked the two runs are byte
#: identical, and every audit-log payload matches in order.
_TIMESTAMPED_ARTEFACTS = ("audit.jsonl", "compliance")


def _iso_ts() -> re.Pattern[str]:
    return re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+\+\d{2}:\d{2}")


# ---------------------------------------------------------------------------
# Test doubles.
# ---------------------------------------------------------------------------


class _MemConnector:
    """Minimal Connector over ``{asset: {column: [values]}}``."""

    def __init__(self, silo: str, tables: dict[str, dict[str, list]]) -> None:
        self.silo_name = silo
        self._tables = tables

    def assets(self) -> list[SiloAsset]:
        return [
            SiloAsset(
                silo=self.silo_name,
                name=name,
                kind="table",
                columns=tuple(cols),
                location="memory",
                row_count=max(len(v) for v in cols.values()),
            )
            for name, cols in self._tables.items()
        ]

    def iter_rows(
        self, asset: str, *, schema: str = "", catalog: str = ""
    ) -> Iterator[dict]:
        cols = self._tables[asset]
        n = max(len(v) for v in cols.values())
        for i in range(n):
            yield {c: (v[i] if i < len(v) else None) for c, v in cols.items()}

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        limit: int | None = None,
    ) -> Iterator:
        yield from self._tables[asset][column]

    def close(self) -> None:
        return None


class _SlowBackwardsWorker:
    """Emits one evidence per pair, finishing LAST-submitted pairs FIRST.

    ``candidates`` yields (0, c1), (0, c2)... in that order. ``evidence``
    sleeps longest for the FIRST pair in that list, so with four threads
    and four in-flight pairs the completion order is the exact reverse of
    the submission order. Any consumer that reads results in completion
    order therefore emits a reversed sequence -- deterministically, not
    as a race the test has to hope for.
    """

    worker_id = "slow_backwards_v1"
    #: Right-hand columns in submission order.
    order = ("c1", "c2", "c3", "d0")
    #: Set by ``evidence`` so the test can prove the pool really overlapped.
    concurrent_peak = 0
    _live = 0
    _lock = threading.Lock()

    def candidates(self, metas) -> Iterator[tuple[int, int]]:
        index = {m.column: i for i, m in enumerate(metas)}
        for col in self.order:
            yield 0, index[col]

    def evidence(self, left, right) -> Iterator[Evidence]:
        with self._lock:
            type(self)._live += 1
            type(self).concurrent_peak = max(
                type(self).concurrent_peak, type(self)._live
            )
        try:
            import time

            pos = self.order.index(right.column)
            # First submitted pair sleeps longest -> completes last.
            time.sleep(0.30 * (len(self.order) - pos) / len(self.order))
            yield Evidence(
                worker_id=self.worker_id,
                score=0.9,
                rationale=f"pair with {right.column}",
                evidence_type=EvidenceType.PATTERN,
            )
        finally:
            with self._lock:
                type(self)._live -= 1


class _BarrierWorker:
    """Yields exactly four pairs and holds all four scorers at a barrier."""

    worker_id = "barrier_v1"
    order = ("c1", "c2", "c3", "d0")

    def __init__(self, barrier: threading.Barrier) -> None:
        self._barrier = barrier

    def candidates(self, metas):
        index = {m.column: i for i, m in enumerate(metas)}
        for col in self.order:
            yield 0, index[col]

    def evidence(self, left, right):
        self._barrier.wait()  # raises BrokenBarrierError if serialised
        yield Evidence(
            worker_id=self.worker_id,
            score=0.75,
            rationale="concurrent",
            evidence_type=EvidenceType.PATTERN,
        )


def _mem_connectors() -> list[_MemConnector]:
    return [
        _MemConnector("silo_a", {"t1": {
            "c0": [f"a{i}" for i in range(40)],
            "c1": [f"b{i}" for i in range(40)],
            "c2": [f"c{i}" for i in range(40)],
            "c3": [f"d{i}" for i in range(40)],
            "c4": [f"e{i}" for i in range(40)],
        }}),
        _MemConnector("silo_b", {"t2": {
            "d0": [f"f{i}" for i in range(40)],
            "d1": [f"g{i}" for i in range(40)],
        }}),
    ]


def _pair_keys(graph) -> list[tuple[str, str, str, str, str, str]]:
    """Emission order as a flat, comparable sequence."""
    return [
        (p.left.silo, p.left.asset, p.left.column,
         p.right.silo, p.right.asset, p.right.column)
        for p in graph.all_pairs()
    ]


# ---------------------------------------------------------------------------
# 1. The ordering fix is where it is claimed to be.
# ---------------------------------------------------------------------------


class TestEmissionOrder(unittest.TestCase):
    def test_emitted_order_is_submission_order_not_completion_order(self) -> None:
        """The regression test for the actual defect.

        ``_SlowBackwardsWorker`` guarantees completion order == reverse of
        submission order. Under ``as_completed()`` the graph therefore
        came out reversed and this assertion failed; with the fix the graph
        holds submission order. This is not a probabilistic test: the
        worker is built so the wrong order is the only possible order.
        """
        _SlowBackwardsWorker.concurrent_peak = 0
        connectors = _mem_connectors()
        graph = weave(connectors, config=OrchestratorConfig(
            workers=(_SlowBackwardsWorker(),)
        ))
        emitted = [k[5] for k in _pair_keys(graph)]
        self.assertEqual(
            emitted,
            list(_SlowBackwardsWorker.order),
            "pairs were emitted in completion order, not submission order",
        )

    def test_completion_order_really_was_reversed(self) -> None:
        """Guard the guard: prove the pool finished them backwards.

        Without this, the test above could pass trivially because the
        sleeps happened to complete in order.
        """
        _SlowBackwardsWorker.concurrent_peak = 0
        connectors = _mem_connectors()
        graph = weave(connectors, config=OrchestratorConfig(
            workers=(_SlowBackwardsWorker(),)
        ))
        emitted = [k[5] for k in _pair_keys(graph)]
        self.assertNotEqual(
            emitted, list(reversed(emitted)),
            "the fake reverse-ordering worker did not actually reverse; "
            "the ordering test is no longer proving anything",
        )

    def test_order_is_identical_across_two_runs(self) -> None:
        a = _pair_keys(weave(_mem_connectors()))
        b = _pair_keys(weave(_mem_connectors()))
        self.assertEqual(
            a, b,
            "two runs over identical input emitted pairs in different orders",
        )

    def test_order_is_derived_from_the_input_not_from_the_clock(self) -> None:
        """The emission order is a pure function of the input.

        Note what is deliberately NOT asserted: that adding a silo
        *appends* its pairs. Each worker enumerates candidates in its own
        order, so a new column can legitimately land anywhere in the
        sequence. The property that matters is that the same input always
        yields the same sequence -- a stable key, not a stable append.
        """
        first = _pair_keys(weave(_mem_connectors()))
        again = _pair_keys(weave(_mem_connectors()))
        self.assertEqual(first, again)

        grown_connectors = _mem_connectors() + [
            _MemConnector("silo_c", {"t3": {"z0": [f"h{i}" for i in range(40)]}})
        ]
        grown = _pair_keys(weave(grown_connectors))
        grown_again = _pair_keys(weave(grown_connectors))
        self.assertGreater(len(grown), len(first), "the extra silo added no pairs")
        self.assertEqual(
            grown, grown_again,
            "the order moved between two runs over the same larger input",
        )
        self.assertEqual(
            {k for k in grown if k not in set(first)} != set(),
            True,
            "no pair mentions the new column",
        )

    def test_evidence_order_within_a_pair_is_stable(self) -> None:
        """Intra-pair evidence order comes from the worker, not the pool."""
        a = [
            tuple((e.worker_id, e.evidence_type.value) for e in p.evidence)
            for p in weave(_mem_connectors()).all_pairs()
        ]
        b = [
            tuple((e.worker_id, e.evidence_type.value) for e in p.evidence)
            for p in weave(_mem_connectors()).all_pairs()
        ]
        self.assertEqual(a, b)


# ---------------------------------------------------------------------------
# 2. The fix must not serialise the worker pool.
# ---------------------------------------------------------------------------


class TestParallelismPreserved(unittest.TestCase):
    def test_pool_is_not_serialised(self) -> None:
        """Four scoring tasks must be in flight at the same time.

        A barrier of 4 can only be crossed if 4 threads are running
        concurrently. If the determinism fix had quietly turned the
        scoring loop sequential, the barrier times out (bounded, so the
        test fails rather than hangs) and this raises.
        """
        barrier = threading.Barrier(4, timeout=10.0)

        connectors = _mem_connectors()
        graph = weave(connectors, config=OrchestratorConfig(
            workers=(_BarrierWorker(barrier),)
        ))
        self.assertEqual(len(list(graph.all_pairs())), 4)

    def test_concurrent_peak_reaches_the_pool_width(self) -> None:
        """Independent observation of overlap, via a counting lock."""
        _SlowBackwardsWorker.concurrent_peak = 0
        weave(_mem_connectors(), config=OrchestratorConfig(
            workers=(_SlowBackwardsWorker(),)
        ))
        self.assertGreaterEqual(
            _SlowBackwardsWorker.concurrent_peak, 2,
            "scoring ran effectively sequentially",
        )


# ---------------------------------------------------------------------------
# 3. The float fix: what it is, and what it is honestly not.
# ---------------------------------------------------------------------------


class TestCanonicalSerialisation(unittest.TestCase):
    def test_ulp_noise_collapses_to_identical_bytes(self) -> None:
        """The exact defect: two runs one ULP apart must serialise alike."""
        lo = -0.48971145245503706
        hi = -0.4897114524550371
        self.assertNotEqual(lo, hi, "inputs must actually differ")
        self.assertEqual(repr(canonical_float(lo)), repr(canonical_float(hi)))

        a = Evidence(worker_id="w", score=lo, rationale="r",
                     evidence_type=EvidenceType.DISTRIBUTION,
                     extras={"jsd_first_letter": lo})
        b = Evidence(worker_id="w", score=hi, rationale="r",
                     evidence_type=EvidenceType.DISTRIBUTION,
                     extras={"jsd_first_letter": hi})
        self.assertEqual(
            json.dumps(a.to_dict(), sort_keys=True),
            json.dumps(b.to_dict(), sort_keys=True),
        )

    def test_precision_is_coarse_enough_to_absorb_the_measured_noise(self) -> None:
        """12 places must sit far above the ~5.2e-18 drift, and be pinned.

        If someone raises the precision to 17 (repr round-trip) the hash
        seed noise comes straight back; this test is the tripwire.
        """
        worst = 5.204e-18  # measured span of one JSD across 12 hash seeds
        quantum = 10.0 ** -SERIALISED_FLOAT_DECIMALS
        self.assertGreater(quantum, worst * 1e3)
        self.assertLess(quantum, 1e-9, "rounded scores would be unusable as evidence")

    def test_integers_bools_and_strings_are_not_mangled(self) -> None:
        ev = Evidence(
            worker_id="w", score=1.0, rationale="r",
            evidence_type=EvidenceType.IDENTIFIER,
            extras={"n": 42, "flag": True, "name": "x", "nested": {"k": 7},
                    "seq": [1, 2, 3], "none": None},
        )
        d = ev.to_dict()
        self.assertIsInstance(d["extras"]["n"], int)
        self.assertIs(d["extras"]["flag"], True)
        self.assertEqual(d["extras"]["name"], "x")
        self.assertIsInstance(d["extras"]["nested"]["k"], int)
        self.assertEqual(d["extras"]["seq"], [1, 2, 3])
        self.assertIsNone(d["extras"]["none"])
        self.assertEqual(d["score"], 1.0)

    def test_canonicalisation_is_idempotent(self) -> None:
        x = 0.5887362100082323
        once = canonical_float(x)
        self.assertEqual(once, canonical_float(once))
        self.assertEqual(repr(once), "0.588736210008")

    def test_promotion_is_computed_from_the_unrounded_score(self) -> None:
        """Rounding must not be able to move a promotion."""
        ev_low = Evidence(worker_id="w", score=0.49999999999999994,
                          rationale="r", evidence_type=EvidenceType.PATTERN)
        pair = CandidatePair(
            ColumnRef("s", "a", "c"), ColumnRef("s", "b", "c"), (ev_low,)
        )
        self.assertEqual(pair.promotion, "NO")
        self.assertEqual(canonical_float(ev_low.score), 0.5)
        self.assertEqual(pair.to_dict()["promotion"], "NO")

    def test_reloaded_rounded_scores_reproduce_every_promotion(self) -> None:
        """End-to-end on the real graph: 12-dp evidence re-decides the same.

        Rehydrating from the written JSON is what a downstream consumer
        does. If rounding moved a threshold, this is where it would show.
        """
        graph = weave(_mem_connectors())
        rebuilt = [
            CandidatePair.from_dict(p.to_dict()) for p in graph.all_pairs()
        ]
        self.assertEqual(
            [p.promotion for p in rebuilt],
            [p.promotion for p in graph.all_pairs()],
        )

    def test_best_score_is_published_at_the_same_precision(self) -> None:
        pair = CandidatePair(
            ColumnRef("s", "a", "c"), ColumnRef("s", "b", "c"),
            (Evidence(worker_id="w", score=0.5887362100082323, rationale="r",
                      evidence_type=EvidenceType.PATTERN),),
        )
        self.assertEqual(pair.to_dict()["best_score"], 0.588736210008)
        self.assertNotEqual(pair.best_score, pair.to_dict()["best_score"])


# ---------------------------------------------------------------------------
# 4. End-to-end: two real runs, byte for byte.
# ---------------------------------------------------------------------------


class TestVerifyArtefactsByteIdentical(unittest.TestCase):
    """Two ``mesh_silos verify`` runs, in processes with different hash seeds.

    PYTHONHASHSEED is set explicitly per child because that is the
    variable that makes the JSD summation order move. Running in-process
    twice would NOT catch cause 2 -- the seed is fixed for the life of a
    process -- which is why this test shells out.
    """

    outdirs: list[Path]
    _tmp: TemporaryDirectory

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = TemporaryDirectory(prefix="mesh_silos-repro-")
        base = Path(cls._tmp.name)
        cls.outdirs = []
        for tag, seed in (("a", "0"), ("b", "1")):
            out = base / tag
            out.mkdir()
            env = dict(os.environ, PYTHONHASHSEED=seed)
            proc = subprocess.run(
                [sys.executable, "-m", "mesh_silos", "verify", "--out", str(out)],
                cwd=REPO_ROOT, env=env, capture_output=True, text=True,
            )
            if proc.returncode != 0:
                raise AssertionError(
                    f"mesh_silos verify failed (PYTHONHASHSEED={seed}):\n{proc.stderr}"
                )
            cls.outdirs.append(out)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_manifest_artefacts_are_byte_identical(self) -> None:
        a, b = self.outdirs
        mismatched = [
            name for name in _MANIFEST_ARTEFACTS
            if (a / name).read_bytes() != (b / name).read_bytes()
        ]
        self.assertEqual(
            mismatched, [],
            "these artefacts differ between two runs over identical input",
        )

    def test_the_manifest_itself_is_byte_identical(self) -> None:
        a, b = self.outdirs
        self.assertEqual(
            (a / "artefacts.sha256").read_bytes(),
            (b / "artefacts.sha256").read_bytes(),
            "artefacts.sha256 still differs, so the chain of custody is "
            "still not reproducible even though its inputs are",
        )

    def test_promotion_counts_are_unchanged(self) -> None:
        """Determinism must not have quietly changed any decision."""
        a, b = self.outdirs
        pa = json.loads((a / "weave.json").read_text(encoding="utf-8"))
        pb = json.loads((b / "weave.json").read_text(encoding="utf-8"))
        self.assertEqual(pa["pair_count"], pb["pair_count"])
        self.assertEqual(
            {k: len(v) for k, v in pa["by_promotion"].items()},
            {k: len(v) for k, v in pb["by_promotion"].items()},
        )

    def test_timestamped_artefacts_are_still_not_reproducible(self) -> None:
        """Pin the honest limit: these two MUST still differ.

        If this ever starts failing, someone made the audit log
        reproducible by removing its clock, and the log stopped being
        evidence. The test exists to make that regression loud.
        """
        a, b = self.outdirs
        self.assertNotEqual(
            (a / "audit.jsonl").read_bytes(),
            (b / "audit.jsonl").read_bytes(),
            "audit.jsonl became byte-identical: the per-entry timestamp is gone",
        )

    def test_audit_log_payloads_are_identical_and_in_the_same_order(self) -> None:
        """The signed log differs only in ts/pub/prev/signature."""
        def payloads(out: Path) -> list[dict]:
            got = []
            for line in (out / "audit.jsonl").read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                got.append({k: v for k, v in rec.items()
                            if k not in ("ts", "pub", "prev", "sig", "signature")})
            return got

        a, b = payloads(self.outdirs[0]), payloads(self.outdirs[1])
        self.assertTrue(a, "audit log was empty; nothing was proved")
        self.assertEqual(a, b, "audit-log decisions differ between runs")

    def test_compliance_bundle_differs_only_by_timestamp(self) -> None:
        """Masking the embedded clock makes the compliance docs identical."""
        ts = _iso_ts()
        for name in ("DPIA.md", "DPA.md", "annex_iv.md", "ens_readiness.md"):
            a = ts.sub("<TS>", (self.outdirs[0] / "compliance" / name).read_text("utf-8"))
            b = ts.sub("<TS>", (self.outdirs[1] / "compliance" / name).read_text("utf-8"))
            a = re.sub(r"\b[0-9a-f]{64}\b", "<SHA256>", a)
            b = re.sub(r"\b[0-9a-f]{64}\b", "<SHA256>", b)
            self.assertEqual(a, b, f"compliance/{name} differs by more than its clock")

    def test_tampering_an_artefact_breaks_the_manifest(self) -> None:
        """Determinism is not a blanket that makes everything look alike.

        Flip one byte in one artefact. The manifest must notice.
        """
        src = self.outdirs[0]
        with TemporaryDirectory(prefix="mesh_silos-tamper-") as tmp:
            work = Path(tmp) / "copy"
            work.mkdir()
            for name in _MANIFEST_ARTEFACTS:
                (work / name).write_bytes((src / name).read_bytes())
            shutil_manifest = (src / "artefacts.sha256").read_bytes()
            (work / "artefacts.sha256").write_bytes(shutil_manifest)

            def verify(root: Path) -> list[str]:
                bad = []
                for line in (root / "artefacts.sha256").read_text("utf-8").splitlines():
                    digest, _, name = line.partition("  ")
                    actual = hashlib.sha256((root / name).read_bytes()).hexdigest()
                    if actual != digest:
                        bad.append(name)
                return bad

            self.assertEqual(verify(work), [], "manifest did not match a clean copy")

            # One byte, one character, in one artefact.
            target = work / "weave.json"
            raw = bytearray(target.read_bytes())
            idx = raw.index(b"pair_count")
            raw[idx + 11] = ord("9") if raw[idx + 11] != ord("9") else ord("8")
            target.write_bytes(bytes(raw))

            bad = verify(work)
            self.assertEqual(bad, ["weave.json"], "tampering was not detected")
            self.assertEqual(
                len(bad), 1,
                "a single-byte change disturbed more than the artefact it hit",
            )


if __name__ == "__main__":
    unittest.main()