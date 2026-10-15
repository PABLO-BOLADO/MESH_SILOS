"""Semantic reasoner — in-process llama-cpp-python inference.

The SILOS orchestrator exposes six algorithmic workers (Identifier,
Distribution, Temporal, Lateral, Structural, Embedding) that produce
candidate pairs and a first-pass promotion. Some pairs remain
ambiguous (e.g. a "party_id" column in silo A vs an "asegurado_key"
column in silo B). For those, the orchestrator asks a *semantic
reasoner* — a small European LLM that decides whether the two
columns refer to the same real-world entity.

This module loads the model **in-process** via ``llama-cpp-python`` —
no external server, no shell-out. Everything (orchestrator, profiler,
model) lives in the same Python process; the SILOS one-click installer
bundles them.

Design choices
--------------
* **Smallest viable model**: ``OpenEuroLLM-1B-Instruct`` (EuroHPC).
  Quantized Q4_K_M ~= 700 MB. Runs on any 8 GB-RAM corporate laptop
  via llama.cpp's pure-CPU backend. No DeepSeek, no Qwen, no US
  closed-source model.
* **Self-contained**: the model weights live under
  ``$SILOS_LLM_MODEL_PATH`` (default ``./models/...gguf``); if the file
  isn't there we raise :class:`ReasonerUnavailable`. No HTTP, no
  ``llama-server`` binary.
* **Graceful degradation**: if the model can't be loaded, the client
  raises :class:`ReasonerUnavailable`. The orchestrator catches it
  and falls back to algorithmic-only promotion. The constructor
  accepts ``lazy=False`` so callers can choose when to spend the
  load-time cost (typically once per process, in a thread).
* **Constrained output**: the prompt asks for one of three tokens
  (``MATCH`` / ``NO`` / ``UNCERTAIN``) plus a one-line rationale,
  parsed deterministically. We never trust free-form text.
* **Air-gap safe**: model loading reads only from disk; inference is
  pure CPU. No outbound network. The existing ``socket.create_connection``
  air-gap guard in :mod:`silos_mesh.cli` still applies to the launcher.
"""

from __future__ import annotations

import glob
import logging
import os
import re
import sys
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .inference_log import (
    InferenceLog,
    canonical_input_sha256,
    default_log_path,
    sha256_file,
)

logger = logging.getLogger(__name__)


class ReasonerUnavailable(Exception):
    """The semantic reasoner model can't be loaded."""


class ReasonerError(Exception):
    """The reasoner returned an unexpected response."""


# ---------------------------------------------------------------------------
# Failure classification (v0.6.0).
#
# The most common "the LLM is broken" report on a fresh machine is
# actually "an optional native dependency is not installed". These
# helpers turn a raw exception string into something an operator can
# act on.
# ---------------------------------------------------------------------------


def _classify_failure(detail: str) -> str:
    d = detail.lower()
    if "llama_cpp" in d:
        if "no module named" in d:
            return "llama_cpp_not_installed"
        if "not supported for this operating system" in d:
            return "llama_cpp_no_wheel"
        return "llama_cpp_not_installed"
    if "cmake" in d:
        return "build_toolchain_missing"
    if "gguf model not found" in d or "model not found" in d:
        return "model_file_missing"
    return "model_load_failed"


def _hint_for(detail: str) -> Optional[str]:
    reason = _classify_failure(detail)
    if reason == "llama_cpp_not_installed":
        return (
            "install with 'pip install llama-cpp-python' (needs CMake "
            "+ a C compiler). SILOS still runs without it; only the "
            "semantic worker is skipped."
        )
    if reason == "llama_cpp_no_wheel":
        return (
            "no prebuilt wheel for this Python/OS combination; use a "
            "supported Python version or build from source with CMake "
            "+ a C toolchain."
        )
    if reason == "build_toolchain_missing":
        return "CMake and a C compiler are required to build llama-cpp-python from source."
    if reason == "model_file_missing":
        return "place the GGUF at the configured path or set $SILOS_LLM_MODEL_PATH; see tools/download_model.py."
    return None


# ---------------------------------------------------------------------------
# Result types.
# ---------------------------------------------------------------------------

VERDICT_MATCH = "MATCH"
VERDICT_NO = "NO"
VERDICT_UNCERTAIN = "UNCERTAIN"

VALID_VERDICTS = {VERDICT_MATCH, VERDICT_NO, VERDICT_UNCERTAIN}


@dataclass
class SemanticVerdict:
    """One reasoner call's output."""

    verdict: str  # MATCH | NO | UNCERTAIN
    confidence: float  # [0.0, 1.0]
    rationale: str
    elapsed_seconds: float = 0.0
    raw_output: str = ""
    extras: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "confidence": self.confidence,
            "rationale": self.rationale,
            "elapsed_seconds": self.elapsed_seconds,
        }


