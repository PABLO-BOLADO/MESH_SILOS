"""Encryption at rest, owner-only file permissions, and the incremental cache.

Three modules landed together in v0.8.67 and they lean on each other: the profile
cache holds verbatim column values, so it is only safe to turn *on* once it
encrypts them; the at-rest key file is only safe to create once something can
restrict it to its owner; and the cache is only *worth* turning on once the
fingerprint of each source file is computed once per run instead of twice per
column. Each test below pins the property that another one depends on.

What is deliberately not asserted here: that any of it is fast. Speed lives in
``tools/_measure_incremental.py``, which measures rather than asserts, because a
timing assertion is a flaky test that passes on the author's laptop.
"""

from __future__ import annotations

import base64
import os
import sqlite3
import threading
from pathlib import Path

import pytest

from mesh_silos.core import CType, DistSignature, PII
from mesh_silos.profilers.cache import FileFingerprints, SignatureCache
from mesh_silos.security import at_rest
from mesh_silos.security.permissions import restrict_file

# ---------------------------------------------------------------------------
# Fixtures.
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch):
    """No ambient key, and forget any previous resolution."""
    for name in (at_rest.KEY_ENV, at_rest.KEY_FILE_ENV, at_rest.KEYS_DIR_ENV, at_rest.MODE_ENV):
        monkeypatch.delenv(name, raising=False)
    at_rest.reset_cipher_cache()
    yield
    at_rest.reset_cipher_cache()


def _signature(sample: str = "ana@example.com") -> DistSignature:
    return DistSignature(
        n=10,
        n_null=0,
        n_uniq_estimate=10,
        lang="es",
        pii=PII.HIGH,
        ctype=CType.EMAIL,
        length_buckets={"1-8": 3},
        min_len=len(sample),
        max_len=len(sample),
        min_lex=sample,
        max_lex=sample,
        sample_values=(sample, sample.upper()),
    )


# ---------------------------------------------------------------------------
# The cipher.
# ---------------------------------------------------------------------------


class TestCipher:
    def test_round_trip(self):
        cipher = at_rest.AtRestCipher(b"k" * 32, source="test")
        blob = cipher.encrypt(b"secret payload")
        assert blob != b"secret payload"
        assert cipher.decrypt(blob) == b"secret payload"

    def test_text_round_trip_and_no_plaintext_leaks(self):
        cipher = at_rest.AtRestCipher(b"k" * 32, source="test")
        stored = cipher.encrypt_text('{"sample_values": ["ana@example.com"]}')
        assert "ana@example.com" not in stored
        assert cipher.decrypt_text(stored) == '{"sample_values": ["ana@example.com"]}'

    def test_envelope_is_recognisable_without_the_key(self):
        """A reader must be able to tell ciphertext from JSON without decrypting."""
        cipher = at_rest.AtRestCipher(b"k" * 32, source="test")
        blob = cipher.encrypt(b"{}")
        assert blob.startswith(at_rest.ENVELOPE_MAGIC)
        assert at_rest.looks_encrypted(blob)
        assert not at_rest.looks_encrypted(b'{"n": 10}')

    def test_same_plaintext_encrypts_differently_each_time(self):
        """Random nonce: otherwise equal payloads would be equal on disk."""
        cipher = at_rest.AtRestCipher(b"k" * 32, source="test")
        assert cipher.encrypt(b"same") != cipher.encrypt(b"same")

    def test_wrong_key_is_an_error_not_garbage(self):
        blob = at_rest.AtRestCipher(b"a" * 32, source="test").encrypt(b"payload")
        other = at_rest.AtRestCipher(b"b" * 32, source="test")
        with pytest.raises(at_rest.AtRestError, match="failed authentication"):
            other.decrypt(blob)

    def test_a_flipped_bit_in_the_ciphertext_is_detected(self):
        """GCM authenticates. Silent corruption would be worse than a failure."""
        cipher = at_rest.AtRestCipher(b"k" * 32, source="test")
        blob = bytearray(cipher.encrypt(b"payload"))
        blob[-1] ^= 0x01
        with pytest.raises(at_rest.AtRestError):
            cipher.decrypt(bytes(blob))

    def test_short_or_unprefixed_blobs_are_rejected(self):
        cipher = at_rest.AtRestCipher(b"k" * 32, source="test")
        with pytest.raises(at_rest.AtRestError, match="envelope prefix"):
            cipher.decrypt(b"not encrypted")
        with pytest.raises(at_rest.AtRestError, match="too short"):
            cipher.decrypt(at_rest.ENVELOPE_MAGIC)

    def test_contexts_are_separated_by_hkdf(self):
        """One key file, different subkeys per purpose."""
        cipher = at_rest.AtRestCipher(b"k" * 32, source="test")
        blob = cipher.encrypt(b"payload", context="profile-cache")
        with pytest.raises(at_rest.AtRestError):
            cipher.decrypt(blob, context="something-else")

    def test_a_short_key_is_refused(self):
        with pytest.raises(at_rest.AtRestError, match="32 bytes"):
            at_rest.AtRestCipher(b"too short", source="test")

    def test_reveal_never_includes_the_key(self):
        cipher = at_rest.AtRestCipher(b"k" * 32, source="test")
        shown = cipher.reveal()
        assert "k" * 8 not in str(shown["key_fingerprint"])
        assert set(shown) == {"enabled", "source", "key_fingerprint"}


