"""Encryption at rest: AES-256-GCM, one key, per-purpose subkeys.

**What this covers, precisely.** MESH_SILOS never copies a silo's payload
anywhere — the connectors read a source in place and the source stays where
it is, so *those* bytes are the storage layer's problem (BitLocker, LUKS, an
encrypted volume) and no application code can change that. What the product
*does* write down is a **profile cache**, and a profile carries ``sample_values``
— verbatim column content: real emails, NIFs, IBANs, phone numbers. That file
belongs on disk encrypted, and it is what this module encrypts.

Before this module existed, ``docs`` said so out loud rather than quietly:
``compliance/generators.py`` emitted ``"AES-256-GCM at rest — NOT IMPLEMENTED"``
because nothing in the tree imported ``cryptography`` for a symmetric purpose —
the sole use was Ed25519 for the audit chain. The register entry is now
scoped, not deleted: encryption of *profile payloads* is implemented, and
encryption of *silo payloads in place* remains the storage layer's job. A
claim that reads "encryption at rest: yes" without that split would be the
kind of sentence this project exists to avoid.

**Key handling.** One 32-byte key, obtained from, in order:

1. ``$MESH_AT_REST_KEY`` — base64 or hex, for a deployment that injects
   secrets (a container orchestrator, a Windows service account).
2. ``$MESH_AT_REST_KEY_FILE`` — a file containing the same encoding.
3. ``$MESH_KEYS_DIR/at-rest.key`` — generated on first use, 32 random bytes
   from ``os.urandom``, restricted with the same measured treatment the
   bootstrap credential gets (:func:`mesh_silos.security.permissions.restrict_file`),
   and the path is written to the audit trail and logged.
4. Nothing configured — encryption is **off**, ``status()`` says so, and the
   cache refuses to store payloads at all rather than writing them in the
   clear. This is the important half: the previous behaviour was to store
   cleartext silently, with the exposure documented only in a docstring.
   Off means *no payload on disk*, not *payload on disk unencrypted*.

Subkeys are derived per purpose with HKDF-SHA256, so the same key file can
serve the profile cache, and anything else that later needs one, without the
two sharing a keystream.

**What this is not.** It is not a substitute for a passphrase: the key sits
next to the data on the same host, so it protects against a copied file, a
backup, a stale disk image and accidental publication — not against an
attacker who already has read access to the whole directory tree. That
sentence belongs in the DPIA next to the control, and it is in
``docs/PERFORMANCE.md`` and the compliance register.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = [
    "CONTEXTS",
    "ENVELOPE_MAGIC",
    "KEY_ENV",
    "KEY_FILE_ENV",
    "KEYS_DIR_ENV",
    "AtRestCipher",
    "AtRestStatus",
    "default_key_path",
    "get_cipher",
    "key_fingerprint",
    "looks_encrypted",
    "looks_like_encrypted_text",
    "reset_cipher_cache",
    "status",
]

#: ``$MESH_AT_REST_KEY`` — the key itself, base64 or hex.
KEY_ENV = "MESH_AT_REST_KEY"
#: ``$MESH_AT_REST_KEY_FILE`` — a file holding the key in the same encodings.
KEY_FILE_ENV = "MESH_AT_REST_KEY_FILE"
#: ``$MESH_KEYS_DIR`` — directory where the key is generated if absent.
KEYS_DIR_ENV = "MESH_KEYS_DIR"
#: ``$MESH_AT_REST`` — ``off`` disables encryption explicitly (and with it,
#: every payload store). Anything else, including unset, means "use it if a
#: key is available".
MODE_ENV = "MESH_AT_REST"

#: Default file name inside ``$MESH_KEYS_DIR``.
KEY_FILENAME = "at-rest.key"

#: Prefix on every ciphertext, so a reader can tell an encrypted blob from a
#: JSON payload without guessing and without trying to decrypt it.
ENVELOPE_MAGIC = b"MSAR1"

#: HKDF salt. Versioned: changing the derivation invalidates old ciphertexts,
#: which is a deliberate act, not a refactor.
_HKDF_SALT = b"mesh-silos/at-rest/v1"
#: AES-GCM nonce length. 96 bits is the size GCM is specified for.
_NONCE_BYTES = 12

#: Purposes the key is stretched into. One subkey per store, so a weakness in
#: one does not become a weakness in the other.
CONTEXTS: tuple[str, ...] = ("profile-cache",)


class AtRestError(RuntimeError):
    """Raised when a payload cannot be encrypted or decrypted."""


@dataclass(frozen=True)
class AtRestStatus:
    """What is in force, in a form a health check and a human can both read."""

    enabled: bool
    source: str
    detail: str
    key_fingerprint: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "source": self.source,
            "detail": self.detail,
            "key_fingerprint": self.key_fingerprint,
        }


def _decode_key(raw: str) -> bytes | None:
    """Accept base64, base64url or hex; return 32 bytes or ``None``."""
    text = raw.strip()
    if not text:
        return None
    for decode in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            candidate = decode(text)
        except (binascii.Error, ValueError):
            continue
        if len(candidate) == 32:
            return candidate
    try:
        candidate = bytes.fromhex(text)
    except ValueError:
        return None
    return candidate if len(candidate) == 32 else None


def key_fingerprint(key: bytes) -> str:
    """A short, non-reversible label for a key, safe to log and to compare.

    First 16 hex characters of the SHA-256 of the key. Two deployments can
    tell whether they hold the same key without either disclosing it, and a
    log line can name the key without leaking it.
    """
    return hashlib.sha256(b"mesh-silos/at-rest/fingerprint" + key).hexdigest()[:16]


def default_key_path(keys_dir: Path | str) -> Path:
    """``<keys_dir>/at-rest.key``. Explicit, never derived from the CWD."""
    return Path(keys_dir) / KEY_FILENAME


def looks_encrypted(blob: bytes) -> bool:
    """Whether ``blob`` carries this module's envelope prefix."""
    return blob[: len(ENVELOPE_MAGIC)] == ENVELOPE_MAGIC