# ---------------------------------------------------------------------------
# Prompt construction.
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = (
    "Eres un analista de datos estricto. Tu única tarea es decidir si dos columnas "
    "representan el mismo concepto del mundo real (ej. dos formatos del mismo DNI).\n\n"
    "Responde EXACTAMENTE con este formato de tres líneas, sin texto antes ni después:\n"
    "VERDICT: MATCH\n"
    "CONFIDENCE: 0.85\n"
    "RATIONALE: ambas son el DNI del titular\n\n"
    "Donde:\n"
    "  - VERDICT es MATCH si son el mismo concepto, NO si no lo son, "
    "UNCERTAIN si no estás seguro.\n"
    "  - CONFIDENCE es un número entre 0.0 y 1.0.\n"
    "  - RATIONALE es una frase corta en español justificando el veredicto.\n\n"
    "A continuación dos ejemplos completos:\n\n"
    "EJEMPLO 1:\n"
    "Columna A: banco_es.clientes.dni (nif_es) muestras [12345678A, 23456789B]\n"
    "Columna B: polizas.polizas.nif_titular (nif_es) "
    "muestras [12.345.678-A, 23.456.789-B]\n"
    "¿Son el mismo concepto?\n"
    "VERDICT: MATCH\n"
    "CONFIDENCE: 0.9\n"
    "RATIONALE: ambas son el NIF español del titular\n\n"
    "EJEMPLO 2:\n"
    "Columna A: banco_es.clientes.iban (iban_es) "
    "muestras [ES7621000418401234560123]\n"
    "Columna B: polizas.polizas.prima_anual_eur (money_eur) "
    "muestras [1500.00, 2300.00]\n"
    "¿Son el mismo concepto?\n"
    "VERDICT: NO\n"
    "CONFIDENCE: 0.95\n"
    "RATIONALE: IBAN es cuenta bancaria, prima es importe monetario de la póliza\n\n"
    "EJEMPLO 3:\n"
    "Columna A: salud_publica.pacientes.cip (sip_es) "
    "muestras [SIP-A12345678]\n"
    "Columna B: banco_es.clientes.dni (nif_es) "
    "muestras [12345678A]\n"
    "¿Son el mismo concepto?\n"
    "VERDICT: NO\n"
    "CONFIDENCE: 0.9\n"
    "RATIONALE: SIP es código de identificación sanitaria, "
    "DNI es documento nacional de identidad, son identificadores distintos\n\n"
    "Ahora tu turno. Responde solo con las tres líneas del formato, "
    "sin explicaciones adicionales."
)


def _format_samples(samples: tuple, n: int = 5) -> str:
    """Render sample values for the prompt, safely.

    v0.7.6 — this truncated every value to 32 characters *before* the
    inference-log redactor ever saw the prompt. Truncation can slice a
    personal identifier into something the redactor's patterns no
    longer match: ``bruno.henriques@synthetic-bank.example`` became
    ``bruno.henriques@synthetic-bank.e``, a still recognisable mailbox
    that reached the signed trail in clear while the three emails
    beside it were masked. Truncating a secret is not anonymising it,
    and widening the redactor to catch fragments would be whack-a-mole.

    The truncation is kept, because the prompt should stay small — but
    it now happens *after* the value has been masked. A masked
    placeholder is short and meaningless, so slicing it costs nothing
    and cannot leak anything.
    """
    if not samples:
        return "(sin muestras)"
    out = []
    for raw in samples[:n]:
        s = str(raw)
        # Mask first, truncate second. Never the other way round.
        try:
            from .inference_log import redact

            s, _hits = redact(s)
        except Exception:
            # Redaction must never break inference; fall back to a
            # shape that cannot be a real identifier either way.
            s = f"<sample:{len(s)} chars>"
        if len(s) > 32:
            s = s[:32]
        out.append(s)
    return ", ".join(out)


def build_reasoning_prompt(left: dict, right: dict) -> list[dict]:
    """Build the chat messages for a pair decision.

    ``left`` and ``right`` are dicts with at least::

        {"silo": str, "asset": str, "column": str, "header": str,
         "ctype": str, "samples": tuple}
    """
    user = (
        f"Columna A: silo={left['silo']} tabla={left['asset']} "
        f"columna={left['column']} tipo={left['ctype']} "
        f"muestras=[{_format_samples(left.get('samples', ()))}]\n"
        f"Columna B: silo={right['silo']} tabla={right['asset']} "
        f"columna={right['column']} tipo={right['ctype']} "
        f"muestras=[{_format_samples(right.get('samples', ()))}]\n\n"
        f"¿Son el mismo concepto?"
    )
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


