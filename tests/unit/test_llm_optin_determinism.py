"""The orchestrator must be deterministic: no SEMANTIC without opt-in.

MASTER_PROMPT §2.5 — *"Deterministic orchestrator, SLM as arbiter.
The matching engine is rule-based and parallel. SLMs are only used to
adjudicate ambiguous pairs the rules cannot decide."*

This file pins the invariant that used to be violated. Measured on the
synthetic bank fixture:

    no model on disk      23 MATCH   3.8 s     0 SEMANTIC
    GGUF present         143 MATCH  ~13 min  256 SEMANTIC

Same command, same input, two different products — because
``SemanticWorker()`` scanned the disk for a model and loaded whatever it
found. The operator never asked for an LLM; the filesystem decided.

The rule now: a ``SEMANTIC`` evidence record may only exist if the
operator explicitly opted in (``--with-llm`` / ``MESH_LLM_ENABLED=1``,
and not killed by ``MESH_LLM_DISABLED=1``) or a reasoner was injected
explicitly. Everything else is off, including when a perfectly good
GGUF is sitting right there.
"""

from __future__ import annotations

import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator
from unittest import mock

from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import EvidenceType
from mesh_silos.matching.orchestrator import OrchestratorConfig, weave
from mesh_silos.matching.workers.pipeline import (
    DEFAULT_WORKERS,
    default_workers,
)
from mesh_silos.matching.workers.semantic_worker import SemanticWorker
from mesh_silos.slm.reasoner import (
    DisabledReasoner,
    SemanticReasoner,
    SemanticVerdict,
    llm_opted_in,
    make_default_reasoner,
)

#: Environment cleared to a known state before every decision under test.
_LLM_ENV = ("MESH_LLM_ENABLED", "MESH_LLM_DISABLED", "MESH_LLM_MODEL_PATH")


@contextmanager
def env(**overrides: str | None) -> Iterator[None]:
    """Run a block with the LLM env vars pinned, then restored."""
    saved = {k: os.environ.get(k) for k in _LLM_ENV}
    try:
        for key in _LLM_ENV:
            os.environ.pop(key, None)
        for key, value in overrides.items():
            if value is not None:
                os.environ[key] = value
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class _FakeReasoner:
    """Deterministic stand-in for the local SLM.

    Counts its calls so a test can assert the LLM was *not* consulted
    at all, not merely that it was consulted and overruled.
    """

    def __init__(self, verdict: str = "MATCH", confidence: float = 0.9) -> None:
        self.verdict = verdict
        self.confidence = confidence
        self.calls = 0

    def health(self) -> bool:
        return True

    def reason(self, left: dict, right: dict) -> SemanticVerdict:  # noqa: ARG002
        self.calls += 1
        return SemanticVerdict(
            verdict=self.verdict,
            confidence=self.confidence,
            rationale="fake reasoner",
            elapsed_seconds=0.0,
            extras={"model": "fake"},
        )


# ---------------------------------------------------------------------------
# A tiny in-memory silo pair — real profiling, real orchestrator, no fixtures.
# ---------------------------------------------------------------------------


class _MemConnector:
    """Minimal Connector over a dict of ``{asset: {column: [values]}}``."""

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


def _connectors() -> list[_MemConnector]:
    """Two silos with a real shared identifier, plus shape-only columns."""
    emails_a = ["ana@example.es", "luis@example.es", "marta@example.es",
                "pedro@example.es", "sara@example.es"]
    emails_b = ["ana@example.es", "luis@example.es", "marta@example.es",
                "pedro@example.es", "sara@example.es"]
    return [
        _MemConnector("banco_es", {
            "clientes": {
                "email": emails_a,
                "nombre": ["Ana Ruiz", "Luis Soto", "Marta Gil",
                           "Pedro Paz", "Sara Rama"],
                "saldo": [100.5, 220.0, 15.25, 980.0, 42.0],
            },
        }),
        _MemConnector("seguros", {
            "polizas": {
                "correo": emails_b,
                "titular": ["ANA RUIZ", "LUIS SOTO", "MARTA GIL",
                            "PEDRO PAZ", "SARA RAMA"],
                "prima": [100.5, 220.0, 15.25, 980.0, 42.0],
            },
        }),
    ]