def looks_like_encrypted_text(text: str) -> bool:
    """Whether a stored TEXT column holds one of our ciphertexts.

    :func:`looks_encrypted` cannot answer this: what a TEXT column holds is the
    base64 *of* the envelope, so its first bytes are ``TVNBUjE`` rather than
    ``MSAR1``. Reading the raw prefix would say "not encrypted" about a payload
    that is, and the caller's fallback branch — JSON — would then report a parse
    error instead of the truth ("this was written with a key that is not here").
    """
    try:
        raw = base64.urlsafe_b64decode(text.encode("ascii"))
    except (binascii.Error, ValueError, UnicodeEncodeError):
        return False
    return looks_encrypted(raw)


class AtRestCipher:
    """AES-256-GCM with a subkey derived per context.

    Instances are cheap and immutable; the expensive part (key derivation)
    happens once per context and is cached on the instance.
    """

    def __init__(self, key: bytes, *, source: str) -> None:
        if len(key) != 32:
            raise AtRestError(f"at-rest key must be 32 bytes, got {len(key)}")
        self._key = key
        self.source = source
        self._derived: dict[str, bytes] = {}

    # ---- key derivation ----------------------------------------------------

    def _subkey(self, context: str) -> bytes:
        if context in self._derived:
            return self._derived[context]
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        derived = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=_HKDF_SALT,
            info=f"mesh-silos/at-rest/v1/{context}".encode(),
        ).derive(self._key)
        self._derived[context] = derived
        return derived

    @property
    def fingerprint(self) -> str:
        return key_fingerprint(self._key)

    # ---- bytes -------------------------------------------------------------

    def encrypt(self, plaintext: bytes, *, context: str = "profile-cache") -> bytes:
        """``MAGIC || nonce || ciphertext+tag``.

        The nonce is random per call, so encrypting the same payload twice
        gives different bytes — which is what makes it safe to encrypt a
        payload whose first 32 bytes may be identical across columns.
        """
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if looks_encrypted(plaintext):  # pragma: no cover - caller error guard
            raise AtRestError("refusing to double-encrypt a payload")
        nonce = secrets.token_bytes(_NONCE_BYTES)
        blob = AESGCM(self._subkey(context)).encrypt(nonce, plaintext, None)
        return ENVELOPE_MAGIC + nonce + blob

    def decrypt(self, blob: bytes, *, context: str = "profile-cache") -> bytes:
        """Inverse of :meth:`encrypt`. Raises :class:`AtRestError` on tampering."""
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if not looks_encrypted(blob):
            raise AtRestError("payload does not carry the at-rest envelope prefix")
        body = blob[len(ENVELOPE_MAGIC):]
        if len(body) <= _NONCE_BYTES:
            raise AtRestError("payload is too short to be a ciphertext")
        nonce, ciphertext = body[:_NONCE_BYTES], body[_NONCE_BYTES:]
        try:
            return AESGCM(self._subkey(context)).decrypt(nonce, ciphertext, None)
        except InvalidTag as exc:
            raise AtRestError(
                "payload failed authentication: wrong key, or the file was altered"
            ) from exc

    # ---- text --------------------------------------------------------------

    def encrypt_text(self, text: str, *, context: str = "profile-cache") -> str:
        """Same as :meth:`encrypt`, base64url-encoded for a TEXT column."""
        raw = self.encrypt(text.encode("utf-8"), context=context)
        return base64.urlsafe_b64encode(raw).decode("ascii")

    def decrypt_text(self, text: str, *, context: str = "profile-cache") -> str:
        try:
            raw = base64.urlsafe_b64decode(text.encode("ascii"))
        except (binascii.Error, ValueError) as exc:
            raise AtRestError("stored payload is not valid base64") from exc
        return self.decrypt(raw, context=context).decode("utf-8")

    def reveal(self) -> dict[str, object]:
        """Serialisable description. Never includes the key."""
        return {"enabled": True, "source": self.source, "key_fingerprint": self.fingerprint}


