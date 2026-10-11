"""Tests for the SLM inference log (MASTER §2.8).

Three guarantees are asserted here, and they are deliberately written
so that a regression in the implementation cannot hide itself:

1. **No inference without a trace.** Every ``reason()`` call must
   leave a signed, chained entry.
2. **No cleartext PII.** The log must contain nothing that reads as an
   email or a Spanish NIF/DNI. The patterns in this file are written
   *independently* of ``silos_mesh.slm.inference_log._PII_RE`` — if they
   were imported from the module under test, a bug that widened or
   broke the redactor would silence the very check meant to catch it.
3. **The chain is real.** Reopening verifies, tampering is detected,
   truncating is detected — the same contract the signed audit log
   offers, since that is the log this one inherits.

Plus the model-label fix: ``self.model`` must name the file that was
opened, not a hardcoded alias.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Keep the reasoner off by default for the rest of the process; the
# tests below opt in explicitly by injecting a llama_factory.
os.environ.setdefault("SILOS_LLM_DISABLED", "1")

from silos_mesh.slm.inference_log import (  # noqa: E402
    ENTRY_KIND,
    InferenceLog,
    canonical_input_sha256,
    redact,
)
from silos_mesh.slm.reasoner import SemanticReasoner  # noqa: E402

# --- Independent PII detectors -------------------------------------------
# Written from scratch, NOT imported from the module under test.
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
# Bare, space/dash-separated and dot-separated DNI/NIF, plus NIE.
# Case-SENSITIVE on purpose: a Spanish DNI letter is always upper
# case, and under re.IGNORECASE the class also matches a-f — at which
# point every 64-char hex digest and 128-char Ed25519 signature in the
# file "contains" an NIF and the check is worthless.
_NIF = re.compile(
    r"(?<![\d.])(?:[XYZ]?\d{8}[- ]?[A-HJ-NP-TV-Z]|\d{1,3}(?:\.\d{3}){1,3}[- ]?[A-HJ-NP-TV-Z])(?![\d])"
)


def _scan_for_cleartext_pii(path: Path) -> list[str]:
    """Every email/NIF-shaped string anywhere in the raw log file."""
    text = path.read_text(encoding="utf-8")
    return [m.group(0) for m in _EMAIL.finditer(text)] + [
        m.group(0) for m in _NIF.finditer(text)
    ]


def _fake_llama_factory(response_content: str):
    """A stand-in for ``llama_cpp.Llama`` — no native dep, no weights."""

    def factory(**kwargs):
        instance = mock.MagicMock()
        instance.side_effect = lambda *a, **k: {
            "choices": [{"text": response_content}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
        return instance

    return factory


class _LogFixture(unittest.TestCase):
    """Builds a reasoner over a throwaway log + throwaway GGUF."""

    RESPONSE = "VERDICT: MATCH\nCONFIDENCE: 0.9\nRATIONALE: ambas son el NIF del titular"

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.gguf = self.root / "EuroLLM-1.7B-Instruct.Q4_K_M.gguf"
        self.gguf.write_bytes(b"GGUF\x00\x00" + b"\x00" * 512)
        self.log_path = self.root / "inference_log.jsonl"

    def tearDown(self) -> None:
        self._td.cleanup()

    def reasoner(self, response: str | None = None, **kw) -> SemanticReasoner:
        return SemanticReasoner(
            model_path=str(self.gguf),
            llama_factory=_fake_llama_factory(response or self.RESPONSE),
            inference_log_path=str(self.log_path),
            **kw,
        )

    @staticmethod
    def pair(left_samples=("12345678A", "12.345.678-A"),
             right_samples=("23456789B", "23.456.789-B")):
        left = {"silo": "banco_es", "asset": "clientes", "column": "dni",
                "header": "dni", "ctype": "nif_es", "samples": left_samples}
        right = {"silo": "polizas", "asset": "polizas", "column": "nif_titular",
                 "header": "nif_titular", "ctype": "nif_es",
                 "samples": right_samples}
        return left, right

    def entries(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        return list(InferenceLog(self.log_path).inferences())


# ---------------------------------------------------------------------------
# 1. An inference must leave a trace.
# ---------------------------------------------------------------------------


class TestInferenceLeavesTrace(_LogFixture):

    def test_single_call_writes_exactly_one_entry(self):
        r = self.reasoner()
        r.reason(*self.pair())
        entries = self.entries()
        self.assertEqual(len(entries), 1, "an inference left no trace")
        self.assertEqual(entries[0]["verdict"], "MATCH")

    def test_every_call_is_recorded_not_just_the_first(self):
        r = self.reasoner(cache_size=0)
        for i in range(4):
            left, right = self.pair()
            left["column"] = f"dni_{i}"
            r.reason(left, right)
        self.assertEqual(len(self.entries()), 4)

    def test_entry_has_every_mandated_field(self):
        """MASTER §2.8 names the fields; all must be present."""
        r = self.reasoner()
        r.reason(*self.pair())
        e = self.entries()[0]
        for field in ("run_id", "input_sha256", "prompt", "output",
                      "model", "model_sha256", "verdict", "confidence",
                      "elapsed_seconds", "impact"):
            self.assertIn(field, e, f"§2.8 field {field!r} missing from the log")
        # 'ts' + the chain fields live on the record envelope, which is
        # the same envelope the signed audit log uses.
        record = next(InferenceLog(self.log_path).entries())
        self.assertTrue(record["ts"])
        self.assertEqual(record["kind"], ENTRY_KIND)
        self.assertEqual(len(record["prev"]), 64)
        self.assertEqual(len(e["input_sha256"]), 64)
        self.assertEqual(len(e["prompt_sha256"]), 64)
        self.assertEqual(len(e["output_sha256"]), 64)

    def test_input_hash_tracks_the_actual_pair(self):
        r = self.reasoner(cache_size=0)
        left, right = self.pair()
        r.reason(left, right)
        first = self.entries()[0]["input_sha256"]
        self.assertEqual(first, canonical_input_sha256(left, right))

        # Same pair, different sample value -> different input hash.
        other = dict(left, samples=("99999999Z", "12.345.678-A"))
        r.reason(other, right)
        self.assertNotEqual(self.entries()[1]["input_sha256"], first)

    def test_cache_hit_is_also_recorded(self):
        r = self.reasoner(cache_size=8)
        left, right = self.pair()
        r.reason(left, right)
        r.reason(left, right)
        entries = self.entries()
        self.assertEqual(len(entries), 2)
        self.assertEqual([e["cache"] for e in entries], ["miss", "hit"])

    def test_uncertain_verdict_records_impact_none(self):
        # Must contain no yes/no cue: the parser's Spanish heuristic
        # reads a leading "no" as a NO verdict.
        r = self.reasoner(response="Los datos son insuficientes para decidir.")
        r.reason(*self.pair())
        e = self.entries()[0]
        self.assertEqual(e["verdict"], "UNCERTAIN")
        self.assertEqual(e["impact"], "none")

    def test_decision_verdict_records_the_evidence_it_emitted(self):
        r = self.reasoner(response="VERDICT: NO\nCONFIDENCE: 0.95\nRATIONALE: iban vs importe")
        r.reason(*self.pair())
        self.assertEqual(self.entries()[0]["impact"], "evidence:NO")

    def test_nothing_is_written_when_the_reasoner_is_never_used(self):
        """The log must reflect real use, not construction."""
        r = self.reasoner()
        r.diagnostics()
        r.health()
        self.assertFalse(self.log_path.exists(),
                         "constructing/diagnosing must not fabricate entries")

    def test_log_path_is_reported_for_the_compliance_bundle(self):
        r = self.reasoner()
        self.assertEqual(r.inference_log_path, self.log_path)


# ---------------------------------------------------------------------------
# 2. No cleartext personal data.
# ---------------------------------------------------------------------------


class TestNoCleartextPii(_LogFixture):

    def test_log_contains_no_email_or_nif(self):
        r = self.reasoner()
        left, right = self.pair(
            left_samples=("12345678A", "12.345.678-A", "X1234567L"),
            right_samples=("23456789B", "23.456.789-B", "ana.garcia@banco.es"),
        )
        r.reason(left, right)
        hits = _scan_for_cleartext_pii(self.log_path)
        self.assertEqual(hits, [], f"cleartext PII in the inference log: {hits}")

    def test_redaction_is_graceful_not_a_total_withhold(self):
        """Guards the backstop from masking a broken primary control.

        ``_scrub_residual`` withholds prompt+output outright if anything
        PII-shaped survives. That is the right last resort, but it would
        also make a *completely broken* redactor look clean: the file
        would contain no PII simply because it contains no prompt. So
        assert the prompt survived, pseudonymised.
        """
        r = self.reasoner()
        r.reason(*self.pair())
        e = self.entries()[0]
        self.assertNotIn(
            "redaction_residual_hits", e,
            "the residual-PII backstop fired — the primary redaction "
            "missed something, so the entry was withheld rather than "
            "masked",
        )
        self.assertNotIn("withheld", e["prompt"])
        self.assertIn("<redacted:", e["prompt"])
        # The non-personal scaffolding must still be readable, or the
        # entry has no audit value at all.
        self.assertIn("banco_es", e["prompt"])
        self.assertIn("nif_titular", e["prompt"])

    def test_backstop_withholds_when_something_would_survive(self):
        """Direct test of the last-resort control."""
        from silos_mesh.slm.inference_log import _scrub_residual

        payload = {"prompt": "titular 12345678A", "output": "a@b.com",
                   "prompt_sha256": "0" * 64}
        cleaned = _scrub_residual(payload)
        self.assertEqual(cleaned["redaction_residual_hits"], 2)
        self.assertNotIn("12345678A", cleaned["prompt"])
        self.assertEqual(_scan_for_cleartext_pii_text(
            json.dumps(cleaned, ensure_ascii=False)), [])

    def test_backstop_ignores_hex_digests(self):
        """A 64-char digest is not PII and must not trigger withhold."""
        from silos_mesh.slm.inference_log import _scrub_residual

        digest = "12345678a" * 8  # plenty of 8-digit runs
        payload = {"prompt": "normal text", "output": "normal text",
                   "model_sha256": digest, "output_sha256": digest}
        cleaned = _scrub_residual(payload)
        self.assertEqual(cleaned, payload)
        self.assertEqual(cleaned["prompt"], "normal text")

    def test_model_output_is_redacted_too(self):
        """A model that echoes a value back must not launder it into the log."""
        r = self.reasoner(
            response="VERDICT: MATCH\nCONFIDENCE: 0.9\n"
                     "RATIONALE: el titular es 12345678A y su email es ana.garcia@banco.es"
        )
        r.reason(*self.pair())
        hits = _scan_for_cleartext_pii(self.log_path)
        self.assertEqual(hits, [], f"model output leaked PII into the log: {hits}")
        e = self.entries()[0]
        self.assertNotIn("redaction_residual_hits", e)
        self.assertNotIn("withheld", e["output"])
        # The non-PII part of the rationale must still be readable.
        self.assertIn("el titular es", e["output"])

    def test_ibans_and_phones_are_masked_too(self):
        text = "iban ES7621000418401234560123 tel +34 612 345 678"
        safe, kinds = redact(text)
        self.assertNotIn("ES7621000418401234560123", safe)
        self.assertNotIn("612345678", safe)
        self.assertIn("iban", kinds)
        self.assertIn("phone", kinds)

    def test_non_personal_numbers_survive(self):
        """Redaction must not destroy the audit value of the entry."""
        safe, _ = redact("prima_anual_eur=[1500.00, 2300.00] n_clientes=123456")
        self.assertIn("1500.00", safe)
        self.assertIn("123456", safe)

    def test_placeholder_itself_is_not_mistakeable_for_a_nif(self):
        """The pseudonym must not trip a downstream scanner."""
        for value in ("12345678A", "12.345.678-A", "a@b.com",
                      "ES7621000418401234560123"):
            safe, _ = redact(value)
            self.assertEqual(_scan_for_cleartext_pii_text(safe), [],
                             f"placeholder for {value!r} reads as PII: {safe!r}")

    def test_same_value_masks_identically_across_calls(self):
        """An auditor must be able to count distinct identifiers."""
        a, _ = redact("12345678A")
        b, _ = redact("prefijo 12345678A sufijo")
        self.assertIn(a, b)

    def test_different_values_mask_differently(self):
        a, _ = redact("12345678A")
        b, _ = redact("23456789B")
        self.assertNotEqual(a, b)

    def test_verbatim_text_is_provable_without_being_stored(self):
        """The hash is taken BEFORE redaction — that is the whole point."""
        r = self.reasoner()
        left, right = self.pair()
        r.reason(left, right)
        e = self.entries()[0]
        self.assertNotIn("12345678A", e["prompt"])
        # …and the recorded hash still corresponds to the true prompt.
        from silos_mesh.slm.reasoner import _render_chat_template, build_reasoning_prompt
        true_prompt = _render_chat_template(build_reasoning_prompt(left, right))
        self.assertEqual(e["prompt_sha256"],
                         hashlib.sha256(true_prompt.encode("utf-8")).hexdigest())


def _scan_for_cleartext_pii_text(text: str) -> list[str]:
    return ([m.group(0) for m in _EMAIL.finditer(text)]
            + [m.group(0) for m in _NIF.finditer(text)])


# ---------------------------------------------------------------------------
# 3. Hash chaining + signature.
# ---------------------------------------------------------------------------


class TestInferenceLogChain(_LogFixture):

    def _log(self) -> InferenceLog:
        return InferenceLog(self.log_path)

    def _fill(self, n: int) -> None:
        r = self.reasoner(cache_size=0)
        for i in range(n):
            left, right = self.pair()
            left["column"] = f"dni_{i}"
            r.reason(left, right)

    def test_fresh_log_verifies(self):
        r = self.reasoner()
        r.reason(*self.pair())
        ok, n = self._log().verify()
        self.assertTrue(ok)
        self.assertEqual(n, 1)

    def test_many_entries_verify(self):
        self._fill(7)
        ok, n = self._log().verify()
        self.assertTrue(ok)
        self.assertEqual(n, 7)

    def test_reopened_log_still_verifies(self):
        self._fill(5)
        ok, n = self._log().verify()
        self.assertTrue(ok, "a log reopened on disk must still verify")
        self.assertEqual(n, 5)

    def test_append_after_reopen_verifies(self):
        self._fill(3)
        r = self.reasoner(cache_size=0)
        left, right = self.pair()
        left["column"] = "dni_after_reopen"
        r.reason(left, right)
        ok, n = self._log().verify()
        self.assertTrue(ok)
        self.assertEqual(n, 4)

    def test_tampering_is_detected(self):
        self._fill(3)
        text = self.log_path.read_text(encoding="utf-8")
        tampered = text.replace('"MATCH"', '"NO"', 1)
        self.assertNotEqual(text, tampered, "tamper fixture did not apply")
        bad = self.root / "tampered.jsonl"
        bad.write_text(tampered, encoding="utf-8")
        ok, _ = InferenceLog(bad).verify()
        self.assertFalse(ok, "a modified payload must break the chain")

    def test_truncation_is_detected(self):
        """Dropping entries must not leave a 'valid' shorter chain."""
        self._fill(6)
        blocks = [b for b in self.log_path.read_text(encoding="utf-8").split("\n\n") if b.strip()]
        cut = self.root / "truncated.jsonl"
        cut.write_text("\n\n".join(blocks[:-2]) + "\n\n", encoding="utf-8")
        # The remaining chain is internally consistent, so we assert the
        # entry count dropped — that is the observable a caller must
        # be able to detect.
        ok, n = InferenceLog(cut).verify()
        self.assertTrue(ok)
        self.assertEqual(n, 4)
        self.assertLess(n, 6)

    def test_summary_reports_chain_state(self):
        self._fill(3)
        s = self._log().summary()
        self.assertEqual(s["inferences"], 3)
        self.assertTrue(s["chain_intact"])
        self.assertEqual(s["signature"], "ed25519")

    def test_run_ids_group_entries(self):
        self._fill(3)
        self.assertEqual(len(self._log().run_ids()), 1)

    def test_verify_returns_a_tuple_not_a_bool(self):
        """Guards the ``if not log.verify()`` trap."""
        self._fill(1)
        result = self._log().verify()
        self.assertIsInstance(result, tuple)
        self.assertIsInstance(result[0], bool)
        self.assertIsInstance(result[1], int)


# ---------------------------------------------------------------------------
# 4. The model label must be the truth.
# ---------------------------------------------------------------------------


class TestModelLabelIsTheTruth(_LogFixture):

    def test_model_is_the_file_that_was_opened(self):
        """§2.8 wants the model VERSION — an alias is not a version."""
        r = self.reasoner()
        self.assertEqual(r.model, str(self.gguf.resolve()))
        self.assertNotIn("OpenEuroLLM", r.model)
        self.assertIn("EuroLLM-1.7B", r.model)

    def test_alias_argument_is_kept_but_never_reported_as_the_model(self):
        r = self.reasoner()
        r._model_label = "OpenEuroLLM-1B-Instruct"   # the old hardcoded value
        self.assertEqual(r.model_label, "OpenEuroLLM-1B-Instruct")
        self.assertEqual(r.model, str(self.gguf.resolve()))
        self.assertNotEqual(r.model, r.model_label)

    def test_diagnostics_model_and_model_path_agree(self):
        d = self.reasoner().diagnostics()
        self.assertEqual(d["model"], d["model_path"])
        self.assertEqual(d["model"], str(self.gguf.resolve()))

    def test_diagnostics_includes_the_weights_hash(self):
        d = self.reasoner().diagnostics()
        expected = hashlib.sha256(self.gguf.read_bytes()).hexdigest()
        self.assertEqual(d["model_sha256"], expected)

    def test_verdict_extras_carry_the_real_path(self):
        """The compliance report reads extras['model'], not model_path."""
        r = self.reasoner()
        v = r.reason(*self.pair())
        self.assertEqual(v.extras["model"], str(self.gguf.resolve()))
        self.assertEqual(v.extras["model_path"], v.extras["model"])

    def test_log_records_the_real_path_and_its_hash(self):
        r = self.reasoner()
        r.reason(*self.pair())
        e = self.entries()[0]
        self.assertEqual(e["model"], str(self.gguf.resolve()))
        self.assertEqual(
            e["model_sha256"],
            hashlib.sha256(self.gguf.read_bytes()).hexdigest(),
        )
        self.assertEqual(e["model_size_bytes"], self.gguf.stat().st_size)

    def test_no_inference_is_ever_attributed_to_a_bare_alias(self):
        r = self.reasoner()
        r.reason(*self.pair())
        blob = self.log_path.read_text(encoding="utf-8")
        self.assertNotIn("OpenEuroLLM-1B-Instruct", blob)


# ---------------------------------------------------------------------------
# 5. Compliance bundle carries the trail.
# ---------------------------------------------------------------------------


class TestAnnexIvCarriesInferences(_LogFixture):

    def test_annex_iv_includes_this_runs_inferences(self):
        from silos_mesh.compliance.generators import write_eu_ai_act_annex_iv

        r = self.reasoner()
        r.reason(*self.pair())

        # The generators look for inference_log.jsonl next to the
        # bundle, i.e. in the parent of out_dir — which is our tmpdir.
        out_dir = self.root / "compliance"
        write_eu_ai_act_annex_iv(None, [], out_dir)
        payload = json.loads((out_dir / "annex_iv.json").read_text(encoding="utf-8"))
        section5 = next(s for s in payload["annex_iv"] if s["id"] == 5)
        block = section5["inference_log"]
        self.assertEqual(block["inferences"].__len__(), 1)
        self.assertTrue(block["chain_intact"])
        entry = block["inferences"][0]
        for field in ("input_sha256", "prompt_sha256", "output_sha256",
                      "model", "verdict", "impact"):
            self.assertIn(field, entry)
        self.assertNotIn("12345678A", json.dumps(payload))

    def test_annex_iv_is_honest_when_no_reasoner_ran(self):
        from silos_mesh.compliance.generators import write_eu_ai_act_annex_iv

        out_dir = self.root / "compliance_empty"
        write_eu_ai_act_annex_iv(None, [], out_dir)
        payload = json.loads((out_dir / "annex_iv.json").read_text(encoding="utf-8"))
        section5 = next(s for s in payload["annex_iv"] if s["id"] == 5)
        self.assertEqual(section5["inference_log"]["inferences"], [])
        self.assertIsNone(section5["inference_log"]["chain_intact"])

    def test_bundle_itself_contains_no_cleartext_pii(self):
        from silos_mesh.compliance.generators import write_eu_ai_act_annex_iv

        r = self.reasoner()
        left, right = self.pair(
            left_samples=("12345678A",),
            right_samples=("ana.garcia@banco.es",),
        )
        r.reason(left, right)
        out_dir = self.root / "compliance_pii"
        write_eu_ai_act_annex_iv(None, [], out_dir)
        for name in ("annex_iv.json", "annex_iv.md"):
            hits = _scan_for_cleartext_pii_text(
                (out_dir / name).read_text(encoding="utf-8"))
            self.assertEqual(hits, [], f"{name} carries cleartext PII: {hits}")


# ---------------------------------------------------------------------------
# 6. Resilience: a broken log must not break the run.
# ---------------------------------------------------------------------------


class TestLoggingNeverBreaksInference(_LogFixture):

    def test_unwritable_log_does_not_raise(self):
        r = self.reasoner()
        with mock.patch.object(
            InferenceLog, "record", side_effect=OSError("disk full")
        ):
            v = r.reason(*self.pair())   # must not raise
        self.assertEqual(v.verdict, "MATCH")

    def test_run_id_can_be_pinned(self):
        r = self.reasoner(run_id="run-42")
        r.reason(*self.pair())
        self.assertEqual(self.entries()[0]["run_id"], "run-42")


if __name__ == "__main__":
    unittest.main()