def _render_chat_template(messages: list[dict]) -> str:
    """Render EuroLLM-style chat template (plain-text "system\\n...\\nuser\\n...\\nassistant\\n").

    The GGUF metadata ``tokenizer.chat_template`` for EuroLLM is a
    Jinja template that produces exactly this shape. We don't depend
    on llama-cpp-python's auto-template because it ships a ChatML
    template that doesn't match this model's tokens — which leads to
    empty completions.

    Layout::

        system
        <system_message>
        user
        <user_message>
        assistant
    """
    parts: list[str] = []
    sys_msg = ""
    for m in messages:
        if m["role"] == "system":
            sys_msg = m["content"]
    if sys_msg:
        parts.append(f"system\n{sys_msg}")
    for m in messages:
        if m["role"] == "user":
            parts.append(f"user\n{m['content']}")
    parts.append("assistant\n")
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# Output parsing — strict, deterministic.
# ---------------------------------------------------------------------------

_VERDICT_RE = re.compile(
    r"\b(VERDICT|RESPUESTA|ANSWER|JUDGEMENT|JUDGMENT)\s*[:=]?\s*(MATCH|NO|UNCERTAIN|SI|YES|UNSURE)\b", re.IGNORECASE
)
_CONF_RE = re.compile(r"\b(CONFIDENCE|CONFIANZA)\s*:\s*([0-9]*\.?[0-9]+)", re.IGNORECASE)
_RATIONALE_RE = re.compile(
    r"\b(RATIONALE|EXPLICACI[ÓO]N|JUSTIFICACI[ÓO]N|RAZ[ÓO]N|BECAUSE|WHY)\s*:?\s*(.+)", re.IGNORECASE
)
# Heuristic fallback over natural-language answers (Spanish + English + Portuguese).
_YES_RE = re.compile(
    r"\b(s[íi] son lo mismo|son lo mismo|es el mismo|es la misma|son la misma|"
    r"son iguales|es igual|mismo concepto|misma persona|es el mismo campo|"
    r"coinciden|corresponden al mismo|representan lo mismo|"
    r"s[íi]\b|yes\b|"
    r"they are the same|they match|they refer to the same|same concept|"
    r"same field|same entity|same person|correspond to the same|"
    r"s[ãa]o o mesmo|mesmo conceito|s[ãa]o iguais|s[ãa]o a mesma|"
    r"^\s*MATCH\b)\b",
    re.IGNORECASE | re.MULTILINE,
)
_NO_RE = re.compile(
    r"\b(no son lo mismo|no es lo mismo|no coinciden|no son iguales|"
    r"son diferentes|distintos?|no representan|no se refieren|"
    r"^\s*NO\b|never|"
    r"they are different|they don't match|they do not match|"
    r"different concepts?|not the same|distinct fields?|different fields?|"
    r"n[ãa]o s[ãa]o o mesmo|n[ãa]o s[ãa]o iguais|s[ãa]o diferentes)\b",
    re.IGNORECASE | re.MULTILINE,
)


def parse_reasoner_output(raw: str) -> SemanticVerdict:
    """Extract verdict / confidence / rationale from a model reply.

    Three layers of fallback (most → least preferred):

    1. **First-paragraph heuristic**: small models emit a status token
       then a long contradictory explanation. We extract only the
       first paragraph (the part the model "intended") and apply
       sentence-level Spanish natural-language heuristics. For a
       1.7 B model the natural language is *far* more reliable than
       the strict format token.
    2. Strict ``VERDICT: MATCH|NO|UNCERTAIN`` token from the first
       paragraph.
    3. ``UNCERTAIN`` so the orchestrator keeps the pair as
       CANDIDATE_LIKELY (no silent promotion to MATCH).
    """
    body = raw.strip()
    body = re.sub(r"<[^>]+>", "", body)  # strip <|...|>

    # Truncate to the first paragraph — anything after the first blank
    # line (or after 280 chars) is almost always a confused restatement.
    paragraphs = re.split(r"\n\s*\n", body, maxsplit=1)
    first = paragraphs[0].strip()
    first = first[:280]

    conf_m = _CONF_RE.search(first)
    rat_m = _RATIONALE_RE.search(first)

    # Sentence-level heuristic on the first paragraph.
    sentences = re.split(r"(?<=[.!?\n])\s+", first)
    verdict = VERDICT_UNCERTAIN
    for sent in sentences:
        if not sent:
            continue
        s = sent.lower()
        yes = bool(_YES_RE.search(sent))
        no = bool(_NO_RE.search(sent))
        # If a sentence starts with "No, ..." or contains "no son",
        # it's a NO even if "mismo" appears later.
        starts_no = s.lstrip().startswith(("no,", "no.", "no "))
        if no and (
            starts_no
            or "no son" in s
            or "no coincide" in s
            or "no es lo mismo" in s
            or "diferente" in s
            or "no son iguales" in s
        ):
            verdict = VERDICT_NO
            break
        if yes and not no:
            verdict = VERDICT_MATCH
            break
        if no and not yes:
            verdict = VERDICT_NO
            break

    # Only consult the strict VERDICT token if the heuristic was
    # ambiguous — small models echo a MATCH token before explaining
    # "No, they are not..." so the heuristic should win when it
    # finds a clear cue.
    if verdict == VERDICT_UNCERTAIN:
        verdict_m = _VERDICT_RE.search(first)
        if verdict_m:
            verdict_raw = verdict_m.group(2).upper()
            verdict_map = {"SI": VERDICT_MATCH, "YES": VERDICT_MATCH}
            verdict = verdict_map.get(verdict_raw, verdict_raw)
            if verdict not in VALID_VERDICTS:
                verdict = VERDICT_UNCERTAIN

    try:
        confidence = float(conf_m.group(2)) if conf_m else 0.7
    except (ValueError, IndexError):
        confidence = 0.7
    confidence = max(0.0, min(1.0, confidence))

    rationale = ""
    if rat_m:
        try:
            rationale = rat_m.group(2).strip()
        except IndexError:
            rationale = rat_m.group(1).strip()
        rationale = re.split(r"\bVERDICT\s*:", rationale, maxsplit=1)[0].strip()
    if not rationale:
        # Fall back to the first sentence of the first paragraph.
        rationale = sentences[0][:240].strip() if sentences else first[:240]
    return SemanticVerdict(
        verdict=verdict,
        confidence=confidence,
        rationale=rationale[:280],
        raw_output=raw,
    )