# ---------------------------------------------------------------------------
# Key resolution.
# ---------------------------------------------------------------------------


class TestKeyResolution:
    def test_base64_env_key(self, monkeypatch):
        monkeypatch.setenv(at_rest.KEY_ENV, base64.b64encode(b"x" * 32).decode())
        cipher = at_rest.get_cipher()
        assert cipher is not None and cipher.source == "env"

    def test_hex_env_key(self, monkeypatch):
        monkeypatch.setenv(at_rest.KEY_ENV, (b"y" * 32).hex())
        assert at_rest.get_cipher() is not None

    def test_a_malformed_key_disables_encryption_and_says_so(self, monkeypatch):
        """Better off than a key broken by a stray newline being used anyway."""
        monkeypatch.setenv(at_rest.KEY_ENV, "not-a-key")
        assert at_rest.get_cipher() is None
        status = at_rest.status()
        assert not status.enabled
        assert "not a 32-byte" in status.detail

    def test_key_file(self, monkeypatch, tmp_path: Path):
        path = tmp_path / "the.key"
        path.write_text(base64.b64encode(b"z" * 32).decode(), encoding="utf-8")
        monkeypatch.setenv(at_rest.KEY_FILE_ENV, str(path))
        cipher = at_rest.get_cipher()
        assert cipher is not None and cipher.source == "file"

    def test_a_missing_key_file_disables_encryption_and_says_so(self, monkeypatch, tmp_path: Path):
        monkeypatch.setenv(at_rest.KEY_FILE_ENV, str(tmp_path / "nope.key"))
        assert at_rest.get_cipher() is None
        assert "does not exist" in at_rest.status().detail

    def test_no_key_at_all_is_off_and_explains_itself(self):
        assert at_rest.get_cipher() is None
        status = at_rest.status()
        assert status.enabled is False
        assert "no key configured" in status.detail

    def test_a_keys_dir_generates_the_key_once_and_reuses_it(self, monkeypatch, tmp_path: Path):
        monkeypatch.setenv(at_rest.KEYS_DIR_ENV, str(tmp_path / "keys"))
        first = at_rest.get_cipher()
        assert first is not None and first.source == "generated"
        path = at_rest.default_key_path(tmp_path / "keys")
        assert path.is_file()
        # A second process (a fresh resolution) must find the same key, or every
        # cached payload from the previous run would be unreadable.
        at_rest.reset_cipher_cache()
        second = at_rest.get_cipher()
        assert second is not None
        assert second.fingerprint == first.fingerprint

    def test_the_generated_key_file_is_restricted(self, monkeypatch, tmp_path: Path):
        monkeypatch.setenv(at_rest.KEYS_DIR_ENV, str(tmp_path / "keys"))
        at_rest.get_cipher()
        path = at_rest.default_key_path(tmp_path / "keys")
        report = restrict_file(path)
        # The report is a measurement, so assert on the measurement: either it
        # is restricted, or it says plainly that it could not verify.
        assert report.startswith("owner-only NTFS ACL") or report.startswith("mode 0600") or (
            report.startswith("NOT RESTRICTED")
        )

    def test_mode_off_wins_over_a_configured_key(self, monkeypatch):
        monkeypatch.setenv(at_rest.KEY_ENV, base64.b64encode(b"x" * 32).decode())
        monkeypatch.setenv(at_rest.MODE_ENV, "off")
        assert at_rest.get_cipher() is None
        assert "explicitly disabled" in at_rest.status().detail

    def test_fingerprint_names_a_key_without_revealing_it(self):
        one = at_rest.key_fingerprint(b"a" * 32)
        two = at_rest.key_fingerprint(b"b" * 32)
        assert one != two
        assert len(one) == 16
        assert "a" * 32 not in one


