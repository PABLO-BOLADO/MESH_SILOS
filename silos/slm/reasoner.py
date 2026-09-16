"""Semantic reasoner — local HTTP client to a llama.cpp server.

The SILOS orchestrator exposes six algorithmic workers (Identifier,
Distribution, Temporal, Lateral, Structural, Embedding) that produce
candidate pairs and a first-pass promotion. Some pairs remain
ambiguous (e.g. a "party_id" column in silo A vs an "asegurado_key"
column in silo B). For those, the orchestrator asks a *semantic
reasoner* — a small European LLM that decides whether the two
columns refer to the same real-world entity.

This module ships only the **client**; the model weights and the
llama.cpp runtime are downloaded separately. Operators point the
client at ``$SILOS_LLM_URL`` (default ``http://127.0.0.1:8080`` —
the llama.cpp server's default).

Design choices
--------------
* **Smallest viable model**: ``OpenEuroLLM-1B-Instruct`` (EuroHPC).
  Quantized Q4_K_M ~= 700 MB. Runs on any 8 GB-RAM corporate laptop
  via llama.cpp's ``server`` binary. No DeepSeek, no Qwen, no US
  closed-source model.
* **Graceful degradation**: if the server isn't reachable, the
  client raises :class:`ReasonerUnavailable`. The orchestrator
  catches it and falls back to algorithmic-only promotion.
* **Constrained output**: the prompt asks for one of three tokens
  (``MATCH`` / ``NO`` / ``UNCERTAIN``) plus a one-line rationale,
  parsed deterministically. We never trust free-form text.
* **Air-gap safe**: the client uses ``urllib.request`` directly so it
  inherits the existing ``socket.create_connection`` air-gap guard
  (the request goes to ``127.0.0.1`` only).
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


class ReasonerUnavailable(Exception):
    """The semantic reasoner server is not reachable."""


class ReasonerError(Exception):
    """The reasoner server returned an unexpected response."""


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
    "Eres un analista de datos senior. Tu trabajo es decidir si dos "
    "columnas de silos distintos representan el mismo concepto del "
    "mundo real. Responde SIEMPRE en el formato EXACTO:\n\n"
    "VERDICT: <MATCH|NO|UNCERTAIN>\n"
    "CONFIDENCE: <0.0-1.0>\n"
    "RATIONALE: <una línea en español>\n\n"
    "No añadas texto fuera de este formato."
)


def _format_samples(samples: tuple, n: int = 5) -> str:
    if not samples:
        return "(sin muestras)"
    redacted = [str(s)[:32] for s in samples[:n]]
    return ", ".join(redacted)


def build_reasoning_prompt(left: dict, right: dict) -> list[dict]:
    """Build the OpenAI-style chat messages for a pair decision.

    ``left`` and ``right`` are dicts with at least::

        {"silo": str, "asset": str, "column": str, "header": str,
         "ctype": str, "samples": tuple}

    Returns the chat messages for ``POST /v1/chat/completions``.
    """
    user = (
        f"Silo A: {left['silo']}.{left['asset']}.{left['column']}\n"
        f"  header: {left['header']!r}\n"
        f"  tipo detectado: {left['ctype']}\n"
        f"  muestras: {_format_samples(left.get('samples', ()))}\n\n"
        f"Silo B: {right['silo']}.{right['asset']}.{right['column']}\n"
        f"  header: {right['header']!r}\n"
        f"  tipo detectado: {right['ctype']}\n"
        f"  muestras: {_format_samples(right.get('samples', ()))}\n\n"
        "¿Representan el mismo concepto del mundo real?"
    )
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


# ---------------------------------------------------------------------------
# Output parsing — strict, deterministic.
# ---------------------------------------------------------------------------

_VERDICT_RE = re.compile(r"VERDICT:\s*([A-Z]+)", re.IGNORECASE)
_CONF_RE = re.compile(r"CONFIDENCE:\s*([0-9]*\.?[0-9]+)", re.IGNORECASE)
_RATIONALE_RE = re.compile(r"RATIONALE:\s*(.+?)(?:\n|$)", re.IGNORECASE | re.DOTALL)


def parse_reasoner_output(raw: str) -> SemanticVerdict:
    """Extract verdict / confidence / rationale from a model reply.

    Falls back to UNCERTAIN if any field is missing or malformed;
    this is the safest default because ``CANDIDATE_LIKELY`` pairs
    that the model can't classify stay as ``CANDIDATE_LIKELY``
    instead of being silently promoted to MATCH.
    """
    verdict_m = _VERDICT_RE.search(raw)
    conf_m = _CONF_RE.search(raw)
    rat_m = _RATIONALE_RE.search(raw)

    verdict_raw = (verdict_m.group(1).upper() if verdict_m else "UNCERTAIN")
    if verdict_raw not in VALID_VERDICTS:
        verdict = VERDICT_UNCERTAIN
    else:
        verdict = verdict_raw

    try:
        confidence = float(conf_m.group(1)) if conf_m else 0.5
    except ValueError:
        confidence = 0.5
    confidence = max(0.0, min(1.0, confidence))

    rationale = rat_m.group(1).strip() if rat_m else ""
    return SemanticVerdict(
        verdict=verdict,
        confidence=confidence,
        rationale=rationale[:280],
        raw_output=raw,
    )


# ---------------------------------------------------------------------------
# HTTP client.
# ---------------------------------------------------------------------------


class SemanticReasoner:
    """HTTP client for a local llama.cpp ``server`` instance.

    The client is intentionally tiny (no streaming, no batching) —
    the orchestrator calls it at most a few hundred times per weave.
    """

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout_seconds: float = 30.0,
        max_tokens: int = 80,
        temperature: float = 0.0,
        model: str | None = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get(
            "SILOS_LLM_URL", "http://127.0.0.1:8080"
        )).rstrip("/")
        self.timeout = float(os.environ.get(
            "SILOS_LLM_TIMEOUT", str(timeout_seconds)
        ))
        self.max_tokens = int(os.environ.get(
            "SILOS_LLM_MAX_TOKENS", str(max_tokens)
        ))
        self.temperature = float(os.environ.get(
            "SILOS_LLM_TEMPERATURE", str(temperature)
        ))
        self.model = model or os.environ.get(
            "SILOS_LLM_MODEL", "OpenEuroLLM-1B-Instruct"
        )

    def health(self) -> bool:
        """Returns True iff ``/health`` returns 200 OK."""
        try:
            with urllib.request.urlopen(
                f"{self.base_url}/health", timeout=2
            ) as resp:
                return 200 <= resp.status < 300
        except (urllib.error.URLError, OSError, socket.timeout):
            return False

    def reason(self, left: dict, right: dict) -> SemanticVerdict:
        """Ask the model to classify a column pair.

        Raises:
            ReasonerUnavailable: if the server is unreachable or
                returns 5xx.
            ReasonerError: if the response body is not JSON.
        """
        messages = build_reasoning_prompt(left, right)
        body = json.dumps({
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, socket.timeout) as e:
            raise ReasonerUnavailable(f"reasoner unreachable: {e}") from e
        except urllib.error.HTTPError as e:
            raise ReasonerError(f"reasoner HTTP {e.code}: {e.reason}") from e
        except json.JSONDecodeError as e:
            raise ReasonerError(f"reasoner non-JSON response: {e}") from e

        try:
            raw = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise ReasonerError(f"reasoner malformed response: {e}") from e
        verdict = parse_reasoner_output(raw)
        verdict.elapsed_seconds = time.time() - t0
        verdict.extras["model"] = self.model
        return verdict


# ---------------------------------------------------------------------------
# Convenience: a no-op reasoner used in tests / when the server is down.
# ---------------------------------------------------------------------------


class DisabledReasoner:
    """Stand-in reasoner that always returns UNCERTAIN.

    The orchestrator uses this when ``$SILOS_LLM_DISABLED=1`` is set
    (default during tests) so the existing algorithmic promotion
    keeps working without the LLM server.
    """

    def health(self) -> bool:
        return False

    def reason(self, left: dict, right: dict) -> SemanticVerdict:  # noqa: ARG002
        return SemanticVerdict(
            verdict=VERDICT_UNCERTAIN,
            confidence=0.0,
            rationale="reasoner disabled (SILOS_LLM_DISABLED=1)",
        )