def _key_from_env() -> tuple[bytes | None, str, str]:
    """Resolve the key. Returns ``(key, source, detail)``."""
    raw = os.environ.get(KEY_ENV)
    if raw:
        key = _decode_key(raw)
        if key is None:
            return None, "env", (
                f"${KEY_ENV} is set but is not a 32-byte base64/hex key, so it was "
                f"ignored and encryption is OFF"
            )
        return key, "env", f"${KEY_ENV}"

    path_env = os.environ.get(KEY_FILE_ENV)
    if path_env:
        path = Path(path_env)
        if path.is_file():
            key = _decode_key(path.read_text(encoding="utf-8"))
            if key is not None:
                return key, "file", f"${KEY_FILE_ENV}={path}"
            return None, "file", (
                f"{path} does not contain a 32-byte base64/hex key, so it was "
                f"ignored and encryption is OFF"
            )
        return None, "file", (
            f"${KEY_FILE_ENV}={path} does not exist, so encryption is OFF"
        )

    keys_dir = os.environ.get(KEYS_DIR_ENV)
    if not keys_dir:
        return None, "none", (
            "no key configured ($MESH_AT_REST_KEY, $MESH_AT_REST_KEY_FILE or "
            "$MESH_KEYS_DIR). Profile payloads are NOT written to disk at all while "
            "this is the case — see the cache's store()."
        )
    path = default_key_path(keys_dir)
    if path.is_file():
        key = _decode_key(path.read_text(encoding="utf-8"))
        if key is not None:
            return key, "generated", f"{path} (existing)"
        return None, "generated", (
            f"{path} exists but is not a 32-byte base64/hex key; encryption is OFF"
        )
    # Generate, restrict, and say where it went.
    key = secrets.token_bytes(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        from .permissions import restrict_file

        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(base64.b64encode(key).decode("ascii") + "\n")
        protection = restrict_file(path)
    except OSError as exc:
        return None, "generated", (
            f"could not create {path} ({exc}); encryption is OFF rather than "
            f"writing a key somewhere unprotected"
        )
    logger.info(
        "at-rest key generated at %s (%s); fingerprint %s. Back this file up with "
        "the data it protects, or the encrypted cache cannot be read again.",
        path, protection, key_fingerprint(key),
    )
    return key, "generated", f"{path} (created now, {protection})"


_cached: AtRestCipher | None = None
_cached_detail: str = ""
_cache_resolved = False


def reset_cipher_cache() -> None:
    """Forget the resolved key. For tests, and for a re-read after rotation."""
    global _cached, _cached_detail, _cache_resolved
    _cached = None
    _cached_detail = ""
    _cache_resolved = False


def get_cipher(*, refresh: bool = False) -> AtRestCipher | None:
    """The process-wide cipher, or ``None`` when encryption is off.

    ``None`` is a legitimate, loud answer: the caller must then decline to
    persist payloads rather than persist them in the clear.
    """
    global _cached, _cached_detail, _cache_resolved
    if _cache_resolved and not refresh:
        return _cached
    _cache_resolved = True

    mode = (os.environ.get(MODE_ENV) or "").strip().lower()
    if mode in ("off", "0", "no", "false", "disabled"):
        _cached, _cached_detail = None, f"${MODE_ENV}={mode} (explicitly disabled)"
        return None

    key, source, detail = _key_from_env()
    _cached_detail = detail
    if key is None:
        _cached = None
        logger.warning("encryption at rest is OFF: %s", detail)
        return None
    _cached = AtRestCipher(key, source=source)
    return _cached


def status() -> AtRestStatus:
    """What encryption at rest is doing right now, and why."""
    cipher = get_cipher()
    if cipher is None:
        return AtRestStatus(False, "none", _cached_detail or "not resolved", None)
    return AtRestStatus(True, cipher.source, _cached_detail, cipher.fingerprint)