# ---------------------------------------------------------------------------
# llama-cpp-python wrapper.  In-process, no HTTP.
# ---------------------------------------------------------------------------


def _default_model_path() -> str:
    """Resolve the model path in priority order:

    1. ``$SILOS_LLM_MODEL_PATH`` (explicit override).
    2. PyInstaller's ``sys._MEIPASS/models/*.gguf`` (the bundled
       single-binary installer places the model here).
    3. The exact filenames below, including the ``SILOS_``-prefixed
       one the repository actually ships
       (``models/SILOS_EuroLLM-1.7B-Instruct.Q4_K_M.gguf``).
    4. **Any** ``*.gguf`` under ``./models`` (or ``$SILOS_DATA_ROOT/models``),
       chosen deterministically, as a last resort.

    Why step 4 exists
    -----------------
    The resolver used to check only a fixed list of exact names, and
    the shipped file is ``SILOS_EuroLLM-1.7B-Instruct.Q4_K_M.gguf`` —
    a name that was *not* on that list. So ``silos weave --with-llm``
    reported the model as missing on a checkout that had it, for a
    filename the resolver had never learned. A fixed-name match means
    every future rename silently re-breaks discovery; a glob that is
    only reached after the exact names fail cannot shadow a pinned
    choice, and turns "the file is right there but the code cannot see
    it" into something that cannot recur. ``sorted`` keeps the result
    deterministic when a models/ directory holds several GGUFs.
    """
    env = os.environ.get("SILOS_LLM_MODEL_PATH", "").strip()
    if env:
        return env
    # Model baked into the package by `tools/vendor_llm_engine.py`. A
    # self-contained build put it here precisely so no download is needed;
    # it is checked before any ./models lookup.
    _here = os.path.dirname(os.path.abspath(__file__))
    _baked = sorted(glob.glob(os.path.join(_here, "engine", "model", "*.gguf")))
    if _baked:
        return _baked[0].replace("\\", "/")
    meipass = getattr(sys, "_MEIPASS", None)
    candidates = [
        # The name this repository ships. Listed first so a checkout
        # intended for the shipped model always resolves to it.
        "./models/SILOS_EuroLLM-1.7B-Instruct.Q4_K_M.gguf",
        "./models/EuroLLM-1.7B-Instruct.Q4_K_M.gguf",
        "./models/eurollm-1.7b-instruct.q4_k_m.gguf",
        "./models/OpenEuroLLM-1B-Instruct.Q4_K_M.gguf",
        "./models/openEuroLLM-1B-Instruct.Q4_K_M.gguf",
        "./models/OpenEuroLLM-1B-Instruct.q4_k_m.gguf",
        "./models/model.gguf",
    ]
    if meipass:
        for c in candidates:
            bundled = os.path.join(meipass, c.lstrip("./"))
            if os.path.isfile(bundled):
                return bundled
        # PyInstaller bundle: the model is copied under ``models/`` at
        # the archive root.
        bundled_glob = sorted(glob.glob(os.path.join(meipass, "models", "*.gguf")))
        if bundled_glob:
            return bundled_glob[0]
    for c in candidates:
        if os.path.isfile(c):
            return c
    # Last resort: any GGUF in ./models, deterministic order.
    local_glob = sorted(glob.glob(os.path.join("models", "*.gguf")))
    if local_glob:
        return local_glob[0].replace("\\", "/")
    data_root = os.environ.get("SILOS_DATA_ROOT", "")
    if data_root:
        for c in candidates:
            full = os.path.join(data_root, c.lstrip("./"))
            if os.path.isfile(full):
                return full
        root_glob = sorted(glob.glob(os.path.join(data_root, "models", "*.gguf")))
        if root_glob:
            return root_glob[0]
    return candidates[0]  # first candidate — caller will surface "missing"