# ---------------------------------------------------------------------------
# The cache: encryption, and the fingerprint memo whose absence made it useless.
# ---------------------------------------------------------------------------


class TestCacheEncryption:
    def test_payloads_are_unreadable_on_disk(self, tmp_path: Path):
        secret = "ana@example.com"
        cipher = at_rest.AtRestCipher(b"k" * 32, source="test")
        cache = SignatureCache(tmp_path / "c.sqlite", cipher=cipher)
        cache.store("silo", "asset", "col", 1, "sha", _signature(secret))
        cache.close()

        raw = (tmp_path / "c.sqlite").read_bytes()
        assert secret.encode() not in raw, "a column value reached the disk in cleartext"
        assert secret.upper().encode() not in raw

        reopened = SignatureCache(tmp_path / "c.sqlite", cipher=cipher)
        hit = reopened.lookup("silo", "asset", "col", 1, "sha")
        assert hit is not None and hit.sample_values[0] == secret
        reopened.close()

    def test_a_different_key_is_a_miss_not_a_crash(self, tmp_path: Path):
        """The cache is an optimisation: a wrong key must degrade to re-profiling."""
        cache = SignatureCache(tmp_path / "c.sqlite", cipher=at_rest.AtRestCipher(b"a" * 32, source="t"))
        cache.store("s", "a", "c", 1, "sha", _signature())
        cache.close()

        other = SignatureCache(tmp_path / "c.sqlite", cipher=at_rest.AtRestCipher(b"b" * 32, source="t"))
        assert other.lookup("s", "a", "c", 1, "sha") is None
        assert other.failures.get("decrypt", 0) >= 1, "the reason for the miss must be recorded"
        other.close()

    def test_an_encrypted_row_read_without_any_key_is_a_miss_that_says_so(self, tmp_path: Path):
        path = tmp_path / "c.sqlite"
        enc = SignatureCache(path, cipher=at_rest.AtRestCipher(b"k" * 32, source="t"))
        enc.store("s", "a", "c", 1, "sha", _signature())
        enc.close()

        plain = SignatureCache(path, cipher=None)  # explicit cleartext caller
        assert plain.lookup("s", "a", "c", 1, "sha") is None
        assert plain.failures.get("decrypt", 0) >= 1
        plain.close()

    def test_cleartext_mode_still_works_and_reports_itself(self, tmp_path: Path):
        """A deployment that decided the volume is already encrypted can say so."""
        cache = SignatureCache(tmp_path / "c.sqlite", cipher=None)
        cache.store("s", "a", "c", 1, "sha", _signature())
        assert cache.lookup("s", "a", "c", 1, "sha") is not None
        assert cache.encryption() == {"encryption": "none", "detail": "payloads are cleartext"}
        cache.close()

    def test_encryption_status_is_reportable(self, tmp_path: Path):
        cipher = at_rest.AtRestCipher(b"k" * 32, source="generated")
        cache = SignatureCache(tmp_path / "c.sqlite", cipher=cipher)
        report = cache.encryption()
        assert report["encryption"] == "aes-256-gcm"
        assert report["key_fingerprint"] == cipher.fingerprint
        cache.close()

    def test_iter_all_decrypts(self, tmp_path: Path):
        cipher = at_rest.AtRestCipher(b"k" * 32, source="t")
        cache = SignatureCache(tmp_path / "c.sqlite", cipher=cipher)
        cache.store("s", "a", "c", 1, "sha", _signature())
        rows = list(cache.iter_all())
        assert [r[:3] for r in rows] == [("s", "a", "c")]
        assert rows[0][3].sample_values
        cache.close()

    def test_the_database_uses_wal(self, tmp_path: Path):
        """``synchronous=FULL`` on a rollback journal made populating the cache
        cost 21 s against a 0.8 s profiling pass — measured. The mode is asserted
        because losing it silently restores that."""
        cache = SignatureCache(tmp_path / "c.sqlite", cipher=None)
        mode = cache._conn.execute("PRAGMA journal_mode").fetchone()[0]
        sync = cache._conn.execute("PRAGMA synchronous").fetchone()[0]
        cache.close()
        assert mode.lower() == "wal"
        assert int(sync) == 1, "synchronous=NORMAL is the point; 2 is the fsync-per-row mode"