def _semantic_records(graph) -> list:
    return [e for e in graph.audit_log() if e.evidence_type is EvidenceType.SEMANTIC]


# ---------------------------------------------------------------------------
# The invariant.
# ---------------------------------------------------------------------------


class TestNoSemanticWithoutOptIn(unittest.TestCase):
    """The central invariant. If any of these fail, MESH_SILOS is non-deterministic."""

    def test_weave_emits_no_semantic_by_default(self):
        with env():
            graph = weave(_connectors())
        self.assertEqual(
            _semantic_records(graph), [],
            "the orchestrator emitted SEMANTIC evidence without an "
            "explicit LLM opt-in — the run now depends on the machine, "
            "not on the operator",
        )

    def test_gguf_on_disk_does_not_enable_the_llm(self):
        """The exact regression: a model file present must change nothing.

        Points ``MESH_LLM_MODEL_PATH`` at a real file on disk — the
        condition that used to flip the worker on by itself.
        """
        with TemporaryDirectory() as tmp:
            gguf = Path(tmp) / "EuroLLM-1.7B-Instruct.Q4_K_M.gguf"
            gguf.write_bytes(b"GGUF" + b"\0" * 64)
            with env(MESH_LLM_MODEL_PATH=str(gguf)):
                self.assertTrue(gguf.exists(), "precondition: model file is on disk")
                self.assertFalse(llm_opted_in())
                graph = weave(_connectors())
            self.assertEqual(_semantic_records(graph), [])

    def test_default_pipeline_does_not_autodetect_a_model(self):
        with TemporaryDirectory() as tmp:
            gguf = Path(tmp) / "model.gguf"
            gguf.write_bytes(b"GGUF")
            with env(MESH_LLM_MODEL_PATH=str(gguf)):
                workers = default_workers()
        semantic = _semantic_of(workers)
        self.assertFalse(semantic.enabled)
        self.assertIsInstance(semantic._reasoner, DisabledReasoner)

    def test_reasoner_is_never_constructed_on_the_default_path(self):
        """``SemanticReasoner()`` must not even be instantiated.

        Constructing it is what let the model load itself; the test
        asserts the class is never touched, not just that it fails.
        """
        with env(), mock.patch(
            "mesh_silos.matching.workers.semantic_worker.SemanticReasoner",
            side_effect=AssertionError("SemanticReasoner constructed "
                                       "without an explicit opt-in"),
        ):
            worker = SemanticWorker()
            self.assertFalse(worker.enabled)
            self.assertEqual(list(worker.evidence(*_pair_metas())), [])


# ---------------------------------------------------------------------------
# The opt-in does work.
# ---------------------------------------------------------------------------


class TestExplicitOptIn(unittest.TestCase):

    def test_env_opt_in_enables_the_worker(self):
        with env(MESH_LLM_ENABLED="1"):
            self.assertTrue(llm_opted_in())
            self.assertTrue(_semantic_of(default_workers()).enabled)

    def test_no_llm_flag_overrides_a_global_env_opt_in(self):
        with env(MESH_LLM_ENABLED="1"):
            self.assertFalse(_semantic_of(default_workers(with_llm=False)).enabled)

    def test_with_llm_flag_enables_the_worker(self):
        with env():
            self.assertTrue(_semantic_of(default_workers(with_llm=True)).enabled)

    def test_kill_switch_beats_the_env_opt_in(self):
        with env(MESH_LLM_ENABLED="1", MESH_LLM_DISABLED="1"):
            self.assertFalse(llm_opted_in())
            self.assertFalse(_semantic_of(default_workers()).enabled)

    def test_kill_switch_is_respected_by_the_factory(self):
        with env(MESH_LLM_ENABLED="1", MESH_LLM_DISABLED="1"):
            self.assertIsInstance(make_default_reasoner(), DisabledReasoner)

    def test_env_opt_in_alone_builds_a_real_reasoner(self):
        with env(MESH_LLM_ENABLED="1"):
            self.assertIsInstance(make_default_reasoner(), SemanticReasoner)

    def test_no_env_means_disabled_even_with_a_model_present(self):
        with TemporaryDirectory() as tmp:
            gguf = Path(tmp) / "model.gguf"
            gguf.write_bytes(b"GGUF")
            with env(MESH_LLM_MODEL_PATH=str(gguf)):
                self.assertIsInstance(make_default_reasoner(), DisabledReasoner)

    def test_injected_reasoner_is_the_opt_in_and_is_used(self):
        """Programmatic opt-in: a fake reasoner really reaches the graph.

        Uses the fake rather than a live model on purpose: this test
        asserts the *wiring*, and a real ``SemanticReasoner`` would
        make the suite depend on whether ``models/*.gguf`` happens to
        exist on the machine running it.
        """
        fake = _FakeReasoner("MATCH", 0.95)
        with env():
            workers = default_workers(with_llm=True)
        replaced = tuple(
            SemanticWorker(reasoner=fake) if isinstance(w, SemanticWorker) else w
            for w in workers
        )
        graph = weave(_connectors(), config=OrchestratorConfig(workers=replaced))
        self.assertGreater(len(_semantic_records(graph)), 0)
        self.assertGreater(fake.calls, 0, "the injected reasoner was never called")

    def test_weave_with_llm_false_ignores_a_global_opt_in(self):
        with env(MESH_LLM_ENABLED="1"):
            graph = weave(_connectors(), with_llm=False)
        self.assertEqual(_semantic_records(graph), [])


