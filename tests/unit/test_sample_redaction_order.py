"""Sample values must be masked before they are truncated.

v0.7.6 regression. ``_format_samples`` truncated every value to 32
characters, and truncation can slice a personal identifier into
something the redactor's patterns no longer match::

    bruno.henriques@synthetic-bank.example  ->  bruno.henriques@synthetic-bank.e

That fragment is still a recognisable mailbox, and it reached the
signed inference trail in clear while the three emails beside it in
the same field were masked. A browser run over the 1 GB EuroLLM GGUF
found it in an 850 KB log.

Truncating a secret is not anonymising it, and widening the redactor to
catch fragments is whack-a-mole. The fix is ordering: mask, then
truncate. A masked placeholder is short and meaningless, so slicing it
costs nothing and cannot leak anything.
"""

from __future__ import annotations

import re
import unittest

from mesh_silos.slm.reasoner import _format_samples

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
NIF = re.compile(r"\b\d{8}[A-Z]\b")
IBAN = re.compile(r"\bES\d{22}\b")

#: Identifiers the system prompt ships as its own few-shot examples.
#: They are in every prompt, contain nothing from the data under
#: analysis, and are what the model is being taught from. Derived from
#: the prompt itself rather than hard-coded, so they cannot drift.
def _prompt_examples() -> set[str]:
    import re as _re

    from mesh_silos.slm.reasoner import _SYSTEM_PROMPT

    found: set[str] = set()
    found.update(EMAIL.findall(_SYSTEM_PROMPT))
    found.update(NIF.findall(_SYSTEM_PROMPT))
    found.update(IBAN.findall(_SYSTEM_PROMPT))
    return found


_PROMPT_EXAMPLES = _prompt_examples()


class TestSamplesAreMaskedBeforeTruncated(unittest.TestCase):

    def test_a_long_email_cannot_survive_truncation(self):
        # 35 characters: past the 32-char limit the TLD used to be
        # sliced down to a single letter.
        long_mail = "bruno.henriques@synthetic-bank.example"
        self.assertGreater(len(long_mail), 32)
        out = _format_samples((long_mail,))
        self.assertFalse(
            EMAIL.search(out),
            f"a truncated mailbox survived into the prompt: {out!r}",
        )

    def test_no_identifier_survives_a_mixed_batch(self):
        out = _format_samples((
            "bruno.henriques@synthetic-bank.example",
            "ana.lopez@empresa.es",
            "user123@mail.co.uk",
            "12345678A",
            "ES7621000418401234560123",
            "12.345.678-A",
        ))
        self.assertFalse(EMAIL.search(out), out)
        self.assertFalse(NIF.search(out), out)
        self.assertFalse(IBAN.search(out), out)

    def test_non_personal_values_are_left_readable(self):
        """Over-redaction destroys the audit value of the entry."""
        out = _format_samples(("1500.00", "2300.00", "Madrid"))
        self.assertIn("1500.00", out)
        self.assertIn("Madrid", out)

    def test_masking_is_stable_across_calls(self):
        """The same value must produce the same pseudonym, or an auditor
        cannot tell whether two runs saw the same identifier."""
        a = _format_samples(("ana.lopez@empresa.es",))
        b = _format_samples(("ana.lopez@empresa.es",))
        self.assertEqual(a, b)

    def test_empty_input(self):
        self.assertEqual(_format_samples(()), "(sin muestras)")

    def test_prompt_built_end_to_end_carries_no_pii(self):
        """The whole prompt, not just the samples fragment.

        The few-shot block baked into the system prompt deliberately
        contains synthetic identifiers (``12345678A``, a dotted NIF, an
        IBAN) — they are the tool's own teaching examples, present in
        every prompt and containing nothing from the data under
        analysis. So the check looks only for values drawn from the
        columns, not for the examples.
        """
        from mesh_silos.slm.reasoner import build_reasoning_prompt
        secrets = (
            "bruno.henriques@synthetic-bank.example",
            "ana.lopez@empresa.es",
            "carlos@otro.example",
        )
        messages = build_reasoning_prompt(
            {"silo": "a", "asset": "t", "column": "email",
             "header": "email", "ctype": "email",
             "samples": secrets[:2]},
            {"silo": "b", "asset": "t", "column": "mail",
             "header": "mail", "ctype": "email",
             "samples": (secrets[2],)},
        )
        blob = repr(messages)
        for secret in secrets:
            self.assertNotIn(
                secret, blob,
                "a column value reached the prompt unredacted",
            )
        for pattern, kind in ((EMAIL, "email"), (NIF, "nif"), (IBAN, "iban")):
            hits = set(pattern.findall(blob))
            # Only the prompt's own synthetic teaching examples may
            # appear; nothing from the supplied columns.
            hits -= _PROMPT_EXAMPLES
            self.assertFalse(
                hits, f"{kind} from the data present in the prompt: {hits}",
            )


if __name__ == "__main__":
    unittest.main()