"""Force a stub reasoner so a CLI run needs no GGUF file.

Activated only when ``SILOS_STUB_REASONER=1`` is set, which only
``tools/_verify_outdir_pinning.py`` does. It is inert otherwise, so a
normal run always constructs the real reasoner.
"""

import os

if os.environ.get("SILOS_STUB_REASONER") == "1":
    from .slm import reasoner as _r

    class _StubReasoner:
        """A SemanticReasoner stand-in with the same surface."""

        model_path = "stub.gguf"

        def reason(self, left, right):
            return _r.SemanticVerdict(
                verdict="MATCH",
                confidence=0.93,
                rationale="stub reasoner for the out-dir pinning check",
                elapsed_seconds=0.01,
                raw_output="VERDICT: MATCH\nCONFIDENCE: 0.93",
                extras={"stub": True},
            )

        def health(self):
            return True

        def diagnostics(self):
            return {
                "ready": True,
                "reason": None,
                "hint": None,
                "model_path": self.model_path,
                "model_present": True,
            }

        def diagnostics_report(self):
            return "stub reasoner"

    _r.make_default_reasoner = lambda *a, **k: _StubReasoner()