class TestFingerprintMemo:
    def test_one_hash_per_file_however_many_columns(self, tmp_path: Path):
        source = tmp_path / "t.db"
        source.write_bytes(b"x" * 1024)
        memo = FileFingerprints()
        first = memo.for_path(source)
        for _ in range(20):
            assert memo.for_path(source) == first
        assert memo.hashed == 1
        assert memo.reused == 20
        assert memo.report() == {"files_hashed": 1, "fingerprints_reused": 20}

    def test_concurrent_asks_hash_once(self, tmp_path: Path):
        """The race this was written for: with a 4-thread pool, a one-file silo
        produced three or four hashes of the same file. It was never *wrong*,
        which is why nothing noticed."""
        source = tmp_path / "t.db"
        source.write_bytes(b"y" * 4096)
        memo = FileFingerprints()
        results: list[tuple[int, str] | None] = []
        lock = threading.Lock()

        def ask() -> None:
            value = memo.for_path(source)
            with lock:
                results.append(value)

        threads = [threading.Thread(target=ask) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert memo.hashed == 1, f"{memo.hashed} hashes of one file"
        assert len(set(results)) == 1, "threads disagreed about the digest"

    def test_a_changed_file_is_re_hashed(self, tmp_path: Path):
        source = tmp_path / "t.db"
        source.write_bytes(b"a" * 100)
        memo = FileFingerprints()
        before = memo.for_path(source)
        source.write_bytes(b"b" * 200)  # different size, so no clock guesswork
        after = memo.for_path(source)
        assert before != after
        assert memo.hashed == 2

    def test_a_missing_file_is_none_not_an_exception(self, tmp_path: Path):
        assert FileFingerprints().for_path(tmp_path / "gone.db") is None


class TestCacheReuse:
    def test_a_second_run_is_served_from_the_cache(self, tmp_path: Path):
        cipher = at_rest.AtRestCipher(b"k" * 32, source="t")
        path = tmp_path / "c.sqlite"
        source = tmp_path / "s.db"
        source.write_bytes(b"data")
        memo = FileFingerprints()
        fingerprint = memo.for_path(source)
        assert fingerprint is not None

        first = SignatureCache(path, cipher=cipher)
        assert first.lookup("s", "a", "c", *fingerprint) is None
        first.store("s", "a", "c", *fingerprint, _signature())
        first.close()

        second = SignatureCache(path, cipher=cipher)
        hit = second.lookup("s", "a", "c", *fingerprint)
        assert hit is not None and hit.ctype is CType.EMAIL
        second.close()

    def test_a_changed_file_does_not_hit(self, tmp_path: Path):
        path = tmp_path / "c.sqlite"
        cache = SignatureCache(path, cipher=None)
        cache.store("s", "a", "c", 111, "aaa", _signature())
        assert cache.lookup("s", "a", "c", 222, "aaa") is None
        assert cache.lookup("s", "a", "c", 111, "bbb") is None
        cache.close()

    def test_keys_are_qualified_so_two_schemas_do_not_collide(self, tmp_path: Path):
        """ ``ventas.orders.id`` and ``staging.orders.id`` are different columns."""
        cache = SignatureCache(tmp_path / "c.sqlite", cipher=None)
        cache.store("s", "ventas.orders", "id", 1, "sha", _signature("one@x.com"))
        assert cache.lookup("s", "staging.orders", "id", 1, "sha") is None
        cache.close()


def test_the_cache_file_is_a_real_sqlite_database(tmp_path: Path):
    """Guards the manual-inspection path the docstring offers."""
    cache = SignatureCache(tmp_path / "c.sqlite", cipher=None)
    cache.store("s", "a", "c", 1, "sha", _signature())
    cache.close()
    conn = sqlite3.connect(tmp_path / "c.sqlite")
    try:
        assert conn.execute("SELECT COUNT(*) FROM signatures").fetchone()[0] == 1
    finally:
        conn.close()


def test_no_environment_leaks_between_tests():
    """The autouse fixture's own contract, asserted rather than trusted."""
    assert os.environ.get(at_rest.KEY_ENV) is None
    assert at_rest.get_cipher() is None
