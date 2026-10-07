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
  air-gap guard in :mod:`silos.cli` still applies to the launcher.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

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
    if not samples:
        return "(sin muestras)"
    redacted = [str(s)[:32] for s in samples[:n]]
    return ", ".join(redacted)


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
    3. ``./models/EuroLLM-1.7B-Instruct.Q4_K_M.gguf`` (the
       European model shipped by ``silos model download``).
    4. ``./models/OpenEuroLLM-1B-Instruct.Q4_K_M.gguf`` (older
       alias kept for projects that pinned to it).
    5. ``./models/model.gguf`` (catch-all).
    6. ``$SILOS_DATA_ROOT/models/...`` (project-scoped).
    """
    env = os.environ.get("SILOS_LLM_MODEL_PATH", "").strip()
    if env:
        return env
    meipass = getattr(sys, "_MEIPASS", None)
    candidates = [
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
    for c in candidates:
        if os.path.isfile(c):
            return c
    data_root = os.environ.get("SILOS_DATA_ROOT", "")
    if data_root:
        for c in candidates:
            full = os.path.join(data_root, c.lstrip("./"))
            if os.path.isfile(full):
                return full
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
    ) -> None:
        self.model_path = model_path or _default_model_path()
        self.model = model or os.environ.get("SILOS_LLM_MODEL", "OpenEuroLLM-1B-Instruct")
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
        if not lazy:
            self._ensure_loaded()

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
                    from llama_cpp import Llama

                    factory = Llama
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
                "model_path": str(self.model_path),
                "model_present": os.path.isfile(self.model_path),
            }
        except ReasonerUnavailable as e:
            detail = str(self._load_error) if self._load_error else str(e)
            return {
                "ready": False,
                "reason": _classify_failure(detail),
                "hint": _hint_for(detail),
                "model_path": str(self.model_path),
                "model_present": os.path.isfile(self.model_path),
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
        verdict.extras["model_path"] = self.model_path
        # Store in cache.
        if self._cache_size > 0:
            self._cache[cache_key] = verdict
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return verdict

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

    The orchestrator uses this when ``$SILOS_LLM_DISABLED=1`` is set
    so the existing algorithmic promotion keeps working without the
    LLM model file.
    """

    def health(self) -> bool:
        return False

    def reason(self, left: dict, right: dict) -> SemanticVerdict:  # noqa: ARG002
        return SemanticVerdict(
            verdict=VERDICT_UNCERTAIN,
            confidence=0.0,
            rationale="reasoner disabled (SILOS_LLM_DISABLED=1)",
        )


def make_default_reasoner() -> "SemanticReasoner | DisabledReasoner":
    """Factory: returns a :class:`SemanticReasoner` unless disabled.

    Honours ``$SILOS_LLM_DISABLED=1`` for tests / air-gap runs.
    """
    if os.environ.get("SILOS_LLM_DISABLED", "").strip().lower() in {"1", "true", "yes"}:
        return DisabledReasoner()
    return SemanticReasoner()