class SemanticReasoner:
    """In-process wrapper around ``llama_cpp.Llama``.

    The model is loaded once on first ``reason()`` call (or eagerly
    when ``lazy=False``). Subsequent calls reuse the loaded model.

    Optional LRU cache: identical pair inputs return the cached verdict
    in O(1). Set ``cache_size=0`` to disable (the default for tests).
    The cache is in-process only — no disk spill.
    """

    def __init__(
        self,
        model_path: str | None = None,
        *,
        n_ctx: int | None = None,
        n_threads: int | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        lazy: bool = True,
        cache_size: int | None = None,
        llama_factory: Optional[Callable[..., Any]] = None,
        inference_log_path: str | Path | None = None,
        run_id: str | None = None,
    ) -> None:
        # v0.8.0: ``model=`` used to set ``self.model`` to a *label*
        # ("OpenEuroLLM-1B-Instruct") while ``self.model_path`` held
        # the real file. Both then went into compliance artefacts:
        # ``diagnostics()`` published ``model_path`` and the evidence
        # graph published ``model``, so the annex recorded two
        # different "models" for one inference — and on a stock install
        # the label was wrong on the facts too, since the shipped GGUF
        # is ``EuroLLM-1.7B-Instruct.Q4_K_M.gguf`` (1.7 B, not 1 B).
        # The label is kept only as a non-authoritative
        # ``model_label``; ``self.model`` is now the file that was
        # actually opened. See the ``model`` property.
        self._model_label = model or os.environ.get("SILOS_LLM_MODEL", "").strip() or ""
        self.model_path = model_path or _default_model_path()
        self.n_ctx = int(n_ctx if n_ctx is not None else int(os.environ.get("SILOS_LLM_CTX", "2048")))
        self.n_threads = int(
            n_threads
            if n_threads is not None
            else int(os.environ.get("SILOS_LLM_THREADS", str(max(1, (os.cpu_count() or 4) // 2))))
        )
        self.max_tokens = int(
            max_tokens if max_tokens is not None else int(os.environ.get("SILOS_LLM_MAX_TOKENS", "80"))
        )
        self.temperature = float(
            temperature if temperature is not None else float(os.environ.get("SILOS_LLM_TEMPERATURE", "0.0"))
        )
        if cache_size is None:
            cache_size = int(os.environ.get("SILOS_LLM_CACHE_SIZE", "256"))
        self._cache_size = max(0, int(cache_size))
        self._cache: OrderedDict[tuple, SemanticVerdict] = OrderedDict()
        self._cache_hits = 0
        self._cache_misses = 0
        self._llama = None
        # v0.6.1: optional injection point for the model class.
        #
        # ``llama_cpp`` is a heavyweight optional native dependency: it
        # has no prebuilt wheel for every Python/OS combination and
        # building it needs CMake plus a C compiler. Tests therefore
        # used to be *unrunnable* on a host without it — ``mock.patch
        # ("llama_cpp.Llama")`` fails at import time when the module is
        # absent. Passing the factory in makes the whole inference path
        # testable with no native dependency at all, which is both a
        # better design and the difference between a suite that runs
        # everywhere and one that only runs on the developer's laptop.
        self._llama_factory = llama_factory
        self._lock = threading.Lock()
        self._inference_lock = threading.Lock()
        self._load_error: Optional[Exception] = None
        self._model_file: Optional[str] = None
        # v0.8.0 (MASTER §2.8): the inference trail. ``None`` disables
        # writing; by default it resolves to ``out/inference_log.jsonl``
        # so the log lands beside ``audit.jsonl``. Entries are only
        # written when ``reason()`` actually runs, never on load.
        self._inference_log_path = (
            Path(inference_log_path) if inference_log_path
            else default_log_path()
        )
        self._inference_log: Optional[InferenceLog] = None
        self._warned_log = False
        # One run id per reasoner instance; the CLI can pin it so all
        # workers of a run share it.
        self._run_id = str(run_id) if run_id else uuid.uuid4().hex[:16]
        if not lazy:
            self._ensure_loaded()

    # -----------------------------------------------------------------------
    # Model identity — the truth is the file, never a label.
    # -----------------------------------------------------------------------

    @property
    def model(self) -> str:
        """The GGUF that was actually opened.

        Before the model loads this is the resolved candidate path;
        after :meth:`_ensure_loaded` succeeds it is the absolute path of
        the file handed to ``llama_cpp.Llama``. This is the single
        truth published to the evidence graph, the inference log and
        ``diagnostics()``.
        """
        return self._model_file or str(self.model_path)

    @property
    def model_label(self) -> str:
        """Operator-supplied alias. Informational only, never reported."""
        return self._model_label

    def model_sha256(self) -> Optional[str]:
        """sha256 of the loaded weights, or ``None`` if unreadable.

        Cached on (path, size, mtime) — see
        :func:`silos_mesh.slm.inference_log.sha256_file`.
        """
        return sha256_file(self.model)

    # -----------------------------------------------------------------------

    def _ensure_loaded(self) -> None:
        if self._llama is not None:
            return
        if self._load_error is not None:
            raise ReasonerUnavailable(f"model load failed: {self._load_error}")
        with self._lock:
            if self._llama is not None:
                return
            try:
                # Lazy-import so callers that inject ``llama_factory``
                # (tests, or a future alternative backend) do not need
                # llama-cpp installed at all.
                factory = self._llama_factory
                if factory is None:
                    # Prefer a baked engine (vendored into the package for a
                    # self-contained build), else the installed
                    # `llama-cpp-python`. See silos_mesh/slm/engine/.
                    from .engine import load_llama_class

                    factory = load_llama_class()
                if not os.path.isfile(self.model_path):
                    raise ReasonerUnavailable(
                        f"GGUF model not found at {self.model_path!r}. "
                        "Place OpenEuroLLM-1B-Instruct.Q4_K_M.gguf there "
                        "or set $SILOS_LLM_MODEL_PATH."
                    )
                logger.info(
                    "loading LLM: path=%s n_ctx=%d n_threads=%d",
                    self.model_path,
                    self.n_ctx,
                    self.n_threads,
                )
                self._llama = factory(
                    model_path=self.model_path,
                    n_ctx=self.n_ctx,
                    n_threads=self.n_threads,
                    verbose=False,
                )
                logger.info("LLM loaded")
                # v0.8.0: pin the identity of the weights that were
                # ACTUALLY opened. Everything published downstream
                # (inference log, compliance annex, evidence extras)
                # reads ``self.model``, which now resolves through
                # here instead of through a hardcoded alias.
                self._model_file = os.path.abspath(self.model_path)
            except ReasonerUnavailable:
                self._load_error = ReasonerUnavailable("model not found")
                raise
            except Exception as e:  # pragma: no cover — actual llm errors
                self._load_error = e
                raise ReasonerUnavailable(f"model load failed: {e}") from e

    def health(self) -> bool:
        """Returns True iff the model is loaded (or can be loaded) and ready."""
        return self.diagnostics()["ready"]

    def diagnostics(self) -> dict:
        """Health with the *reason* a failure happened.

        v0.6.0: ``health()`` returning False told an operator nothing
        actionable. The usual cause on a fresh host is a missing
        ``llama_cpp`` wheel (it needs CMake + a C toolchain to build),
        which is a fixable environment problem, not a broken SILOS
        install. This method surfaces the distinction so the CLI and
        the UI can tell the user what to actually do.
        """
        try:
            self._ensure_loaded()
            return {
                "ready": self._llama is not None,
                "reason": None,
                "hint": None,
                # v0.8.0: ``model`` and ``model_path`` are now the same
                # value on purpose. They were different before (a label
                # vs a path), which let the annex claim one model while
                # diagnostics reported another.
                "model": self.model,
                "model_path": self.model,
                "model_sha256": self.model_sha256(),
                "model_present": os.path.isfile(self.model_path),
                "run_id": self._run_id,
            }
        except ReasonerUnavailable as e:
            detail = str(self._load_error) if self._load_error else str(e)
            return {
                "ready": False,
                "reason": _classify_failure(detail),
                "hint": _hint_for(detail),
                "model": self.model,
                "model_path": self.model,
                "model_sha256": None,
                "model_present": os.path.isfile(self.model_path),
                "run_id": self._run_id,
            }

    def diagnostics_report(self) -> str:
        """Human-readable one-liner for CLI output and the UI banner."""
        d = self.diagnostics()
        if d["ready"]:
            return f"LLM ready ({Path(self.model_path).name})"
        parts = [f"LLM unavailable: {d['reason']}"]
        if not d["model_present"]:
            parts.append("model file missing")
        if d["hint"]:
            parts.append(d["hint"])
        return " | ".join(parts)

    # -----------------------------------------------------------------------

    def reason(self, left: dict, right: dict) -> SemanticVerdict:
        """Ask the model to classify a column pair.

        Raises:
            ReasonerUnavailable: if the model file is missing or can't
                be loaded (orchestrator should fall back to algorithmic
                promotion).
            ReasonerError: if the model returns a malformed response.
        """
        # LRU cache hit (no model call needed).
        cache_key = self._cache_key(left, right)
        if self._cache_size > 0:
            cached = self._cache.get(cache_key)
            if cached is not None:
                self._cache_hits += 1
                hit = SemanticVerdict(
                    verdict=cached.verdict,
                    confidence=cached.confidence,
                    rationale=cached.rationale,
                    elapsed_seconds=cached.elapsed_seconds,
                    raw_output=cached.raw_output,
                    extras={**cached.extras, "cache": "hit"},
                )
                # v0.8.0: a cache hit is still a decision handed back
                # to the orchestrator, so it is logged too — flagged
                # ``cache="hit"`` so an auditor can discount it. A
                # decision with no trace is the exact failure mode
                # MASTER §2.8 exists to prevent.
                self._log_inference(
                    left, right,
                    prompt=_render_chat_template(build_reasoning_prompt(left, right)),
                    output=hit.raw_output,
                    verdict=hit.verdict,
                    confidence=hit.confidence,
                    elapsed=hit.elapsed_seconds,
                    cache="hit",
                )
                return hit
            self._cache_misses += 1

        # llama-cpp is NOT thread-safe — serialise inference so a 4-thread
        # orchestrator pool doesn't corrupt the decode state.
        self._ensure_loaded()
        messages = build_reasoning_prompt(left, right)
        prompt = _render_chat_template(messages)
        t0 = time.time()
        with self._inference_lock:
            try:
                response = self._llama(  # type: ignore[union-attr]
                    prompt=prompt,
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                    # Cut at the first blank line OR any sign the
                    # model is restarting the conversation. The
                    # rationale alone is enough for the parser.
                    stop=["\n\n", "user\n", "system\n", "\nuser", "\nsystem"],
                    repeat_penalty=1.3,
                    top_p=0.9,
                    frequency_penalty=0.5,
                )
            except Exception as e:
                raise ReasonerError(f"inference failed: {e}") from e

        try:
            raw = response["choices"][0]["text"]
        except (KeyError, IndexError, TypeError) as e:
            raise ReasonerError(f"reasoner malformed response: {e}") from e
        verdict = parse_reasoner_output(raw)
        verdict.elapsed_seconds = time.time() - t0
        verdict.extras["model"] = self.model
        verdict.extras["model_path"] = self.model
        verdict.extras["run_id"] = self._run_id
        self._log_inference(
            left, right,
            prompt=prompt,
            output=raw,
            verdict=verdict.verdict,
            confidence=verdict.confidence,
            elapsed=verdict.elapsed_seconds,
            cache="miss",
        )
        # Store in cache.
        if self._cache_size > 0:
            self._cache[cache_key] = verdict
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return verdict

    # -----------------------------------------------------------------------
    # Inference trail (MASTER §2.8).
    # -----------------------------------------------------------------------

    @staticmethod
    def _impact_for(verdict: str) -> str:
        """What this inference changed, from the reasoner's own view.

        The orchestrator applies the promotion rules after this call,
        so the reasoner cannot name the resulting promotion. It can
        state exactly what it contributed: ``SemanticWorker`` drops
        UNCERTAIN to avoid diluting the graph, so an UNCERTAIN verdict
        changes nothing, while MATCH/NO produce a SEMANTIC evidence
        that is eligible to drive a promotion.
        """
        if verdict == VERDICT_UNCERTAIN:
            return "none"
        return f"evidence:{verdict}"

    def _log_inference(
        self,
        left: dict,
        right: dict,
        *,
        prompt: str,
        output: str,
        verdict: str,
        confidence: float,
        elapsed: float,
        cache: str,
    ) -> None:
        """Append one entry to the hash-chained inference log.

        Never raises: an unwritable log must not take the mapping run
        down with it. The failure is reported once on stderr and the
        inference proceeds, so the worst case is a missing trail rather
        than a missing crosswalk.
        """
        if self._inference_log is None:
            try:
                self._inference_log = InferenceLog(self._inference_log_path)
            except Exception as e:  # noqa: BLE001
                self._warn_once(f"inference log unavailable: {type(e).__name__}: {e}")
                return
        try:
            size = None
            try:
                size = os.path.getsize(self.model)
            except OSError:
                pass
            self._inference_log.record(
                run_id=self._run_id,
                input_sha256=canonical_input_sha256(left, right),
                prompt=prompt,
                output=output,
                model=self.model,
                model_sha256=self.model_sha256(),
                model_size_bytes=size,
                verdict=verdict,
                confidence=float(confidence),
                elapsed_seconds=float(elapsed),
                impact=self._impact_for(verdict),
                cache=cache,
            )
        except Exception as e:  # noqa: BLE001
            self._warn_once(f"inference not recorded: {type(e).__name__}: {e}")

    def _warn_once(self, message: str) -> None:
        if getattr(self, "_warned_log", False):
            return
        self._warned_log = True
        print(f"[semantic_reasoner] {message}", file=sys.stderr, flush=True)

    @property
    def inference_log_path(self) -> Path:
        return self._inference_log_path

    def inference_log(self) -> InferenceLog:
        """Open the log read/write (creates it if absent)."""
        if self._inference_log is None:
            self._inference_log = InferenceLog(self._inference_log_path)
        return self._inference_log

    @staticmethod
    def _cache_key(left: dict, right: dict) -> tuple:
        """Stable hash key for the (left, right) pair.

        Includes the headers + ctype + a fingerprint of the first
        sample so different data with the same column name doesn't
        share a verdict.
        """
        lf = (left.get("samples") or ())[:3]
        rf = (right.get("samples") or ())[:3]
        return (
            left.get("silo"),
            left.get("asset"),
            left.get("column"),
            left.get("ctype"),
            tuple(str(s)[:8] for s in lf),
            right.get("silo"),
            right.get("asset"),
            right.get("column"),
            right.get("ctype"),
            tuple(str(s)[:8] for s in rf),
        )

    def cache_stats(self) -> dict[str, int | float]:
        """Return cache size + hits/misses for observability."""
        return {
            "size": len(self._cache),
            "max": self._cache_size,
            "hits": self._cache_hits,
            "misses": self._cache_misses,
            "hit_ratio": (
                self._cache_hits / (self._cache_hits + self._cache_misses)
                if (self._cache_hits + self._cache_misses)
                else 0.0
            ),
        }


# ---------------------------------------------------------------------------
# Convenience: a no-op reasoner used in tests / when the model is absent.
# ---------------------------------------------------------------------------


class DisabledReasoner:
    """Stand-in reasoner that always returns UNCERTAIN.

    Used when the operator has not opted in, or has hit the
    ``$SILOS_LLM_DISABLED=1`` kill-switch. Because the verdict is
    UNCERTAIN the worker emits no evidence at all, so the algorithmic
    promotion path behaves exactly as if the SLM did not exist — which
    is the point: the default run is decided by rules alone.
    """

    def __init__(self, reason: str = "no explicit LLM opt-in") -> None:
        # NB: not ``self.reason`` — that would shadow ``reason()``.
        self.reason_label = reason

    def health(self) -> bool:
        return False

    def reason(self, left: dict, right: dict) -> SemanticVerdict:  # noqa: ARG002
        return SemanticVerdict(
            verdict=VERDICT_UNCERTAIN,
            confidence=0.0,
            rationale=f"reasoner disabled ({self.reason_label})",
        )


#: Environment spellings that count as "the operator said yes/no".
_TRUTHY: frozenset = frozenset({"1", "true", "yes", "on"})


def _is_truthy(value: Optional[str]) -> bool:
    return str(value or "").strip().lower() in _TRUTHY


def llm_opted_in(env: Optional[dict] = None) -> bool:
    """Has the operator *explicitly* opted into LLM adjudication?

    This is the determinism switch for MASTER_PROMPT §2.5 ("deterministic
    orchestrator, SLM as arbiter"). It used to be implicit: the
    ``SemanticWorker`` scanned the disk for a GGUF and loaded whatever it
    found, so the same command produced 23 MATCH on a laptop without the
    model and 143 MATCH with it — the disk, not the operator, decided
    the product.

    Resolution order:

    1. ``$SILOS_LLM_DISABLED=1`` — emergency kill-switch. Always wins,
       including over ``$SILOS_LLM_ENABLED=1`` and ``--with-llm``.
    2. ``$SILOS_LLM_ENABLED=1`` — opt-in for unattended/CI runs that
       cannot pass a CLI flag.
    3. Otherwise **off**. Silence is not consent.

    Note this deliberately does *not* consult the filesystem. Whether a
    GGUF happens to be present is a fact about the machine, not an
    instruction from the operator, and treating it as one is the bug.
    """
    env = os.environ if env is None else env
    if _is_truthy(env.get("SILOS_LLM_DISABLED")):
        return False
    return _is_truthy(env.get("SILOS_LLM_ENABLED"))


def make_default_reasoner() -> "SemanticReasoner | DisabledReasoner":
    """Factory: returns a :class:`SemanticReasoner` only on explicit opt-in.

    Honours ``$SILOS_LLM_ENABLED=1``; ``$SILOS_LLM_DISABLED=1`` overrides
    it. With neither set, the model stays off and the algorithmic
    workers decide — see :func:`llm_opted_in`.
    """
    if not llm_opted_in():
        return DisabledReasoner()
    return SemanticReasoner()
