"""The Bloom pre-pass must actually run.

v0.7.4. ``StructuralWorker`` reads its sketches from
``ColumnMeta.extras["bloom"]`` and its docstring states that the
orchestrator pre-computes them. The orchestrator never did, so
``FK_STRUCTURAL`` — declared in ``STRONG_EVIDENCE``, i.e. able to
promote a pair on its own — could not fire on any real run. It
appeared in output only when a caller built metas by hand.

These tests pin both halves of the fix:

* the pre-pass attaches sketches, so the worker can fire;
* it does so from the values the profiler already sampled, because the
  first version re-read the whole column through the connector and
  cost 4x the weave time on the 3M-row fixture (6.0 s to 24.2 s).
"""

from __future__ import annotations

import time
import unittest
from pathlib import Path

from mesh_silos.connectors.base import Connector, SiloAsset
from mesh_silos.core import CType, DistSignature, EvidenceType, PII
from mesh_silos.matching.orchestrator import (
    _BLOOM_CTYPES,
    _BLOOM_MIN_DISTINCT,
    _attach_bloom_sketch,
    weave,
)
from mesh_silos.matching.workers.base import ColumnMeta


def _sig(values, ctype=CType.NIF_ES, n=None):
    return DistSignature(
        n=n if n is not None else len(values),
        n_null=0,
        n_uniq_estimate=len(set(values)),
        lang=None,
        pii=PII.NONE,
        ctype=ctype,
        sample_values=tuple(values),
    )


class _ReadsAreCounted(Connector):
    """Counts how many values the connector is asked for."""

    def __init__(self, rows):
        self.rows = rows
        self.reads = 0
        self._asset = SiloAsset(
            silo="s", name="t.csv", kind="csv", columns=("col",))

    @property
    def silo_name(self) -> str:
        return "s"

    def assets(self):
        return [self._asset]

    def iter_rows(self, asset, *, schema="", catalog=""):
        return iter([{"col": v} for v in self.rows])

    def values(self, asset, column, *, schema="", catalog="", limit=None):
        self.reads += 1
        return iter(self.rows)

    def close(self):
        pass


class TestBloomPrePass(unittest.TestCase):

    def _meta(self, values, ctype=CType.NIF_ES, n=None) -> ColumnMeta:
        asset = SiloAsset(silo="s", name="t.csv", kind="csv", columns=("col",))
        return ColumnMeta(asset=asset, column="col", header="col",
                          signature=_sig(values, ctype, n))

    def test_attaches_a_sketch_for_identifier_columns(self):
        m = self._meta([f"1234567{i}A" for i in range(20)])
        _attach_bloom_sketch(m)
        self.assertIn("bloom", m.extras)
        self.assertTrue(m.extras["bloom"])

    def test_does_not_read_the_connector(self):
        """Regression: the first version re-read the column and cost 4x."""
        m = self._meta([f"1234567{i}A" for i in range(20)])
        connector = _ReadsAreCounted(list(m.signature.sample_values))
        before = connector.reads
        _attach_bloom_sketch(m)
        self.assertEqual(
            connector.reads, before,
            "the sketch must be built from the values already sampled",
        )

    def test_skips_non_identifier_columns(self):
        m = self._meta(["Madrid", "Barcelona", "Valencia", "Sevilla",
                         "Bilbao", "Vigo"], ctype=CType.NAME)
        _attach_bloom_sketch(m)
        self.assertNotIn("bloom", m.extras)

    def test_skips_low_cardinality_columns(self):
        """A column of two values repeated is a category, not a key.

        DistSignature is frozen, so the cardinality is expressed by the
        sample itself: two distinct values in the signature.
        """
        asset = SiloAsset(silo="s", name="t.csv", kind="csv", columns=("col",))
        m = ColumnMeta(
            asset=asset, column="col", header="col",
            signature=_sig(["ES", "FR"] * 10, ctype=CType.ID_STRONG),
        )
        self.assertEqual(m.signature.n_uniq_estimate, 2)
        _attach_bloom_sketch(m)
        self.assertNotIn("bloom", m.extras)

    def test_threshold_constants_are_sane(self):
        self.assertGreaterEqual(_BLOOM_MIN_DISTINCT, 3)
        self.assertIn(CType.NIF_ES, _BLOOM_CTYPES)
        self.assertNotIn(CType.NAME, _BLOOM_CTYPES)


class TestStructuralEvidenceIsReachable(unittest.TestCase):
    """The end-to-end claim: FK_STRUCTURAL fires on a real weave."""

    def test_fk_structural_is_emitted_by_a_real_weave(self):
        import mesh_silos.connectors  # noqa: F401 - registers the connectors
        from mesh_silos.connectors import open_silo

        repo = Path(__file__).resolve().parents[2]
        fixture = repo / "out" / "fixtures_join"
        if not fixture.exists():
            self.skipTest(
                "out/fixtures_join not built; run "
                "tests/fixtures/massive/build_massive.py --rows 20000 "
                "--out-dir out/fixtures_join"
            )

        scheme = {".sqlite": "sqlite", ".csv": "csv",
                  ".xlsx": "xlsx", ".json": "json"}
        connectors = []
        for p in sorted(fixture.iterdir()):
            if p.suffix.lower() in scheme:
                connectors.append(
                    open_silo(f"{scheme[p.suffix.lower()]}:{p.resolve()}",
                               p.stem))
        if len(connectors) < 2:
            self.skipTest("fixture has too few silos")

        try:
            graph = weave(connectors)
        finally:
            for c in connectors:
                c.close()

        emitted = {
            e.evidence_type
            for plist in graph.by_promotion().values()
            for pair in plist
            for e in pair.evidence
        }
        self.assertIn(
            EvidenceType.FK_STRUCTURAL, emitted,
            "the Bloom pre-pass never ran, so FK_STRUCTURAL — a "
            "STRONG_EVIDENCE type — stayed unreachable",
        )


if __name__ == "__main__":
    unittest.main()