# ---------------------------------------------------------------------------
# Reproducibility, not just "off".
# ---------------------------------------------------------------------------


class TestRepeatedRunsAgree(unittest.TestCase):

    def _fingerprint(self, graph) -> dict:
        return {
            "promotions": {k: len(v) for k, v in sorted(graph.by_promotion().items())},
            "evidence": sorted(e.evidence_type.value for e in graph.audit_log()),
        }

    def test_two_default_runs_produce_the_same_graph(self):
        with env():
            first = self._fingerprint(weave(_connectors()))
            second = self._fingerprint(weave(_connectors()))
        self.assertEqual(first, second)

    def test_default_run_is_independent_of_a_model_on_disk(self):
        """Same input + model present vs absent ⇒ identical graph."""
        with env():
            baseline = self._fingerprint(weave(_connectors()))
        with TemporaryDirectory() as tmp:
            gguf = Path(tmp) / "model.gguf"
            gguf.write_bytes(b"GGUF")
            with env(MESH_LLM_MODEL_PATH=str(gguf)):
                with_model = self._fingerprint(weave(_connectors()))
        self.assertEqual(
            baseline, with_model,
            "the presence of a GGUF file changed the evidence graph",
        )


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _semantic_of(workers) -> SemanticWorker:
    found = [w for w in workers if isinstance(w, SemanticWorker)]
    assert len(found) == 1, f"expected exactly one SemanticWorker, got {found}"
    return found[0]


def _pair_metas():
    """Two metas, enough to exercise the pair-scoring path."""
    from mesh_silos.core import PII, CType, DistSignature
    from mesh_silos.matching.workers.base import ColumnMeta

    def meta(silo: str, col: str) -> ColumnMeta:
        return ColumnMeta(
            asset=SiloAsset(silo=silo, name="t", kind="table", columns=(col,),
                            location="memory", row_count=2),
            column=col, header=col,
            signature=DistSignature(n=2, n_null=0, n_uniq_estimate=2, lang=None,
                                    pii=PII.NONE, ctype=CType.EMAIL,
                                    min_len=5, max_len=5,
                                    sample_values=("a@b.es", "c@d.es")),
        )

    return meta("a", "x"), meta("b", "y")


class TestPipelineMembership(unittest.TestCase):
    """SemanticWorker stays *in* the pipeline — the capability is declared.

    It is inert, not removed: `DEFAULT_WORKERS` documents the capability
    and `default_workers()` decides whether to switch it on.
    """

    def test_semantic_worker_is_still_in_the_default_pipeline(self):
        self.assertIn(SemanticWorker, DEFAULT_WORKERS)

    def test_default_workers_instantiates_all_eight(self):
        workers = default_workers(with_llm=False)
        self.assertEqual(len(workers), len(DEFAULT_WORKERS))
        self.assertEqual(len({w.worker_id for w in workers}), len(DEFAULT_WORKERS))


if __name__ == "__main__":
    unittest.main()