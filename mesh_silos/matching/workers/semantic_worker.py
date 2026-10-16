"""SemanticWorker — calls the local European LLM for ambiguous pairs.

The other workers (Identifier, Distribution, Temporal, Lateral,
Structural) emit evidence with deterministic scores. They can
disagree on a pair (e.g. Distribution says "different first-letter
profile" but Identifier says "both look like IBANs"). The
SemanticWorker is the tie-breaker: for pairs the orchestrator
flags as ``CANDIDATE_LIKELY``, it asks the local LLM (see
``mesh_silos.slm.reasoner``) whether the two columns really represent
the same real-world entity.

Output
------
* ``MATCH`` verdict -> emits an ``SEMANTIC`` evidence with the
  model confidence as the score. The orchestrator's promotion
  rules (§6) accept this as promotion to ``MATCH`` when paired
  with one corroborating worker.
* ``NO`` verdict -> emits an ``SEMANTIC`` evidence with
  score = 1 - confidence. Promotes the pair to ``NO`` when the
  other workers are weak.
* ``UNCERTAIN`` -> no evidence emitted; the pair's promotion
  stays whatever the algorithmic workers decided.

Opt-in, not auto-detection
--------------------------
This worker is **inactive unless the operator explicitly asked for
it** (MASTER_PROMPT §2.5, "deterministic orchestrator, SLM as
arbiter").

It used to work the other way round: ``SemanticWorker()`` scanned
the disk for a GGUF and loaded whatever it found. The same command
then produced 23 MATCH in 3.8 s on a laptop with no model and 143
MATCH in ~13 min on one with ``models/*.gguf`` present — the disk,
not the operator, decided the product, and 84 % of the MATCHes came
to depend on the LLM.

Enabling it (either form, in order of ergonomics):

* ``mesh_silos weave --with-llm`` / ``mesh_silos verify --with-llm`` — the
  recommended form: the decision is visible in the command line and
  in the run transcript.
* ``MESH_LLM_ENABLED=1`` — for unattended runs that cannot pass a
  flag (CI, cron, a service wrapper).
* ``SemanticWorker(reasoner=...)`` — programmatic opt-in, which is how
  tests inject a double.

``MESH_LLM_DISABLED=1`` remains an emergency kill-switch and wins
over both.

Graceful degradation
--------------------
If the model server is unreachable, the worker emits nothing and
logs a warning once. The orchestrator never blocks on LLM
availability.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Iterable, Optional

from ...core import Evidence, EvidenceType
from ...slm.reasoner import (
    VERDICT_UNCERTAIN,
    DisabledReasoner,
    ReasonerUnavailable,
    SemanticReasoner,
    SemanticVerdict,
    _is_truthy,
    llm_opted_in,
)
from .base import ColumnMeta

logger = logging.getLogger(__name__)

#: Emitted once per process the first time a SemanticWorker comes up
#: disabled, so the operator can see *why* there are no SEMANTIC
#: records instead of having to guess. Guarded because the orchestrator
#: builds workers concurrently in some paths.
_TRACE_LOCK = threading.Lock()
_traced: set[str] = set()


def _trace_once(key: str, message: str) -> None:
    """Write ``message`` to stderr at most once per ``key``."""
    with _TRACE_LOCK:
        if key in _traced:
            return
        _traced.add(key)
    print(message, file=sys.stderr, flush=True)


def _reset_trace() -> None:
    """Clear the once-per-process trace guard (tests)."""
    with _TRACE_LOCK:
        _traced.clear()


_DISABLED_TRACE = (
    "[semantic_worker] semantic reasoner is DISABLED — no SEMANTIC "
    "evidence will be emitted and every promotion is decided by the "
    "deterministic workers alone.\n"
    "                  To enable it: `mesh_silos weave --with-llm` "
    "(or set MESH_LLM_ENABLED=1).\n"
    "                  Emergency kill-switch: MESH_LLM_DISABLED=1."
)

_KILLSWITCH_TRACE = (
    "[semantic_worker] semantic reasoner is DISABLED by "
    "MESH_LLM_DISABLED=1 (kill-switch overrides MESH_LLM_ENABLED "
    "and --with-llm)."
)


class SemanticWorker:
    """Optional LLM-backed tie-breaker — off unless opted in.

    Wired in by the orchestrator AFTER the algorithmic workers
    have computed their evidence; we only see pairs that already
    scored ``CANDIDATE_LIKELY`` so we don't waste tokens on pairs
    the algorithm already ruled on.

    Parameters
    ----------
    reasoner:
        An explicit reasoner object. Passing one *is* the opt-in —
        used by tests and by callers that want a specific backend.
        When given, ``enabled`` is ignored.
    max_calls_per_run:
        Hard budget of model invocations per run
        (``$MESH_LLM_MAX_CALLS``, default 256).
    enabled:
        Tri-state. ``True``/``False`` force the decision;
        ``None`` (default) defers to :func:`llm_opted_in`, i.e. the
        environment. ``DEFAULT_WORKERS`` passes this explicitly so the
        wiring — not the environment or the filesystem — decides.
    """

    def __init__(
        self,
        reasoner: Optional[SemanticReasoner] = None,
        *,
        max_calls_per_run: int | None = None,
        enabled: bool | None = None,
    ) -> None:
        if max_calls_per_run is None:
            max_calls_per_run = int(os.environ.get("MESH_LLM_MAX_CALLS", "256"))
        self._max_calls = max_calls_per_run
        self._calls = 0
        self._warned_unavailable = False
        self._lock = threading.Lock()

        if reasoner is not None:
            # Explicit object injection: the caller opted in by
            # construction, whatever the environment says.
            self._enabled = True
            self._reasoner = reasoner
        else:
            self._enabled = llm_opted_in() if enabled is None else bool(enabled)
            self._reasoner = self._pick_reasoner(self._enabled)

    @property
    def worker_id(self) -> str:
        return "semantic_worker_v1"

    @property
    def enabled(self) -> bool:
        """True when this worker can actually reach a reasoner."""
        return self._enabled

    @staticmethod
    def _pick_reasoner(enabled: bool):
        """Return a live reasoner only on explicit opt-in.

        Replaces the old ``_auto_pick``, which chose a real reasoner
        whenever a GGUF happened to be on disk. Kept as a small
        static method so the "off" path stays a single obvious place.
        """
        if not enabled:
            kill_switch = _is_truthy(os.environ.get("MESH_LLM_DISABLED"))
            _trace_once("killswitch" if kill_switch else "opted-out",
                        _KILLSWITCH_TRACE if kill_switch else _DISABLED_TRACE)
            return DisabledReasoner(
                reason="MESH_LLM_DISABLED=1" if kill_switch else "no explicit LLM opt-in"
            )
        return SemanticReasoner()

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        """Enumerate *all* (i, j) pairs where i < j — but only if enabled.

        When the worker is off (no explicit opt-in) this returns
        nothing. The ``Worker`` protocol allows that — "I have no
        opinions on this column set" — and it is the honest answer: a
        worker that cannot reach a model has no opinion. It also keeps
        the orchestrator from queueing hundreds of no-op scoring tasks
        and from printing a "scoring 595 pairs" line that would imply
        the LLM had been consulted.

        The orchestrator invokes :meth:`evidence` for every pair this
        iterator yields. The reasoner is only invoked when the call
        budget allows it (:attr:`_max_calls`); the rest of the pairs
        are short-circuited inside :meth:`evidence`. This means the
        actual LLM call distribution is no longer artificially biased
        toward the first few columns — bumping ``max_calls`` now lets
        the reasoner reach algorithmic-ambiguous pairs in the middle of
        the column set.

        Yielded lazily, like :class:`EmbeddingWorker` and
        :class:`IdentifierWorker`. This used to ``return`` a materialised
        list, justified by "so the orchestrator can :func:`list` it once
        and reuse it" — which describes the orchestrator as it was
        *before* it was changed to consume candidates in bounded batches.
        The orchestrator streams now and its own comment
        (``orchestrator.py``) documents exactly why: ``list(w.candidates(metas))``
        at 50 000 columns is ~1.25e9 tuples and the process does not
        survive it. The list was the last thing on this path that could
        still allocate the whole pair space before the coordinator could
        bound it. Emission order is unchanged.
        """
        if not self._enabled:
            return
        from itertools import combinations

        for i, j in combinations(range(len(metas)), 2):
            yield i, j

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        """Ask the reasoner for a verdict; yield 0 or 1 evidence records."""
        if not self._enabled:
            # Belt and braces: the DisabledReasoner would answer
            # UNCERTAIN anyway, but short-circuiting here keeps the
            # off path free of per-pair work *and* free of budget
            # consumption.
            return
        with self._lock:
            if self._calls >= self._max_calls:
                return
            self._calls += 1

        ctx = self._ctx_for(left, right)
        try:
            verdict = self._reasoner.reason(ctx["left"], ctx["right"])
        except ReasonerUnavailable as e:
            if not self._warned_unavailable:
                logger.warning("semantic reasoner unavailable: %s", e)
                self._warned_unavailable = True
            return
        except Exception as e:  # noqa: BLE001 - never break the pipeline
            logger.warning("semantic reasoner error: %s", e)
            return

        # Drop UNCERTAIN to avoid diluting the graph; the orchestrator's
        # promotion rules treat absence-of-evidence as "no opinion".
        if verdict.verdict == VERDICT_UNCERTAIN:
            return

        yield self._evidence_from_verdict(left, right, verdict)

    # ---- internals ---------------------------------------------------------

    @staticmethod
    def _ctx_for(left: ColumnMeta, right: ColumnMeta) -> dict:
        return {
            "left": {
                "silo": left.asset.silo,
                "asset": left.asset.name,
                "column": left.column,
                "header": left.header,
                "ctype": left.signature.ctype.value,
                "samples": left.signature.sample_values,
            },
            "right": {
                "silo": right.asset.silo,
                "asset": right.asset.name,
                "column": right.column,
                "header": right.header,
                "ctype": right.signature.ctype.value,
                "samples": right.signature.sample_values,
            },
        }

    @staticmethod
    def _evidence_from_verdict(left: ColumnMeta, right: ColumnMeta, v: SemanticVerdict) -> Evidence:
        # The orchestrator reads ``score`` for promotion. For MATCH we use
        # the confidence directly; for NO we use 1 - confidence (so a
        # high-confidence NO still produces strong negative evidence).
        if v.verdict == "MATCH":
            score = v.confidence
            rationale = f"SemanticWorker: {v.rationale}"
        elif v.verdict == "NO":
            score = 1.0 - v.confidence
            rationale = f"SemanticWorker: {v.rationale}"
        else:
            score = 0.5
            rationale = f"SemanticWorker uncertain: {v.rationale}"
        return Evidence(
            worker_id="semantic_worker_v1",
            score=score,
            rationale=rationale,
            evidence_type=EvidenceType.SEMANTIC,
            extras={
                "verdict": v.verdict,
                "confidence": v.confidence,
                "model": v.extras.get("model", "?"),
                "elapsed_seconds": round(v.elapsed_seconds, 3),
                "left": f"{left.asset.silo}.{left.asset.name}.{left.column}",
                "right": f"{right.asset.silo}.{right.asset.name}.{right.column}",
            },
        )
