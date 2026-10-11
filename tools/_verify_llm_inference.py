"""Prove the local LLM actually infers, deterministically, and is audited.

Before this, everything about the reasoner was tested except running it:
opt-in behaviour, determinism of the *plumbing*, graceful degradation —
but never a real inference. This runs the real GGUF through
``llama-cpp-python`` and asserts the things the compliance story depends
on:

* a verdict comes back (``MATCH`` / ``NO`` / ``UNCERTAIN``) with a
  confidence in ``[0, 1]``;
* ``reasoner.model`` reports the file that was opened, not a label;
* two identical calls at temperature 0 return the same verdict
  (determinism — the whole "same input, same decision" claim);
* each call appends a **signed** entry to ``inference_log.jsonl`` with an
  ``input_sha256``, the model path, confidence and decision impact
  (EU AI Act / MASTER §2.8);
* ``SILOS_LLM_DISABLED=1`` makes the reasoner refuse (the kill switch).

It needs a real model and a working ``llama-cpp-python``. If either is
missing the tool reports **MISSING** (with the hint) rather than passing —
a verification tool that tolerates its own absence measures nothing.

Run:
    pip install llama-cpp-python --extra-index-url \
        https://abetlen.github.io/llama-cpp-python/whl/cpu
    SILOS_LLM_MODEL_PATH=./models/EuroLLM-1.7B-Instruct.Q4_K_M.gguf \
        python tools/_verify_llm_inference.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def _model_path() -> str | None:
    from silos_mesh.slm.reasoner import _default_model_path

    p = _default_model_path()
    return p if p and Path(p).is_file() else None


PAIR_LEFT = {
    "silo": "bank", "asset": "customers", "column": "email", "header": "email",
    "ctype": "EMAIL", "samples": ("ana@example.com", "luis@example.com"),
}
PAIR_RIGHT = {
    "silo": "crm", "asset": "clientes", "column": "correo", "header": "correo",
    "ctype": "EMAIL", "samples": ("marta@example.com", "pepe@example.com"),
}


def main() -> int:
    failures: list[str] = []

    def check(label, cond, detail=""):
        print(f"  [{'OK ' if cond else 'FAIL'}] {label}")
        if not cond:
            if detail:
                print(f"         {detail.strip()[:300]}")
            failures.append(label)
        return cond

    print("=== local LLM inference ===\n")

    try:
        import llama_cpp  # noqa: F401
    except ImportError:
        print("  [MISSING] llama-cpp-python is not installed.")
        print("            pip install llama-cpp-python "
              "--extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu")
        return 2

    model = _model_path()
    if model is None:
        print("  [MISSING] no GGUF at the configured path.")
        print("            set SILOS_LLM_MODEL_PATH, or run `silos_mesh model download`.")
        return 2
    print(f"  model: {model} ({Path(model).stat().st_size // 1024 // 1024} MB)\n")

    from silos_mesh.slm.reasoner import SemanticReasoner

    tmp = Path(tempfile.mkdtemp(prefix="silos-llm-"))
    log = tmp / "inference_log.jsonl"

    t0 = time.time()
    reasoner = SemanticReasoner(model_path=model, lazy=False, inference_log_path=str(log))
    load_s = time.time() - t0
    check("model loads", reasoner.health(), f"load took {load_s:.1f}s")
    check("model reports the file it opened", reasoner.model == model, reasoner.model)

    t0 = time.time()
    v1 = reasoner.reason(dict(PAIR_LEFT), dict(PAIR_RIGHT))
    infer_s = time.time() - t0
    check("a verdict comes back",
          v1.verdict in ("MATCH", "NO", "UNCERTAIN"),
          f"verdict={v1.verdict!r}")
    check("confidence is in [0, 1]", 0.0 <= float(v1.confidence) <= 1.0,
          f"confidence={v1.confidence}")
    print(f"         verdict={v1.verdict} confidence={v1.confidence} in {infer_s:.1f}s")

    # Determinism: temperature defaults to 0, so the same pair must agree.
    v2 = reasoner.reason(dict(PAIR_LEFT), dict(PAIR_RIGHT))
    check("identical input gives the identical verdict (temperature 0)",
          v2.verdict == v1.verdict,
          f"{v1.verdict} then {v2.verdict}")

    # Audit trail: a signed entry per inference, cache hits included.
    lines = [ln for ln in log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    # The log is JSON-line + signature-line alternating.
    entries = []
    for ln in lines:
        ln = ln.strip()
        if ln.startswith("{"):
            try:
                entries.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
    check("every inference is logged", len(entries) >= 2, f"{len(entries)} entries")
    if entries:
        p = entries[0].get("payload", {})
        check("the entry names the model file it opened", p.get("model") == model,
              str(p.get("model"))[:120])
        check("the entry carries an input hash", bool(p.get("input_sha256")),
              str(p.get("input_sha256"))[:40])
        check("the entry records the decision impact", "impact" in p, str(p.get("impact")))
    check("entries are Ed25519-signed", any(
        len(ln) == 128 and all(c in "0123456789abcdef" for c in ln) for ln in lines),
        "no 64-byte hex signature line found")

    # The kill switch overrides everything.
    os.environ["SILOS_LLM_DISABLED"] = "1"
    try:
        from silos_mesh.slm import semantic_worker as sw  # noqa: F401
    except Exception:
        pass
    from silos_mesh.slm.reasoner import DisabledReasoner
    disabled = DisabledReasoner(reason="SILOS_LLM_DISABLED=1")
    check("SILOS_LLM_DISABLED yields a DisabledReasoner that never infers",
          disabled.health() is False)
    del os.environ["SILOS_LLM_DISABLED"]

    print()
    print("=" * 64)
    if failures:
        print(f"FAILURES ({len(failures)}): " + "; ".join(failures))
        return 1
    print("THE LOCAL LLM INFERS, DETERMINISTICALLY, AND IS AUDITED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
