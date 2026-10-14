"""Unit tests for the in-process semantic reasoner + parser + worker.

The reasoner loads a GGUF model **in-process** via ``llama-cpp-python``.
Tests inject a fake model factory via ``SemanticReasoner(llama_factory=...)``
so they need neither the native ``llama_cpp`` package nor the model
binary. (v0.6.1: they used to ``mock.patch("llama_cpp.Llama")``, which
raised ``ModuleNotFoundError`` on any host without that optional native
dependency — so the suite silently could not run there.)
``SemanticWorker`` is exercised against a fake reasoner that returns
canned verdicts.
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

# Disable the LLM model during the test process so the worker
# uses the DisabledReasoner by default.
os.environ.setdefault("SILOS_LLM_DISABLED", "1")

from silos_mesh.core import CType, DistSignature, EvidenceType, PII
from silos_mesh.matching.workers.base import ColumnMeta
from silos_mesh.matching.workers.semantic_worker import SemanticWorker
from silos_mesh.slm.reasoner import (
    DisabledReasoner, ReasonerUnavailable, SemanticReasoner,
    SemanticVerdict, VALID_VERDICTS, build_reasoning_prompt,
    parse_reasoner_output,
)


def _sig(ctype: CType = CType.NAME, samples=("Ana", "Bruno", "Carla")) -> DistSignature:
    return DistSignature(
        n=3, n_null=0, n_uniq_estimate=3, lang=None,
        pii=PII.NONE, ctype=ctype, sample_values=samples,
    )


def _meta(silo: str, asset: str, col: str, header: str,
          ctype: CType = CType.NAME) -> ColumnMeta:
    from silos_mesh.connectors.base import SiloAsset
    return ColumnMeta(
        asset=SiloAsset(silo=silo, name=asset, kind="table", columns=(col,),
                        location="mem", row_count=100),
        column=col, header=header, signature=_sig(ctype),
    )


class TestParseReasonerOutput(unittest.TestCase):

    def test_parses_well_formed_match(self):
        raw = "VERDICT: MATCH\nCONFIDENCE: 0.87\nRATIONALE: ambos son DNI del titular"
        v = parse_reasoner_output(raw)
        self.assertEqual(v.verdict, "MATCH")
        self.assertAlmostEqual(v.confidence, 0.87)
        self.assertIn("DNI", v.rationale)

    def test_parses_well_formed_no(self):
        raw = "VERDICT: NO\nCONFIDENCE: 0.92\nRATIONALE: uno es dirección y otro IBAN"
        v = parse_reasoner_output(raw)
        self.assertEqual(v.verdict, "NO")
        self.assertAlmostEqual(v.confidence, 0.92)

    def test_lowercase_verdict_normalised(self):
        raw = "verdict: match\nCONFIDENCE: 0.7\nrationale: yes"
        v = parse_reasoner_output(raw)
        self.assertEqual(v.verdict, "MATCH")

    def test_unknown_verdict_becomes_uncertain(self):
        raw = "VERDICT: MAYBE\nCONFIDENCE: 0.5\nRATIONALE: dunno"
        v = parse_reasoner_output(raw)
        self.assertEqual(v.verdict, "UNCERTAIN")
        self.assertIn("UNCERTAIN", VALID_VERDICTS)

    def test_missing_fields_default_to_safe_values(self):
        v = parse_reasoner_output("hola mundo")
        self.assertEqual(v.verdict, "UNCERTAIN")
        self.assertAlmostEqual(v.confidence, 0.7)
        # rationale falls back to a snippet of the raw body.
        self.assertIn("hola", v.rationale)

    def test_confidence_clamped_to_0_1(self):
        raw = "VERDICT: MATCH\nCONFIDENCE: 1.5\nRATIONALE: x"
        v = parse_reasoner_output(raw)
        self.assertLessEqual(v.confidence, 1.0)
        raw = "VERDICT: MATCH\nCONFIDENCE: -0.3\nRATIONALE: x"
        v = parse_reasoner_output(raw)
        self.assertGreaterEqual(v.confidence, 0.0)

    def test_rationalale_truncated(self):
        raw = "VERDICT: MATCH\nCONFIDENCE: 0.5\nRATIONALE: " + ("x" * 1000)
        v = parse_reasoner_output(raw)
        self.assertLessEqual(len(v.rationale), 280)


class TestBuildReasoningPrompt(unittest.TestCase):

    def test_prompt_has_system_and_user_messages(self):
        msgs = build_reasoning_prompt(
            {"silo": "banco_es", "asset": "clientes", "column": "dni",
             "header": "dni", "ctype": "nif_es",
             "samples": ("12345678A",)},
            {"silo": "polizas", "asset": "polizas", "column": "nif_titular",
             "header": "nif_titular", "ctype": "nif_es",
             "samples": ("12.345.678-A",)},
        )
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "system")
        self.assertEqual(msgs[1]["role"], "user")
        self.assertIn("banco_es", msgs[1]["content"])
        self.assertIn("polizas", msgs[1]["content"])

    def test_prompt_redacts_long_samples(self):
        msgs = build_reasoning_prompt(
            {"silo": "a", "asset": "t", "column": "x", "header": "x",
             "ctype": "name", "samples": ("a" * 200,)},
            {"silo": "b", "asset": "t", "column": "y", "header": "y",
             "ctype": "name", "samples": ("b" * 200,)},
        )
        self.assertNotIn("a" * 200, msgs[1]["content"])
        self.assertIn("a" * 32, msgs[1]["content"])


class TestDisabledReasoner(unittest.TestCase):

    def test_health_is_false(self):
        self.assertFalse(DisabledReasoner().health())

    def test_reason_returns_uncertain(self):
        v = DisabledReasoner().reason({}, {})
        self.assertEqual(v.verdict, "UNCERTAIN")
        self.assertEqual(v.confidence, 0.0)


class TestSemanticReasonerInProcess(unittest.TestCase):
    """Exercises the in-process ``llama_cpp.Llama`` wrapper with a
    mocked ``Llama`` class — no model file needed.
    """

    def _fake_llama_factory(self, response_content: str):
        def factory(**kwargs):
            instance = mock.MagicMock()

            def fake_call(*args, **kwargs):
                return {
                    "choices": [{"text": response_content}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                }
            # The reasoner calls `self._llama(prompt=..., ...)` for raw
            # text completion (we don't use create_chat_completion
            # because EuroLLM's chat template is plain-text).
            instance.side_effect = fake_call
            return instance
        return factory

    def test_missing_model_file_raises_reasoner_unavailable(self):
        r = SemanticReasoner(model_path="/nonexistent/does_not_exist.gguf")
        self.assertFalse(r.health())
        with self.assertRaises(ReasonerUnavailable):
            r.reason({"silo": "a", "asset": "t", "column": "x", "header": "x",
                      "ctype": "name", "samples": ()},
                     {"silo": "b", "asset": "t", "column": "y", "header": "y",
                      "ctype": "name", "samples": ()})

    def test_health_returns_true_after_load(self):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".gguf", delete=False) as f:
            f.write(b"GGUF\x00\x00")
            tmp = f.name
        try:
            r = SemanticReasoner(
                model_path=tmp,
                llama_factory=self._fake_llama_factory(
                    "VERDICT: MATCH\nCONFIDENCE: 0.9\nRATIONALE: ok"),
            )
            self.assertTrue(r.health())
        finally:
            os.unlink(tmp)

    def test_successful_response_is_parsed(self):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".gguf", delete=False) as f:
            f.write(b"GGUF\x00\x00")
            tmp = f.name
        try:
            r = SemanticReasoner(
                model_path=tmp,
                llama_factory=self._fake_llama_factory(
                    "MATCH. Ambos son DNI."
                ),
            )
            v = r.reason(
                {"silo": "a", "asset": "t", "column": "x", "header": "x",
                 "ctype": "name", "samples": ()},
                {"silo": "b", "asset": "t", "column": "y", "header": "y",
                 "ctype": "name", "samples": ()},
            )
            self.assertEqual(v.verdict, "MATCH")
        finally:
            os.unlink(tmp)

    def test_inference_failure_raises_reasoner_error(self):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".gguf", delete=False) as f:
            f.write(b"GGUF\x00\x00")
            tmp = f.name
        try:
            def broken_factory(**kwargs):
                raise RuntimeError("GGUF corrupt")
            r = SemanticReasoner(model_path=tmp,
                                 llama_factory=broken_factory)
            with self.assertRaises(ReasonerUnavailable):
                r.reason({}, {})
        finally:
            os.unlink(tmp)


class TestSemanticWorker(unittest.TestCase):

    class _FakeReasoner:
        """Returns a configurable canned verdict."""
        def __init__(self, verdict="MATCH", confidence=0.85, rationale="test"):
            self.verdict = verdict
            self.confidence = confidence
            self.rationale = rationale
            self.calls = 0

        def reason(self, left, right):
            self.calls += 1
            return SemanticVerdict(
                verdict=self.verdict,
                confidence=self.confidence,
                rationale=self.rationale,
                elapsed_seconds=0.01,
                extras={"model": "fake-model"},
            )

    def test_emits_match_evidence_with_confidence(self):
        fake = self._FakeReasoner("MATCH", 0.91, "ambos DNI titular")
        w = SemanticWorker(reasoner=fake)
        a = _meta("banco_es", "clientes", "dni", "dni")
        b = _meta("polizas", "polizas", "nif_titular", "nif_titular")
        evs = list(w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.SEMANTIC)
        self.assertAlmostEqual(evs[0].score, 0.91)
        self.assertEqual(evs[0].extras["verdict"], "MATCH")
        self.assertEqual(fake.calls, 1)

    def test_no_verdict_emits_inverted_score(self):
        fake = self._FakeReasoner("NO", 0.88, "no son lo mismo")
        w = SemanticWorker(reasoner=fake)
        a = _meta("banco_es", "clientes", "iban", "iban")
        b = _meta("polizas", "polizas", "prima", "prima_anual_eur")
        evs = list(w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertAlmostEqual(evs[0].score, 1.0 - 0.88)

    def test_uncertain_emits_no_evidence(self):
        """UNCERTAIN verdicts are dropped on purpose — the orchestrator
        treats absence-of-evidence as "no opinion" and lets the
        algorithmic workers decide.
        """
        fake = self._FakeReasoner("UNCERTAIN", 0.5, "no estoy seguro")
        w = SemanticWorker(reasoner=fake)
        a = _meta("a", "t", "x", "x")
        b = _meta("asegurados", "t", "y", "y")
        evs = list(w.evidence(a, b))
        self.assertEqual(evs, [])

    def test_unavailable_reasoner_emits_nothing(self):
        class _Broken:
            def reason(self, left, right):
                raise ReasonerUnavailable("server down")
        w = SemanticWorker(reasoner=_Broken())
        a = _meta("a", "t", "x", "x")
        b = _meta("b", "t", "y", "y")
        evs = list(w.evidence(a, b))
        self.assertEqual(evs, [])

    def test_max_calls_per_run_caps_calls(self):
        fake = self._FakeReasoner("MATCH", 0.9)
        w = SemanticWorker(reasoner=fake, max_calls_per_run=2)
        a = _meta("a", "t", "x", "x")
        b = _meta("b", "t", "y", "y")
        list(w.evidence(a, b))
        list(w.evidence(a, b))
        list(w.evidence(a, b))  # third call should be skipped
        self.assertEqual(fake.calls, 2)


class TestDefaultFactory(unittest.TestCase):

    def test_disabled_env_returns_disabled_reasoner(self):
        with mock.patch.dict(os.environ, {"SILOS_LLM_DISABLED": "1"}):
            from silos_mesh.slm.reasoner import make_default_reasoner
            r = make_default_reasoner()
        self.assertIsInstance(r, DisabledReasoner)

    def test_kill_switch_beats_the_enable_flag(self):
        with mock.patch.dict(os.environ,
                             {"SILOS_LLM_ENABLED": "1", "SILOS_LLM_DISABLED": "1"}):
            from silos_mesh.slm.reasoner import make_default_reasoner
            r = make_default_reasoner()
        self.assertIsInstance(r, DisabledReasoner)

    def test_explicit_opt_in_returns_semantic_reasoner(self):
        """v0.7.6: silence is not consent.

        This used to assert that merely *not* disabling was enough to
        build a live reasoner — i.e. that a GGUF found on disk would
        be loaded by default. That made the same command produce 23
        MATCH on one machine and 143 on another. The opt-in is now
        ``SILOS_LLM_ENABLED=1``.
        """
        with mock.patch.dict(os.environ,
                             {"SILOS_LLM_ENABLED": "1", "SILOS_LLM_DISABLED": ""}):
            from silos_mesh.slm.reasoner import make_default_reasoner
            r = make_default_reasoner()
        self.assertIsInstance(r, SemanticReasoner)

    def test_no_env_vars_returns_disabled_reasoner(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            from silos_mesh.slm.reasoner import make_default_reasoner
            r = make_default_reasoner()
        self.assertIsInstance(r, DisabledReasoner)


class TestDefaultModelPathResolution(unittest.TestCase):
    """The resolver must find the model the repository actually ships.

    Measured 2026-10-14: the shipped file is
    ``models/SILOS_EuroLLM-1.7B-Instruct.Q4_K_M.gguf`` (996 MB), but the
    resolver only checked exact names that did NOT include the
    ``SILOS_`` prefix. So ``silos weave --with-llm`` reported the model
    as missing on a checkout that plainly had it. These tests pin the
    fix: the exact shipped name resolves, and a GGUF under any other
    name is still found by the glob fallback.
    """

    def _resolve_in(self, tmp_root):
        """Run the resolver with cwd = tmp_root and env cleared."""
        import os as _os

        from silos_mesh.slm.reasoner import _default_model_path
        cwd = _os.getcwd()
        try:
            _os.chdir(tmp_root)
            with mock.patch.dict(_os.environ, {}, clear=True):
                # Clear env, then re-add only what the process needs to
                # not explode; SILOS_* are what we are testing.
                return _default_model_path()
        finally:
            _os.chdir(cwd)

    def test_exact_shipped_filename_is_found(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            models = Path(td) / "models"
            models.mkdir()
            (models / "SILOS_EuroLLM-1.7B-Instruct.Q4_K_M.gguf").write_bytes(b"GGUF")
            got = self._resolve_in(td)
            self.assertTrue(
                got.replace("\\", "/").endswith(
                    "models/SILOS_EuroLLM-1.7B-Instruct.Q4_K_M.gguf"
                ),
                msg=f"the shipped filename did not resolve; got {got!r}",
            )

    def test_any_gguf_is_found_by_the_glob_fallback(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as td:
            models = Path(td) / "models"
            models.mkdir()
            (models / "some-future-rename-Q4.gguf").write_bytes(b"GGUF")
            got = self._resolve_in(td)
            self.assertTrue(
                got.replace("\\", "/").endswith("models/some-future-rename-Q4.gguf"),
                msg=f"glob fallback did not find an arbitrary GGUF; got {got!r}",
            )

    def test_env_override_wins(self):
        from silos_mesh.slm.reasoner import _default_model_path
        with mock.patch.dict(os.environ, {"SILOS_LLM_MODEL_PATH": "/x/y/custom.gguf"}):
            self.assertEqual(_default_model_path(), "/x/y/custom.gguf")

    def test_empty_models_dir_falls_through_to_the_default_candidate(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            got = self._resolve_in(td)
            # No crash, no empty string — a concrete candidate the caller
            # can report as missing.
            self.assertTrue(got)
            self.assertTrue(got.endswith(".gguf"))



class TestReasonerCache(unittest.TestCase):

    def _fake_llama_factory(self, response_content: str):
        def factory(**kwargs):
            instance = mock.MagicMock()

            def fake_call(*args, **kwargs):
                return {
                    "choices": [{"text": response_content}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                }
            instance.side_effect = fake_call
            return instance
        return factory

    def _pair(self, suffix: str = "") -> tuple[dict, dict]:
        left = {"silo": "a", "asset": "t", "column": f"x{suffix}",
                "header": "x", "ctype": "name", "samples": ("Ana",)}
        right = {"silo": "b", "asset": "t", "column": f"y{suffix}",
                 "header": "y", "ctype": "name", "samples": ("Ana",)}
        return left, right

    def test_cache_disabled_by_default_for_tests(self):
        # cache_size=0 means: no caching, every call hits llama.
        r = SemanticReasoner(model_path="/nonexistent/whatever", cache_size=0)
        self.assertEqual(r._cache_size, 0)

    def test_cache_hit_on_second_call(self):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".gguf", delete=False) as f:
            f.write(b"GGUF\x00\x00")
            tmp = f.name
        try:
            r = SemanticReasoner(
                model_path=tmp, cache_size=4,
                llama_factory=self._fake_llama_factory("MATCH. Yes."),
            )
            left, right = self._pair()
            r.reason(left, right)
            v2 = r.reason(left, right)
            # Same call signature → cached.
            self.assertEqual(v2.extras.get("cache"), "hit")
            stats = r.cache_stats()
            self.assertEqual(stats["hits"], 1)
            self.assertEqual(stats["misses"], 1)
        finally:
            os.unlink(tmp)

    def test_cache_key_distinguishes_samples(self):
        # Same column names but different samples → different key.
        left1 = {"silo": "a", "asset": "t", "column": "x",
                 "header": "x", "ctype": "name", "samples": ("Ana",)}
        right1 = {"silo": "b", "asset": "t", "column": "y",
                  "header": "y", "ctype": "name", "samples": ("Ana",)}
        left2 = dict(left1, samples=("Pedro",))
        key1 = SemanticReasoner._cache_key(left1, right1)
        key2 = SemanticReasoner._cache_key(left2, right1)
        self.assertNotEqual(key1, key2)


class TestParserI18n(unittest.TestCase):

    def test_english_yes_phrase(self):
        v = parse_reasoner_output("These two are the same concept, both are SSN identifiers.")
        self.assertEqual(v.verdict, "MATCH")

    def test_english_no_phrase(self):
        v = parse_reasoner_output("They don't match — IBAN is a bank account, SSN is a person ID.")
        self.assertEqual(v.verdict, "NO")

    def test_portuguese_yes(self):
        v = parse_reasoner_output("Sim, são o mesmo conceito, ambos são CPF.")
        self.assertEqual(v.verdict, "MATCH")

    def test_english_verdict_field(self):
        v = parse_reasoner_output("VERDICT: YES\nCONFIDENCE: 0.7\nBECAUSE: both are SSNs")
        self.assertEqual(v.verdict, "MATCH")


if __name__ == "__main__":
    unittest.main()