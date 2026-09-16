"""Unit tests for the semantic reasoner client + parser + worker.

The reasoner talks to a local llama.cpp server via HTTP. We mock the
HTTP layer with ``urllib.request`` patching and test the parser
end-to-end. ``SemanticWorker`` is exercised against a fake reasoner
that returns canned verdicts.
"""

from __future__ import annotations

import io
import json
import os
import unittest
from unittest import mock

# Disable the LLM server during the test process so the worker
# uses the DisabledReasoner by default.
os.environ.setdefault("SILOS_LLM_DISABLED", "1")

from silos.core import CType, DistSignature, EvidenceType, PII
from silos.matching.workers.base import ColumnMeta
from silos.matching.workers.semantic_worker import SemanticWorker
from silos.slm.reasoner import (
    DisabledReasoner, ReasonerUnavailable, SemanticReasoner,
    SemanticVerdict, VALID_VERDICTS, build_reasoning_prompt,
    parse_reasoner_output,
)


def _sig(ctype: CType = CType.NAME, samples=("Ana", "Bruno", "Carla")) -> DistSignature:
    return DistSignature(
        n=3, n_null=0, n_uniq_estimate=3, lang=None,
        pii=PII.NONE, ctype=ctype, sample_redacted=samples,
    )


def _meta(silo: str, asset: str, col: str, header: str,
          ctype: CType = CType.NAME) -> ColumnMeta:
    from silos.connectors.base import SiloAsset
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
        self.assertEqual(v.confidence, 0.5)
        self.assertEqual(v.rationale, "")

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
        # User prompt mentions both silos.
        self.assertIn("banco_es", msgs[1]["content"])
        self.assertIn("polizas", msgs[1]["content"])

    def test_prompt_redacts_long_samples(self):
        msgs = build_reasoning_prompt(
            {"silo": "a", "asset": "t", "column": "x", "header": "x",
             "ctype": "name", "samples": ("a" * 200,)},
            {"silo": "b", "asset": "t", "column": "y", "header": "y",
             "ctype": "name", "samples": ("b" * 200,)},
        )
        # Samples are truncated to 32 chars in the prompt.
        self.assertNotIn("a" * 200, msgs[1]["content"])
        self.assertIn("a" * 32, msgs[1]["content"])


class TestDisabledReasoner(unittest.TestCase):

    def test_health_is_false(self):
        self.assertFalse(DisabledReasoner().health())

    def test_reason_returns_uncertain(self):
        v = DisabledReasoner().reason({}, {})
        self.assertEqual(v.verdict, "UNCERTAIN")
        self.assertEqual(v.confidence, 0.0)


class TestSemanticReasonerHTTP(unittest.TestCase):

    def test_unreachable_raises_reasoner_unavailable(self):
        r = SemanticReasoner(base_url="http://127.0.0.1:1")  # nothing listens on :1
        with self.assertRaises(ReasonerUnavailable):
            r.reason({"silo": "a", "asset": "t", "column": "x", "header": "x",
                      "ctype": "name", "samples": ()},
                     {"silo": "b", "asset": "t", "column": "y", "header": "y",
                      "ctype": "name", "samples": ()})

    def test_health_returns_false_when_unreachable(self):
        r = SemanticReasoner(base_url="http://127.0.0.1:1")
        self.assertFalse(r.health())

    def test_successful_response_is_parsed(self):
        body = json.dumps({
            "choices": [{
                "message": {
                    "content": "VERDICT: MATCH\nCONFIDENCE: 0.83\nRATIONALE: ambos son DNI"
                }
            }]
        }).encode("utf-8")

        fake_resp = mock.MagicMock()
        fake_resp.__enter__.return_value.read.return_value = body
        fake_resp.__enter__.return_value.status = 200

        with mock.patch("urllib.request.urlopen", return_value=fake_resp):
            r = SemanticReasoner(base_url="http://127.0.0.1:9999")
            v = r.reason(
                {"silo": "a", "asset": "t", "column": "x", "header": "x",
                 "ctype": "name", "samples": ()},
                {"silo": "b", "asset": "t", "column": "y", "header": "y",
                 "ctype": "name", "samples": ()},
            )
        self.assertEqual(v.verdict, "MATCH")
        self.assertAlmostEqual(v.confidence, 0.83)
        self.assertIn("DNI", v.rationale)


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

    def test_uncertain_emits_neutral_score(self):
        fake = self._FakeReasoner("UNCERTAIN", 0.5, "no estoy seguro")
        w = SemanticWorker(reasoner=fake)
        a = _meta("banco_es", "clientes", "x", "x")
        b = _meta("asegurados", "t", "y", "y")
        evs = list(w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertAlmostEqual(evs[0].score, 0.5)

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


if __name__ == "__main__":
    unittest.main()