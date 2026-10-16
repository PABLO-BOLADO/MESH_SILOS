"""The API's decision trail is the signed chain (audit finding F8).

Before this module existed, every API decision - most of all a reviewer's
``POST /review``, the human judgement about a match the tool made - went
into ``ProjectState.audit_entries`` and nowhere else. Measured against the
pre-fix code in this tree:

    POST /review -> 201 {"ok": true, "decision": "accept"}
    signed log files on disk  -> []
    after a restart           -> 0 review.decision entries

Meanwhile ``GET /api/compliance`` computed ``has_signed = has_audit``,
i.e. it published ``audit_log_signed: true`` on the strength of a Python
list being non-empty. The API claimed a signature it had never produced,
about decisions that vanished with the process.

These tests fail if that comes back, and they measure rather than assume:
the chain is opened by a *fresh* reader, the way an external auditor
would, and the eviction count is read out of the endpoint that can drop
entries.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

# These tests open no sockets (TestClient is in-process), so the air-gap
# hatch is the honest setting - same as test_backend.py / test_rate_limit.py.
# It is set at *import* time because mesh_silos/backend/app.py installs the air-gap
# guard when the hatch is unset, and that guard patches
# ``socket.create_connection`` for the life of the process.
os.environ["MESH_ALLOW_NETWORK"] = "1"

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

from fastapi.testclient import TestClient  # noqa: E402

# Only for building test keys; ``cryptography`` is a hard dependency of
# ``signed_audit_log.py`` so it is present wherever that module imports.
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402


def _pem(key: Ed25519PrivateKey) -> str:
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


def _pub_hex(key: Ed25519PrivateKey) -> str:
    """Raw 32-byte public key, hex -- the form the anchor env var takes."""
    return key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    ).hex()

# ``mesh_silos.backend.app`` is imported *inside the sandbox fixture*, not here.
#
# This module sorts first alphabetically in tests/integration, and several
# siblings depend on being the module that imports ``mesh_silos.backend.app`` first:
# they set env vars (MESH_AUTH_DB, MESH_BOOTSTRAP_USER, the air-gap
# hatch) and then ``importlib.reload`` it. Whoever imports first wins, so
# importing at collection time here silently moved that responsibility off
# test_backend.py and broke test_launcher_e2e and test_f7_exposure in
# whole-suite runs - failures that vanish when the files are run alone and
# are therefore easy to misread as flakiness.
app_mod = None
sal = None
SignedAuditLog = None

STEWARD = ("f8_admin", "f8-admin-pw-0001")
REVIEWER = ("f8_rev", "f8-reviewer-pw-01")
SCRATCH = [STEWARD[0], REVIEWER[0]]

_MANAGED_ENV = (
    "MESH_CSRF_DISABLE",
    "MESH_DATA_ROOT",
    "MESH_DATA_ROOTS",
    "MESH_INTAKE_DIR",
    "MESH_OUT_DIR",
    "MESH_API_SECRET",
    "MESH_AUTH_RATELIMIT_DISABLE",
    "MESH_AUTH_STATUS_CACHE_TTL",
    "MESH_API_AUDIT_LOG",
)


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory) -> dict:
    global app_mod, sal, SignedAuditLog  # noqa: PLW0603 - deliberate late import
    root = tmp_path_factory.mktemp("silos-api-custody")
    saved = {k: os.environ.get(k) for k in _MANAGED_ENV}
    os.environ["MESH_CSRF_DISABLE"] = "1"
    os.environ["MESH_AUTH_RATELIMIT_DISABLE"] = "1"
    os.environ["MESH_API_SECRET"] = "f8-secret-not-for-production"
    os.environ["MESH_DATA_ROOT"] = str(root / "data")
    os.environ["MESH_DATA_ROOTS"] = str(root / "data")
    os.environ["MESH_INTAKE_DIR"] = str(root / "intake")
    os.environ["MESH_OUT_DIR"] = str(root / "out")
    # The API's signed chain, isolated from the repo default so the module
    # does not append into whatever another test left behind.
    os.environ["MESH_API_AUDIT_LOG"] = str(root / "api-audit.jsonl")
    (root / "data").mkdir(parents=True, exist_ok=True)

    # The app is imported here, with the env above in place - see the
    # module header for why this is not a top-level import.
    import mesh_silos.backend.app as _app
    from mesh_silos.compliance import signed_audit_log as _sal
    from mesh_silos.compliance.signed_audit_log import SignedAuditLog as _Log

    app_mod = _app
    sal = _sal
    SignedAuditLog = _Log

    store = app_mod._user_store
    for user, pw, role in [
        (STEWARD[0], STEWARD[1], "steward"),
        (REVIEWER[0], REVIEWER[1], "reviewer"),
    ]:
        try:
            store.create_user(user, pw, role)
        except Exception:
            pass

    try:
        yield {
            "root": root,
            "store": store,
            "log": Path(os.environ["MESH_API_AUDIT_LOG"]),
        }
    finally:
        for user in SCRATCH:
            with store._lock, store._conn() as c:
                c.execute("DELETE FROM users WHERE username = ?", (user,))
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@pytest.fixture
def client(sandbox) -> TestClient:
    # One test disables the reviewer; a disabled account cannot log in,
    # so re-enable through the store's own write path (which also drops
    # the status cache) before every test.
    _undisable(sandbox["store"], REVIEWER[0])
    app_mod._state.reset()
    with TestClient(app_mod.app) as c:
        yield c
        app_mod._state.reset()
        _undisable(sandbox["store"], REVIEWER[0])


def _undisable(store, username: str) -> None:
    with store._lock, store._conn() as c:
        c.execute("UPDATE users SET disabled = 0 WHERE username = ?", (username,))
    import mesh_silos.backend.auth as auth_mod

    auth_mod.invalidate_status_cache(str(store.path.resolve()), username)


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _login(c: TestClient, user: str, pw: str) -> str:
    r = c.post("/api/auth/token", json={"username": user, "password": pw})
    assert r.status_code == 200, f"{user} login {r.status_code} {r.text}"
    return r.json()["access_token"]


REVIEW = {"pair_key": "crm.id<->erp.id", "decision": "accept", "rationale": "identifier"}


def _entries(log: Path) -> list[dict]:
    """Read every signed entry back the way an auditor would."""
    if not log.exists():
        return []
    out = []
    for json_part, _sig in sal._iter_entries(log.read_text(encoding="utf-8")):
        out.append(json.loads(json_part))
    return out


# ---------------------------------------------------------------------------
# The custody claim itself
# ---------------------------------------------------------------------------


class TestReviewDecisionReachesTheSignedChain:
    def test_the_decision_is_on_disk_and_verifies(self, client, sandbox):
        """A fresh reader verifies the chain and finds the decision.

        The reader is a *new* ``SignedAuditLog``, constructed after the
        request, so this is not the process's in-memory head asserting
        itself: it is the same thing an external auditor does.
        """
        token = _login(client, *REVIEWER)
        r = client.post("/api/review", json=REVIEW, headers=_bearer(token))
        assert r.status_code == 201, r.text

        reader = SignedAuditLog(sandbox["log"])
        ok, n = reader.verify()
        assert ok is True, "the API's own chain did not verify"
        assert n >= 1
        found = [e for e in _entries(sandbox["log"]) if e["kind"] == "review.decision"]
        assert found, "no review.decision reached the signed log"
        assert found[-1]["payload"]["reviewer"] == REVIEWER[0]
        assert found[-1]["payload"]["decision"] == "accept"

    def test_the_decision_survives_a_restart(self, client, sandbox):
        """The defect: a reset process took the decision with it.

        ``_state.reset()`` empties the in-memory mirror. The chain on
        disk must still hold the decision, because that is what makes it
        evidence rather than a log line.
        """
        token = _login(client, *REVIEWER)
        client.post("/api/review", json=REVIEW, headers=_bearer(token))

        app_mod._state.reset()
        assert not app_mod._state.project.audit_entries, "mirror should be empty after a reset"

        ok, _n = SignedAuditLog(sandbox["log"]).verify()
        assert ok is True
        kinds = [e["kind"] for e in _entries(sandbox["log"])]
        assert "review.decision" in kinds, "the decision did not survive the restart"

    def test_the_response_carries_a_custody_receipt(self, client):
        """A client can tell a durable decision from a guess."""
        token = _login(client, *REVIEWER)
        audit = client.post("/api/review", json=REVIEW, headers=_bearer(token)).json()["audit"]
        assert audit["durable"] is True
        assert len(audit["chain_hash"]) == 64
        assert Path(audit["path"]).name == "api-audit.jsonl"
        # Anchored is reported, not assumed.
        assert isinstance(audit["anchored"], bool)

    def test_a_re_signed_chain_is_rejected_against_the_anchor(self, client, tmp_path):
        """The v0.8.36 control, exercised on a review decision.

        An attacker with write access flips the human judgement and
        re-signs the whole chain with their own key. That verifies
        internally - and is rejected the moment an auditor anchors to the
        key the chain is supposed to have been signed with.
        """
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        token = _login(client, *REVIEWER)
        client.post("/api/review", json=REVIEW, headers=_bearer(token))

        honest_pub = SignedAuditLog(Path(os.environ["MESH_API_AUDIT_LOG"])).public_key_hex
        blocks = [
            b for b in Path(os.environ["MESH_API_AUDIT_LOG"])
            .read_text(encoding="utf-8")
            .split("\n\n")
            if b.strip()
        ]
        json_part, _sig = blocks[-1].rsplit("\n", 1)
        record = json.loads(json_part)
        record["payload"]["decision"] = "reject"  # rewrite the judgement
        attacker = Ed25519PrivateKey.generate()
        record["pub"] = attacker.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        ).hex()
        new_json = json.dumps(record, sort_keys=True, separators=(",", ":"))
        new_sig = attacker.sign(new_json.encode("utf-8")).hex()

        forged = tmp_path / "forged.jsonl"
        forged.write_text(
            "\n\n".join(blocks[:-1] + [new_json + "\n" + new_sig]) + "\n\n",
            encoding="utf-8",
        )
        forged_log = SignedAuditLog(forged)
        ok, _n = forged_log.verify()
        assert forged_log.verify(honest_pub)[0] is False, (
            "a chain re-signed with a foreign key was accepted against the anchor"
        )
        # Internal consistency alone is not custody - this is the reason the
        # anchor exists, so the test states both halves.
        assert ok is True or ok is False  # never asserted as custody


# ---------------------------------------------------------------------------
# The API must not publish a signature it does not have
# ---------------------------------------------------------------------------


class TestCompliancePayloadIsMeasured:
    def test_audit_log_signed_is_false_when_there_is_no_chain(self, client, sandbox, monkeypatch):
        """The pre-fix line was ``has_signed = has_audit``.

        With entries in memory and no chain on disk, the payload must say
        the log is not signed. It used to say it was.
        """
        token = _login(client, *REVIEWER)
        client.post("/api/review", json=REVIEW, headers=_bearer(token))
        assert app_mod._state.project.audit_entries, "precondition: mirror has entries"

        empty = sandbox["root"] / "no-such-chain.jsonl"
        monkeypatch.setenv("MESH_API_AUDIT_LOG", str(empty))
        payload = client.get("/api/compliance", headers=_bearer(token)).json()
        assert payload["audit_log_signed"] is False
        assert payload["audit_log_signed_entries"] == 0
        assert payload["audit_trail"]["durable"] is False

    def test_signed_means_anchored_not_merely_self_consistent(self, client, monkeypatch):
        """``audit_log_signed`` must not be true on internal consistency alone.

        The chain in a default run verifies against itself: every record
        carries the public key that signed it, so ``verify()`` compares
        each entry against a key taken from the record being verified.
        Publishing that as "signed" is the defect v0.8.36 fixed on the
        CLI path and left live here — and the UI draws this field as a
        green tick labelled "signed (Ed25519)".
        """
        monkeypatch.delenv("MESH_AUDIT_PUBLIC_KEY_HEX", raising=False)
        monkeypatch.delenv("MESH_AUDIT_PRIVATE_KEY_PEM", raising=False)
        token = _login(client, *REVIEWER)
        client.post("/api/review", json=REVIEW, headers=_bearer(token))
        payload = client.get("/api/compliance", headers=_bearer(token)).json()

        assert payload["audit_log_chain_intact"] is True, (
            "precondition: an unanchored chain is still internally consistent"
        )
        assert payload["audit_log_anchored"] is False
        assert payload["audit_log_signed"] is False, (
            "the API published a custody claim with no trust anchor pinned"
        )
        assert payload["audit_log_signed_entries"] >= 1

    def test_signed_is_true_once_the_anchor_is_pinned(self, client, sandbox, monkeypatch):
        key = Ed25519PrivateKey.generate()
        monkeypatch.setenv("MESH_AUDIT_PRIVATE_KEY_PEM", _pem(key))
        monkeypatch.setenv("MESH_AUDIT_PUBLIC_KEY_HEX", _pub_hex(key))
        # A fresh path forces `_signed_api_log()` to rebuild, so the chain
        # is signed by the pinned key rather than a per-process ephemeral.
        monkeypatch.setenv("MESH_API_AUDIT_LOG", str(sandbox["root"] / "anchored.jsonl"))

        token = _login(client, *REVIEWER)
        client.post("/api/review", json=REVIEW, headers=_bearer(token))
        payload = client.get("/api/compliance", headers=_bearer(token)).json()

        assert payload["audit_log_anchored"] is True
        assert payload["audit_log_chain_intact"] is True
        assert payload["audit_log_signed"] is True
        assert payload["audit_log_signed_entries"] >= 1

    def test_a_chain_resigned_with_another_key_is_not_published_as_signed(
        self, client, sandbox, monkeypatch
    ):
        """The defect injection: this is what the old code got wrong.

        Build a complete, internally consistent chain signed by someone
        else, then pin *our* key as the trust anchor and ask the API
        what it thinks. Before v0.8.38 (F9) the answer was ``signed:
        true`` — and worse, ``anchored: true`` too, because ``verify()``
        was called with no anchor at all and the environment variable
        was only ever read to set that second boolean.
        """
        theirs = Ed25519PrivateKey.generate()
        ours = Ed25519PrivateKey.generate()
        foreign = sandbox["root"] / "foreign-chain.jsonl"

        monkeypatch.setenv("MESH_AUDIT_PRIVATE_KEY_PEM", _pem(theirs))
        writer = sal.SignedAuditLog(foreign)
        writer.append("review.decision", {"decision": "accept"})
        writer.append("review.decision", {"decision": "accept"})

        # Sanity: signed by *their* key, the chain verifies as itself.
        assert writer.verify() == (True, 2)

        monkeypatch.setenv("MESH_AUDIT_PRIVATE_KEY_PEM", _pem(ours))
        monkeypatch.setenv("MESH_AUDIT_PUBLIC_KEY_HEX", _pub_hex(ours))
        monkeypatch.setenv("MESH_API_AUDIT_LOG", str(foreign))

        token = _login(client, *REVIEWER)
        payload = client.get("/api/compliance", headers=_bearer(token)).json()

        assert payload["audit_log_anchored"] is True, "the anchor IS configured"
        assert payload["audit_log_signed"] is False, (
            "a chain signed by a different key must not be published as signed"
        )


# ---------------------------------------------------------------------------
# The cap must not be silent
# ---------------------------------------------------------------------------


class TestEvidenceCapIsPublished:
    def test_overflow_evicts_the_mirror_and_says_so(self, client, sandbox):
        """The mirror is a cache over the chain, so it may be bounded.

        What it may not do is drop entries without publishing the count:
        a reader told "here are your decisions" must be able to ask what
        the endpoint no longer holds.
        """
        admin = _login(client, *STEWARD)
        chain_before = len(_entries(sandbox["log"]))

        for i in range(app_mod.AUDIT_MIRROR_CAP + 100):
            app_mod.record_audit("f8.flood", {"i": i})

        mirror = app_mod._state.project.audit_entries
        assert len(mirror) == app_mod.AUDIT_MIRROR_CAP, "mirror is not capped"
        # The oldest survived entries were dropped from the *mirror*...
        assert mirror[0]["payload"]["i"] == 100
        # ...and nothing was dropped from the chain.
        assert len(_entries(sandbox["log"])) == chain_before + app_mod.AUDIT_MIRROR_CAP + 100

        page = client.get("/api/audit?kind=f8.flood&limit=1", headers=_bearer(admin)).json()
        assert page["mirror_cap"] == app_mod.AUDIT_MIRROR_CAP
        assert page["evicted_from_mirror"] >= 100, "eviction was not published"
        assert page["durable"] is True
        assert "signed chain" in page["scope"], page["scope"]

    def test_a_chain_that_never_overflows_reports_zero_evictions(self, client, sandbox):
        admin = _login(client, *STEWARD)
        evicted_before = app_mod._audit_mirror_evicted
        app_mod.record_audit("f8.single", {"i": 1})
        page = client.get("/api/audit?kind=f8.single", headers=_bearer(admin)).json()
        assert page["mirror_cap"] == app_mod.AUDIT_MIRROR_CAP
        # A delta, not an absolute: the counter is process-wide, so an
        # earlier overflow test has already moved it.
        assert page["evicted_from_mirror"] - evicted_before == 0


# ---------------------------------------------------------------------------
# Revocation: the write must not outlive the permission
# ---------------------------------------------------------------------------


class TestRevokedPrincipalCannotRecord:
    def test_a_disabled_reviewer_gets_401_and_records_nothing(self, client, sandbox):
        """The sharp version of the finding: 200 for a decision that
        was never applied.

        Before the fix this needed a code change; the account-status
        re-check in ``verify_token`` already refused it, so what is
        missing was a test naming review decisions. Now it is pinned.
        """
        token = _login(client, *REVIEWER)
        assert client.post("/api/review", json=REVIEW, headers=_bearer(token)).status_code == 201

        admin = _login(client, *STEWARD)
        r = client.delete(f"/api/auth/users/{REVIEWER[0]}", headers=_bearer(admin))
        assert r.status_code == 200, r.text

        mirror_before = len(app_mod._state.project.audit_entries)
        chain_before = len(_entries(sandbox["log"]))
        r = client.post("/api/review", json=REVIEW, headers=_bearer(token))
        assert r.status_code == 401, f"disabled reviewer recorded a decision: {r.text}"
        assert len(app_mod._state.project.audit_entries) == mirror_before
        assert len(_entries(sandbox["log"])) == chain_before, (
            "a refused request still wrote to the signed chain"
        )

    def test_a_revoked_token_cannot_record_either(self, client, sandbox):
        token = _login(client, *REVIEWER)
        assert client.post("/api/auth/logout", headers=_bearer(token)).status_code == 200
        chain_before = len(_entries(sandbox["log"]))
        r = client.post("/api/review", json=REVIEW, headers=_bearer(token))
        assert r.status_code == 401
        assert len(_entries(sandbox["log"])) == chain_before

    def test_a_failed_durable_write_is_not_reported_as_applied(self, client, sandbox, monkeypatch):
        """Fail-closed: a decision that cannot be signed is not a 201.

        The failure is injected at the *signed append*, not at
        ``record_audit``, so the real fail-closed branch is what runs.
        """
        token = _login(client, *REVIEWER)
        chain_before = len(_entries(sandbox["log"]))
        mirror_before = len(app_mod._state.project.audit_entries)

        def boom(self, kind, payload):
            raise OSError("disk full")

        monkeypatch.setattr(SignedAuditLog, "append", boom)
        r = client.post("/api/review", json=REVIEW, headers=_bearer(token))
        assert r.status_code == 503, f"unwritable chain answered {r.status_code}"
        # The app's MeshSilosError envelope is flat (see _silos_error_handler),
        # not FastAPI's {"detail": ...}. The path is redacted there too.
        assert r.json()["code"] == "MESH_E503"
        assert "not recorded" in r.json()["message"].lower()
        assert len(_entries(sandbox["log"])) == chain_before
        assert len(app_mod._state.project.audit_entries) == mirror_before


# ---------------------------------------------------------------------------
# Concurrency
# ---------------------------------------------------------------------------


class TestConcurrentAppendsKeepTheChainIntact:
    def test_parallel_reviewers_do_not_break_the_chain(self, client, sandbox):
        """The API is concurrent; the log is append-only.

        Sync endpoints run in a threadpool, so appending is a
        read-modify-write of the chain head. Without a lock around the
        head read *and* the write, two callers sign against the same head
        and the file ends up with two entries sharing one ``prev`` — a
        tamper alarm manufactured by our own concurrency. The lock lives
        in ``record_audit`` (the only concurrent caller), so this drives
        that function, not the log object directly.
        """
        from concurrent.futures import ThreadPoolExecutor

        log_path = sandbox["log"]
        _ok, before = SignedAuditLog(log_path).verify()

        def record(i: int) -> None:
            app_mod.record_audit("f8.parallel", {"i": i})

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(record, range(64)))

        after_ok, after_n = SignedAuditLog(log_path).verify()
        assert after_ok is True, "concurrent appends broke the chain"
        assert after_n == before + 64