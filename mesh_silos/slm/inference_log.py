"""Append-only, hash-chained record of every SLM inference (MASTER §2.8).

§2.8 of the master prompt requires that the reasoner be logged:
input hash, prompt, output, model version and the impact on the
decision. Nothing of the sort existed: the only trace of an SLM
verdict was an ``Evidence.extras`` blob inside ``weave.json``, which
names the model by *alias*, carries no prompt, no output, and no way
to prove which weights produced the verdict.

What lands on disk
------------------
One **signed** logical entry per ``reason()`` call::

    <json record>
    <ed25519 signature hex>
    <blank line>

The JSON record is ``{"ts", "kind", "payload", "prev", "pub"}`` — the
exact same envelope :class:`mesh_silos.compliance.signed_audit_log.SignedAuditLog`
writes for promotion decisions, so the inference trail and the
decision trail share one chaining and signing recipe and one verifier.
We deliberately inherit rather than reimplement: two chain formats in
one product is two audit stories.

``payload`` carries::

    run_id            groups every inference of one run
    input_sha256      sha256 of the canonical (left, right) pair
    prompt            the prompt, REDACTED (see below)
    prompt_sha256     sha256 of the exact bytes sent to the model
    output            the model reply, REDACTED
    output_sha256     sha256 of the exact bytes returned
    model             the GGUF path that was actually opened
    model_sha256      sha256 of that file
    model_size_bytes
    verdict           MATCH | NO | UNCERTAIN
    confidence        [0.0, 1.0]
    elapsed_seconds
    impact            what this inference changed (see below)
    cache             "miss" | "hit"

Why the prompt is redacted but still provable
--------------------------------------------
The reasoner prompt carries real column samples
(``DistSignature.sample_values`` — the values are verbatim column
content, in process because the workers need value identity) and the system
prompt embeds
identifier-shaped examples. Writing that verbatim would put personal
data into a new artefact in cleartext, which is precisely what RGPD
Art. 5(1)(c) data minimisation forbids for a *logging* purpose: an
auditor needs to know **that** a given input was adjudicated and
**what was concluded**, not to re-read the Controller's customer
values out of a log file.

So every free-text field goes through :func:`redact`, which masks
emails, DNI/NIE/NIF, IBAN, SIP, card numbers and ES phone numbers,
replacing each hit with a stable per-value pseudonym::

    <redacted:nif:3f9a-2b1c-4d5e>

The pseudonym is a truncated SHA-256 of the masked value, so the same
NIF masks identically across runs (an auditor can still count
distinct identifiers) without the value ever being recoverable from
the log. Crucially the *verbatim* text is still provable, because
``prompt_sha256`` / ``output_sha256`` are taken **before**
redaction: the log proves exactly which bytes were sent and returned
while storing none of them.

The placeholder is deliberately built from 4-character hex groups
separated by hyphens. Without the separators a digest could
occasionally contain eight consecutive digits and be mistaken for a
DNI by a downstream scanner; this makes that structurally impossible
rather than merely improbable.

A final :func:`_scrub_residual` pass re-scans the assembled payload
for anything the pattern set missed and, if anything survives,
downgrades the whole record to hash-only. Defence in depth: the
guarantee does not rest on one regex being complete.

``impact``
----------
The reasoner cannot see the orchestrator's promotion decision — it is
called before promotion rules run. It *can* state precisely what it
contributed, which is what this field records:

``none``            UNCERTAIN: no evidence emitted, nothing altered.
``evidence:MATCH``  a SEMANTIC evidence was produced and is eligible
                    to drive promotion.
``evidence:NO``     a SEMANTIC evidence was produced (inverted score).

The resulting promotion itself is recorded in ``audit.jsonl`` by the
orchestrator; this field is the reasoner's contribution to it, not a
restatement of the outcome.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from ..compliance.signed_audit_log import SignedAuditLog, _iter_entries

#: Schema version of a ``payload``. Bump when a field changes meaning
#: so an auditor reading an old bundle is not misled by a new field.
LOG_VERSION = 1

#: ``kind`` written on every entry.
ENTRY_KIND = "slm.inference"

#: Default file name, written next to ``audit.jsonl``.
DEFAULT_LOG_NAME = "inference_log.jsonl"

#: Read fully in blocks so a 1 GB GGUF does not land in memory.
_HASH_CHUNK = 1024 * 1024


def default_log_path() -> Path:
    """Where the inference log goes when nothing else is configured.

    Resolution order:

    1. ``$MESH_INFERENCE_LOG`` — explicit override.
    2. ``$MESH_OUT_DIR`` (default ``out``) — matches the CLI's
       ``--out-dir`` default, so the trail lands beside ``audit.jsonl``.
    """
    env = os.environ.get("MESH_INFERENCE_LOG", "").strip()
    if env:
        return Path(env)
    out_dir = os.environ.get("MESH_OUT_DIR", "").strip() or "out"
    return Path(out_dir) / DEFAULT_LOG_NAME


# ---------------------------------------------------------------------------
# PII redaction.
#
# Patterns are evaluated in ONE combined pass, left to right, and the
# result is never re-scanned. A multi-pass redactor would let an
# earlier replacement create a match for a later pattern; single-pass
# makes that impossible by construction.
#
# Order inside the alternation matters: the first alternative that
# matches at a given position wins, so IBAN is tested before the
# card-number rule (an IBAN is also a long digit run).
# ---------------------------------------------------------------------------

_PII_PATTERNS: tuple[tuple[str, str], ...] = (
    ("email", r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    ("iban", r"\b[A-Z]{2}\d{2}[ ]?(?:[A-Z0-9]{4}[ ]?){2,7}(?:[A-Z0-9]{1,3})?\b"),
    # The dotted/spaced DNI forms (12.345.678-A, 12 345 678 A) are
    # listed separately because they share no prefix with the bare
    # 8-digit form — and because they are exactly what MESH_SILOS matches
    # across silos ("mismo NIF con distinto formato"), so they are the
    # values most likely to appear in a real sample set.
    ("nif", r"\b\d{1,3}(?:[. -]\d{3}){1,3}[. -]?[A-HJ-NP-TV-Z]\b"),
    ("nif", r"\b\d{8}[- ]?[A-HJ-NP-TV-Z]\b"),
    ("nif", r"\b[XYZ]\d{7}[- ]?[A-HJ-NP-TV-Z]\b"),
    ("sip", r"\bSIP[- ]?[A-Z]?\d{6,10}\b"),
    ("card", r"\b(?:\d[ -]?){13,19}\b"),
    # No leading \b: "+34 612…" starts on a non-word character, so \b
    # can never match there and the pattern silently never fired.
    # Both the current 6XX XXX XXX grouping and the legacy
    # 6XX XX XX XX one are listed — the old format is still very much
    # present in columns profiled years ago.
    ("phone", r"(?<!\d)\+?34[ -]?[6-7]\d{2}(?:[ -]?\d{3}[ -]?\d{3}|[ -]?\d{2}[ -]?\d{2}[ -]?\d{2})(?!\d)"),
    ("phone", r"(?<!\d)[6-7]\d{2}(?:[ -]?\d{3}[ -]?\d{3}|[ -]?\d{2}[ -]?\d{2}[ -]?\d{2})(?!\d)"),
    # Spanish landlines are 9 digits starting 8 or 9. Kept separate so
    # "911234567" is masked too. Dotted decimals ("1500.00") cannot
    # match: "." is not a grouping separator in any of these rules.
    ("phone", r"(?<!\d)[89]\d{2}[ -]?\d{3}[ -]?\d{3}(?!\d)"),
)

_PII_RE = re.compile(
    "|".join(f"(?P<g{i}>{pat})" for i, (_kind, pat) in enumerate(_PII_PATTERNS))
)
_GROUP_KIND = {f"g{i}": kind for i, (kind, _pat) in enumerate(_PII_PATTERNS)}


def _pseudonym(kind: str, value: str) -> str:
    """Stable, non-reversible stand-in for a masked value.

    Hyphen-separated 4-char groups: no run longer than four characters
    can ever appear as consecutive digits, so the placeholder itself
    can never be mistaken for a DNI by a downstream scanner.
    """
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    groups = "-".join(digest[i : i + 4] for i in range(0, 12, 4))
    return f"<redacted:{kind}:{groups}>"


def redact(text: str) -> tuple[str, list[str]]:
    """Mask personal data in ``text``.

    Returns ``(redacted_text, kinds_touched)``. ``kinds_touched`` is
    the sorted set of rule names that fired, which is recorded in the
    entry so an auditor can tell "nothing looked like PII" from
    "the scanner never ran".
    """
    if not text:
        return text, []
    kinds: set[str] = set()

    def _sub(m: re.Match[str]) -> str:
        kind = _GROUP_KIND.get(m.lastgroup or "", "value")
        kinds.add(kind)
        return _pseudonym(kind, m.group(0))

    return _PII_RE.sub(_sub, text), sorted(kinds)


def find_pii(text: str) -> list[str]:
    """Return the raw substrings ``redact`` would mask. Test/debug aid."""
    return [m.group(0) for m in _PII_RE.finditer(text or "")]


def _scrub_residual(payload: dict) -> dict:
    """Last line of defence: hash-only if anything PII-shaped survived.

    :func:`redact` is the real control. This exists so that a gap in
    the pattern set degrades to "the log has no prompt text" rather
    to "the log has someone else's customer data".

    Only the two free-text fields are re-scanned. The ``*_sha256``
    fields are digests, not personal data, and they are 64 hex
    characters long — scanning them produces nothing but false
    positives (a 64-char hex string contains plenty of 8-digit runs
    followed by a letter), which would withhold every prompt in the
    log and destroy the audit trail this module exists to provide.
    """
    hits: list[str] = []
    for field in ("prompt", "output"):
        hits.extend(find_pii(str(payload.get(field, ""))))
    if not hits:
        return payload
    payload = dict(payload)
    payload["prompt"] = (
        f"<withheld:residual-pii>{hashlib.sha256(str(payload.get('prompt', '')).encode('utf-8')).hexdigest()}"
    )
    payload["output"] = (
        f"<withheld:residual-pii>{hashlib.sha256(str(payload.get('output', '')).encode('utf-8')).hexdigest()}"
    )
    payload["redaction_residual_hits"] = len(hits)
    return payload


# ---------------------------------------------------------------------------
# Hashing helpers.
# ---------------------------------------------------------------------------


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_input_sha256(left: dict, right: dict) -> str:
    """Hash of the pair that was adjudicated.

    Canonicalised with sorted keys so the same pair always hashes the
    same regardless of dict insertion order, while still changing the
    hash when any sample value changes.
    """
    def _norm(d: dict) -> dict:
        return {
            "silo": d.get("silo"),
            "asset": d.get("asset"),
            "column": d.get("column"),
            "header": d.get("header"),
            "ctype": d.get("ctype"),
            "samples": [str(s) for s in (d.get("samples") or ())],
        }

    blob = json.dumps(
        {"left": _norm(left), "right": _norm(right)},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@lru_cache(maxsize=8)
def _sha256_file_cached(path: str, size: int, mtime_ns: int) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(_HASH_CHUNK)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> Optional[str]:
    """sha256 of a file, cached on ``(path, size, mtime_ns)``.

    Cached because a 1 GB GGUF must not be re-hashed on every single
    inference. The cache key includes size and mtime so replacing the
    weights invalidates it.
    """
    try:
        st = os.stat(path)
    except OSError:
        return None
    return _sha256_file_cached(str(path), st.st_size, st.st_mtime_ns)


# ---------------------------------------------------------------------------
# The log.
# ---------------------------------------------------------------------------


class InferenceLog(SignedAuditLog):
    """Append-only, Ed25519-signed, SHA-256-chained record of inferences.

    Inherits :meth:`SignedAuditLog.verify` unchanged — the chain recipe
    is the same one the promotion audit log uses, so one verifier covers
    both.
    """

    def __init__(self, path: Path | str) -> None:
        super().__init__(path)
        self._write_lock = threading.Lock()

    # -- writing ------------------------------------------------------------

    def record(
        self,
        *,
        run_id: str,
        input_sha256: str,
        prompt: str,
        output: str,
        model: str,
        model_sha256: Optional[str] = None,
        model_size_bytes: Optional[int] = None,
        verdict: str,
        confidence: float,
        elapsed_seconds: float,
        impact: str,
        cache: str = "miss",
    ) -> str:
        """Append one inference; returns the chain hash of the entry.

        ``prompt`` and ``output`` are the VERBATIM strings. They are
        redacted here, and hashed before redaction, so the caller does
        not have to think about it.
        """
        prompt_sha = sha256_text(prompt)
        output_sha = sha256_text(output)
        safe_prompt, prompt_kinds = redact(prompt)
        safe_output, output_kinds = redact(output)

        payload: dict[str, Any] = {
            "log_version": LOG_VERSION,
            "run_id": run_id,
            "input_sha256": input_sha256,
            "prompt": safe_prompt,
            "prompt_sha256": prompt_sha,
            "output": safe_output,
            "output_sha256": output_sha,
            "model": model,
            "model_sha256": model_sha256,
            "model_size_bytes": model_size_bytes,
            "verdict": verdict,
            "confidence": confidence,
            "elapsed_seconds": elapsed_seconds,
            "impact": impact,
            "cache": cache,
            "redacted": sorted(set(prompt_kinds) | set(output_kinds)),
        }
        payload = _scrub_residual(payload)

        # The orchestrator fans workers out across threads and two of
        # them can reach the reasoner at once; SignedAuditLog.append
        # keeps its ``_prev_hash`` unguarded, so serialise here.
        with self._write_lock:
            return self.append(ENTRY_KIND, payload)

    # -- reading ------------------------------------------------------------

    def entries(self) -> Iterator[dict]:
        """Yield full records.

        Overrides :meth:`AuditLog.entries`, which json-decodes every
        physical line and would raise on the signature line that
        follows each record.
        """
        if not self._path.exists():
            return
        for json_part, _sig in _iter_entries(self._path.read_text(encoding="utf-8")):
            try:
                yield json.loads(json_part)
            except json.JSONDecodeError:
                continue

    def inferences(self) -> Iterator[dict]:
        """Yield just the ``payload`` of each inference entry."""
        for rec in self.entries():
            if rec.get("kind") == ENTRY_KIND:
                yield rec.get("payload", {})

    def run_ids(self) -> list[str]:
        """Distinct run ids present, in first-seen order."""
        seen: list[str] = []
        for payload in self.inferences():
            rid = payload.get("run_id")
            if rid and rid not in seen:
                seen.append(rid)
        return seen

    def summary(self) -> dict[str, Any]:
        """Counts + chain state, for the compliance bundle."""
        entries = list(self.inferences())
        ok, n = self.verify()
        models = sorted({p.get("model") or "" for p in entries} - {""})
        return {
            "path": str(self._path),
            "inferences": len(entries),
            "runs": len(self.run_ids()),
            "models": models,
            "chain_intact": bool(ok),
            "verified_entries": n,
            "signature": "ed25519",
        }

    # -- integrity ----------------------------------------------------------

    def verify(self) -> tuple[bool, int]:
        """Re-verify the whole chain. Inherited, restated for the API."""
        return super().verify()

    def verify_run(self, run_id: str) -> tuple[bool, list[dict]]:
        """Verify the chain and return one run's payloads.

        The chain is a property of the whole file, so this verifies
        everything and filters after — a partial verification would be
        meaningless.
        """
        ok, _n = self.verify()
        return ok, [p for p in self.inferences() if p.get("run_id") == run_id]


def scan_for_pii(path: Path | str) -> list[str]:
    """Scan a log FILE (not a payload) for cleartext identifiers.

    Deliberately independent of :data:`_PII_RE` — it re-derives the
    patterns from the public rule table rather than reusing the
    compiled object, so a bug in :func:`redact` cannot hide a leak
    from the check that is supposed to catch it.
    """
    text = Path(path).read_text(encoding="utf-8")
    hits: list[str] = []
    for kind, pat in _PII_PATTERNS:
        hits.extend(m.group(0) for m in re.finditer(pat, text))
    return hits


__all__ = [
    "DEFAULT_LOG_NAME",
    "ENTRY_KIND",
    "InferenceLog",
    "LOG_VERSION",
    "canonical_input_sha256",
    "default_log_path",
    "find_pii",
    "redact",
    "scan_for_pii",
    "sha256_file",
    "sha256_text",
]


# Re-exported for callers that only need the base behaviour.
_ = Iterable