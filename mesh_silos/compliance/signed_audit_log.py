"""Ed25519-signed audit log.

The plain :mod:`mesh_silos.compliance.audit_log` chains SHA-256 hashes but
does not sign them: a malicious operator can recompute a bare chain.
For production deployment an external auditor must be able to check
that the log was not tampered with, so this module adds Ed25519
signatures on top of the existing chain::

    record = { ts, kind, payload, prev }
    line   = json(record, sort_keys=True)
    sig    = Ed25519.sign(line)             # 64 bytes
    line   = line + sig.hex()
    chain  = sha256(line_with_sig)         # next prev

The signing key comes from ``$MESH_AUDIT_PRIVATE_KEY_PEM``; without
it we generate an ephemeral key per process and record the public key
in each entry, so the auditor can verify what is on disk.

The log is append-only and spans runs — a chain of custody, not a
per-run transcript; see :meth:`verify` for what it counts.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .audit_log import AuditLog


@dataclass
class SignedAuditLog(AuditLog):
    """AuditLog with an Ed25519 signature per entry.

    Each line on disk is::

        <json-record>\\n<signature-hex>

    The chain hash is computed over the line *including* the signature,
    so re-signing a tampered record breaks the chain.
    """

    private_key: Ed25519PrivateKey | None = field(default=None, init=False, repr=False)
    public_key_hex: str = field(default="", init=False)

    def __init__(self, path: Path | str) -> None:
        super().__init__(path)
        # Load or generate the signing key.
        import os

        pem = os.environ.get("MESH_AUDIT_PRIVATE_KEY_PEM")
        if pem:
            key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
            self.private_key = key  # type: ignore[assignment]
        else:
            self.private_key = Ed25519PrivateKey.generate()
        self.public_key_hex = (
            self.private_key.public_key()
            .public_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PublicFormat.Raw,
            )
            .hex()
        )
        # v0.7.1: the inherited ``_load_prev_hash`` hashes the LAST
        # PHYSICAL LINE of the file. A signed entry occupies two lines
        # (json + signature) plus a blank separator, so on reopen it
        # hashed the signature hex alone, while ``verify()`` hashes
        # json + "\n" + sig. The two recipes disagree, so the very first
        # append after reopening a log produced a chain that could
        # never verify — and ``verify()`` returning False is exactly
        # what the ENS integrity control reports. Rebuild the true
        # chain head here instead.
        self._prev_hash = self._chain_head()
        # v0.8.38: same reasoning for the timestamp. `append` clamps the
        # clock so consecutive entries are strictly increasing, and that
        # clamp needs the last entry's stamp to start from -- otherwise
        # reopening a log would let the ordering run backwards across the
        # process boundary it is supposed to hold across.
        self._last_ts = self._latest_ts()

    def _latest_ts(self) -> "datetime | None":
        """Timestamp of the last entry on disk, if the log has one."""
        if not self._path.exists():
            return None
        try:
            text = self._path.read_text(encoding="utf-8")
        except OSError:
            return None
        last = None
        for json_part, _sig_hex in _iter_entries(text):
            try:
                raw = json.loads(json_part).get("ts")
            except ValueError:
                continue
            if not raw:
                continue
            try:
                last = datetime.fromisoformat(raw)
            except (TypeError, ValueError):
                continue
        return last

    def _chain_head(self) -> str:
        """Hash of the last entry, using the same recipe as ``verify``."""
        if not self._path.exists():
            return "0" * 64
        try:
            text = self._path.read_text(encoding="utf-8")
        except OSError:
            return "0" * 64
        prev = "0" * 64
        for json_part, sig_hex in _iter_entries(text):
            prev = hashlib.sha256(
                (json_part + "\n" + sig_hex).encode("utf-8")).hexdigest()
        return prev

    def append(self, kind: str, payload: dict) -> str:
        """Append a signed entry; returns the chain hash it landed on."""

        # v0.8.38: `datetime.now()` is a wall clock, and on Windows it
        # ticks about every 2 ms -- measured, 20 000 consecutive calls
        # produced 6 distinct values. Signing one entry takes far less
        # than that, so two entries routinely carry the SAME `ts`. That
        # made `test_the_two_runs_are_separable_in_time` fail on 3.11 and
        # 3.12 and pass on 3.13 and 3.14 in the same sweep, and the
        # boundary collision reproduced in 203 of 300 runs.
        #
        # It is fixed here rather than in the test because the property
        # the test is standing in for is real: an auditor must be able to
        # order the chain by time without trusting anything else. Equal
        # stamps make that impossible, and the alternative -- asserting
        # non-decreasing instead -- would have muted the symptom and left
        # the audit trail weaker than the report claims it is.
        #
        # The clamp only engages when the clock fails to advance (or goes
        # backwards, which NTP does), and it moves the stamp by the
        # smallest representable step. Where the clock behaves, the value
        # is exactly what it was before this change.
        now = datetime.now(timezone.utc)
        if self._last_ts is not None and now <= self._last_ts:
            now = self._last_ts + timedelta(microseconds=1)
        self._last_ts = now
        ts = now.isoformat()
        record = {
            "ts": ts,
            "kind": kind,
            "payload": payload,
            "prev": self._prev_hash,
            "pub": self.public_key_hex,
        }
        line = json.dumps(record, sort_keys=True, separators=(",", ":"))
        sig = self.private_key.sign(line.encode("utf-8"))
        # Each *logical line* on disk is `<json>\\n<sig_hex>`; entries are
        # separated by a blank line so iteration is unambiguous.
        full_line = line + "\n" + sig.hex()
        h = hashlib.sha256(full_line.encode("utf-8")).hexdigest()
        with self._path.open("a", encoding="utf-8") as f:
            f.write(full_line + "\n\n")  # blank line separates entries
        self._prev_hash = h
        return h

    def verify(self, expected_pub: str | bytes | None = None) -> tuple[bool, int]:
        """Re-verify every entry, optionally against a trust anchor.

        Returns ``(ok, entry_count)``.

        ``expected_pub`` is the **trust anchor**: pass the public key the
        chain is supposed to have been signed with, and an entry signed by
        any other key is rejected outright.

        v0.8.36: this used to read ``record["pub"]`` out of the record it
        was verifying, which made it useless as a custody control. An
        attacker with write access could re-sign every entry with their
        own Ed25519 key, rewrite every decision, put their key in ``pub``,
        and ``verify()`` returned ``(True, n)``. A security audit
        demonstrated it: every decision flipped to REJECT, re-signed,
        ``(True, 3)``. The compliance generator publishes this check as an
        ENS integrity control, so the artefact's central "custody verified"
        claim was false.

        Pinning ``MESH_AUDIT_PRIVATE_KEY_PEM`` did not help before,
        because nothing compared against it. It helps now.

        **Without an anchor this is internal consistency, not custody.**
        The default key is generated per process, so by default nobody
        outside the process holds the matching public key and "verifies"
        means "nobody re-signed it inconsistently". That is a real check
        and worth having; it is not a claim an outsider cannot forge.
        Callers that publish the result must say which they got, which is
        what :func:`is_anchored` answers.

        ``entry_count`` counts **entries**, not physical lines - a signed
        entry occupies two of them - and it counts every entry in the
        file, i.e. the whole chain including every earlier run that wrote
        to this path. ``append`` is append-only by design: this log is a
        chain of custody, so a second ``mesh_silos verify`` into the same
        ``--out`` adds entries rather than replacing them, and
        deliberately so - truncating it would delete signed decisions
        from the record.

        That makes this count the wrong number to publish as "what this
        run did", and it was published as exactly that: the second run's
        compliance document reported ``entries=56`` for a run that wrote
        28. The log was right and the report was not, so callers must
        label the total or report their own delta instead. See
        ``mesh_silos/compliance/readiness.py`` for the published scope.
        """
        want = expected_pub.hex() if isinstance(expected_pub, bytes) else expected_pub
        prev = "0" * 64
        n = 0
        # Read the file as one logical block and split on blank-line
        # boundaries - every entry occupies two physical lines.
        #
        # ``strict=True`` (v0.8.68): a block that is not *blank* and is
        # not JSON-plus-signature is a format error, not something to
        # skip. Before this, ``_iter_entries`` dropped it and the loop
        # below walked zero entries, which is vacuously true -- so a
        # file emptied to one byte, or replaced by anything that is not
        # a chain, answered ``(True, 0)``. Deleting the evidence was the
        # one attack the custody control reported as success. Readers
        # that merely want the records (``AuditLog.entries``) keep the
        # tolerant default; only the verifier is strict.
        text = self._path.read_text(encoding="utf-8")
        try:
            blocks = list(_iter_entries(text, strict=True))
        except ValueError:
            # Nothing parsed, or a block parsed into nonsense. Either way
            # the file is not the chain it claims to be.
            return False, 0
        if text and not blocks:
            # A non-empty file that yields no entry is blanked, not new:
            # a blank or whitespace-only file used to reach the loop with
            # nothing to walk and answer (True, 0) below. Zero bytes still
            # means "nothing recorded yet" and keeps that answer.
            return False, 0
        for json_part, sig_hex in blocks:
            n += 1
            try:
                record = json.loads(json_part)
                if record.get("prev") != prev:
                    return False, n
                record_pub = record["pub"]
                # The anchor. Without it a re-signed chain verifies.
                if want is not None and record_pub != want:
                    return False, n
                pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(record_pub))
                pub.verify(bytes.fromhex(sig_hex), json_part.encode("utf-8"))
            except (InvalidSignature, KeyError, ValueError):
                return False, n
            # The chain recipe, unchanged: the next entry's ``prev`` is the
            # sha256 of this entry's json plus its signature hex, so
            # re-signing a tampered record breaks the chain.
            prev = hashlib.sha256((json_part + "\n" + sig_hex).encode("utf-8")).hexdigest()
        return True, n

    def is_anchored(self) -> bool:
        """True when a public key to anchor against is configured.

        ``$MESH_AUDIT_PUBLIC_KEY_HEX`` is the explicit anchor. Without it
        the chain is still tamper-*evident* - flipping a byte without
        re-signing breaks it - but not tamper-*proof*: whoever can write
        the file can re-sign it. Reports must say which of the two they
        have before publishing "custody verified".
        """
        import os

        return bool(os.environ.get("MESH_AUDIT_PUBLIC_KEY_HEX", "").strip())


def _iter_entries(text: str, *, strict: bool = False):
    """Yield ``(json_part, sig_hex)`` tuples from the file text.

    Each entry occupies two physical lines: JSON, signature. We split
    on double newlines first to be robust to accidental blank lines,
    then split each block into JSON + signature.

    ``strict=True`` turns "a block that is not an entry" into a
    :class:`ValueError` instead of a silent ``continue``. The default
    stays tolerant because the readers that use it want the records
    they can read; the verifier must not, because a skipped block is an
    entry the verifier did not verify.
    """
    for raw_block in text.split("\n\n"):
        raw_block = raw_block.strip()
        if not raw_block:
            continue
        parts = raw_block.split("\n")
        if len(parts) < 2:
            if strict:
                raise ValueError(
                    "audit block without a signature line: "
                    f"{raw_block[:60]!r}"
                )
            continue
        sig_hex = parts[-1]
        json_part = "\n".join(parts[:-1])
        yield json_part, sig_hex
