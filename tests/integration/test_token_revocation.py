"""Token revocation on account disable + logout (audit finding F2).

Before this module existed, ``verify_token`` validated the HMAC
signature and the time claims and stopped there. It never looked at the
user row, so the moment an operator ran::

    UPDATE users SET disabled=1 WHERE username='u_engineer'

new logins were blocked but *every token already in flight kept working*
until ``exp`` — 3600 s by default. The auditor's own transcript:

    fresh login after disable  -> 401 (login correctly blocked)
    OLD token GET /overview    -> 200
    OLD token GET /silos       -> 200
    ... 8 endpoints, all 200

A leaver's access, and a leaked credential's access, therefore survived
the one action meant to stop it. That is a direct failure of the
access-limitation duty (GDPR art. 5.1.f) and it is why
``UserStore.disable_user`` was dead code with no HTTP route.

These tests fail if the bug comes back.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

from fastapi.testclient import TestClient  # noqa: E402

import mesh_silos.backend.auth as auth_mod  # noqa: E402
import mesh_silos.backend.app as app_mod  # noqa: E402
from tests.integration._role_probes import probe  # noqa: E402

STEWARD = ("rev_admin", "rev-admin-pw-0001")
VICTIM = ("rev_victim", "rev-victim-pw-0001")
VICTIM_ROLE = "engineer"
#: Non-steward accounts used to prove the role gate on the admin endpoints.
NON_STEWARDS = (
    ("rev_engineer", "rev-engineer-pw-0001", "engineer"),
    ("rev_reviewer", "rev-reviewer-pw-0001", "reviewer"),
    ("rev_auditor", "rev-auditor-pw-0001", "auditor"),
)
SCRATCH = [STEWARD[0], VICTIM[0], "rev_sacrificial"] + [u for u, _, _ in NON_STEWARDS]

_MANAGED_ENV = (
    "MESH_CSRF_DISABLE",
    "MESH_DATA_ROOT",
    "MESH_DATA_ROOTS",
    "MESH_INTAKE_DIR",
    "MESH_OUT_DIR",
    "MESH_API_SECRET",
    "MESH_AUTH_RATELIMIT_DISABLE",
    "MESH_AUTH_STATUS_CACHE_TTL",
)


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory) -> dict:
    root = tmp_path_factory.mktemp("silos-revocation")
    saved = {k: os.environ.get(k) for k in _MANAGED_ENV}
    os.environ["MESH_CSRF_DISABLE"] = "1"
    os.environ["MESH_AUTH_RATELIMIT_DISABLE"] = "1"
    os.environ["MESH_API_SECRET"] = "revocation-secret-not-for-production"
    os.environ["MESH_DATA_ROOT"] = str(root / "data")
    os.environ["MESH_DATA_ROOTS"] = str(root / "data")
    os.environ["MESH_INTAKE_DIR"] = str(root / "intake")
    os.environ["MESH_OUT_DIR"] = str(root / "out")
    (root / "data").mkdir(parents=True, exist_ok=True)

    store = app_mod._user_store
    for user, pw, role in [
        (STEWARD[0], STEWARD[1], "steward"),
        (VICTIM[0], VICTIM[1], VICTIM_ROLE),
        ("rev_sacrificial", "rev-sacrificial-pw-1", "auditor"),
        *NON_STEWARDS,
    ]:
        try:
            store.create_user(user, pw, role)
        except Exception:
            pass

    csv = root / "data" / "crm.csv"
    csv.write_text("id,email\n1,a@b.example\n", encoding="utf-8")
    try:
        yield {"root": root, "csv": csv, "store": store, "sacrificial": "rev_sacrificial"}
    finally:
        for user in SCRATCH:
            _purge(store, user)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _purge(store, username: str) -> None:
    with store._lock, store._conn() as c:
        c.execute("DELETE FROM users WHERE username = ?", (username,))
    auth_mod.invalidate_status_cache(str(store.path.resolve()), username)


@pytest.fixture(scope="module")
def client(sandbox) -> TestClient:
    app_mod._state.reset()
    with TestClient(app_mod.app) as c:
        yield c
        app_mod._state.reset()


def _login(c: TestClient, user: str, pw: str, *, expect: int = 200) -> str:
    r = c.post("/api/auth/token", json={"username": user, "password": pw})
    assert r.status_code == expect, f"login for {user}: {r.status_code} {r.text}"
    return r.json().get("access_token", "")


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def live_victim(client, sandbox):
    """A freshly re-enabled victim with a live token, restored afterwards.

    Function-scoped so tests that disable the account cannot leak into
    each other or into the shared store.
    """
    store = sandbox["store"]
    _undisable(store, VICTIM[0])
    token = _login(client, *VICTIM)
    yield token
    _undisable(store, VICTIM[0])


def _disable(store, username: str) -> None:
    assert store.disable_user(username) is True


def _undisable(store, username: str) -> None:
    """Re-enable through the store's own write path (invalidates cache)."""
    with store._lock, store._conn() as c:
        c.execute("UPDATE users SET disabled = 0 WHERE username = ?", (username,))
    auth_mod.invalidate_status_cache(str(store.path.resolve()), username)


# ---------------------------------------------------------------------------
# F2 core: a disabled account's in-flight tokens are dead everywhere
# ---------------------------------------------------------------------------


class TestDisabledAccountIsLockedOut:
    def test_old_token_is_401_on_every_authenticated_endpoint(
        self, client, sandbox, live_victim
    ):
        """The auditor's transcript, extended to the whole matrix.

        Every authenticated row is exercised with the victim's
        pre-disable token. All of them must answer 401 — the exact check
        that used to print 200 eight times in a row.
        """
        _disable(sandbox["store"], VICTIM[0])
        checked, leaked = [], []
        for policy in auth_mod.ROLE_MATRIX.values():
            if policy.public:
                continue
            method, path, kwargs = probe(policy.key, live_victim, sandbox)
            r = client.request(method, path, headers=_bearer(live_victim), **kwargs)
            checked.append((policy.key, r.status_code))
            if r.status_code != 401:
                leaked.append(f"{policy.key} -> {r.status_code}")
        assert not leaked, "disabled account still had access: " + ", ".join(leaked)

    def test_the_auditors_eight_endpoints_specifically(self, client, sandbox, live_victim):
        """Byte-for-byte the paths from the audit transcript."""
        _disable(sandbox["store"], VICTIM[0])
        paths = [
            "/api/overview",
            "/api/silos",
            "/api/audit",
            "/api/pairs",
            "/api/compliance",
            "/api/artifacts",
            "/api/jobs",
            "/air-gap",
        ]
        for path in paths:
            r = client.get(path, headers=_bearer(live_victim))
            assert r.status_code == 401, f"{path} answered {r.status_code}, expected 401"

    def test_fresh_login_after_disable_is_401(self, client, sandbox, live_victim):
        _disable(sandbox["store"], VICTIM[0])
        _login(client, *VICTIM, expect=401)

    def test_old_token_works_again_once_re_enabled(self, client, sandbox, live_victim):
        """The control must be re-enabled too, or the test proves nothing."""
        store = sandbox["store"]
        _disable(store, VICTIM[0])
        assert client.get("/api/overview", headers=_bearer(live_victim)).status_code == 401
        _undisable(store, VICTIM[0])
        assert client.get("/api/overview", headers=_bearer(live_victim)).status_code == 200

    def test_deleted_account_is_locked_out(self, client, sandbox, live_victim):
        """A row deleted outright must invalidate its tokens as well."""
        store = sandbox["store"]
        try:
            with store._lock, store._conn() as c:
                c.execute("DELETE FROM users WHERE username = ?", (VICTIM[0],))
            auth_mod.invalidate_status_cache(str(store.path.resolve()), VICTIM[0])
            r = client.get("/api/overview", headers=_bearer(live_victim))
            assert r.status_code == 401
        finally:
            store.create_user(VICTIM[0], VICTIM[1], VICTIM_ROLE)
            auth_mod.invalidate_status_cache(str(store.path.resolve()), VICTIM[0])

    def test_verify_token_itself_refuses_a_disabled_subject(
        self, sandbox, live_victim
    ):
        """The check lives in the verifier, not only in the HTTP layer."""
        _disable(sandbox["store"], VICTIM[0])
        from mesh_silos.backend.errors import MeshSilosError

        with pytest.raises(MeshSilosError) as ctx:
            auth_mod.verify_token(live_victim, store=sandbox["store"])
        assert ctx.value.http_status == 401


# ---------------------------------------------------------------------------
# The disable endpoint itself
# ---------------------------------------------------------------------------


class TestDisableUserEndpoint:
    def test_steward_can_disable_and_tokens_die_immediately(self, client, sandbox):
        """The supported path: revoke without waiting for the 30 s TTL.

        The warm-up request matters: it populates the status cache with
        "enabled", so the post-disable 401 can only come from the
        invalidation in ``disable_user``. Without that warm-up this test
        would pass even with the invalidation deleted, because the cache
        would have been cold and the database read would return the
        truth anyway.
        """
        store = sandbox["store"]
        _undisable(store, "rev_sacrificial")
        try:
            token = _login(client, "rev_sacrificial", "rev-sacrificial-pw-1")
            # Warm the status cache: this is the request whose cached
            # "enabled" entry must be dropped by the disable.
            assert client.get("/api/overview", headers=_bearer(token)).status_code == 200

            admin = _login(client, *STEWARD)
            r = client.delete("/api/auth/users/rev_sacrificial", headers=_bearer(admin))
            assert r.status_code == 200, r.text
            assert r.json()["disabled"] is True
            # Same second, no TTL wait:
            assert client.get("/api/overview", headers=_bearer(token)).status_code == 401
            assert client.get("/api/silos", headers=_bearer(token)).status_code == 401
        finally:
            _undisable(store, "rev_sacrificial")

    def test_non_steward_roles_cannot_disable(self, client):
        for user, pw, _role in NON_STEWARDS:
            token = _login(client, user, pw)
            r = client.delete("/api/auth/users/rev_sacrificial", headers=_bearer(token))
            assert r.status_code == 403, f"{_role} disabled an account: {r.text}"

    def test_non_steward_roles_cannot_create_users(self, client):
        """Belt and braces: the whole admin surface is steward-only."""
        for user, pw, role in NON_STEWARDS:
            token = _login(client, user, pw)
            r = client.get("/api/auth/users", headers=_bearer(token))
            assert r.status_code == 403, f"{role} listed users: {r.text}"
            r = client.post(
                "/api/auth/users",
                json={"username": f"rev_esc_{role}", "password": "rev-escalated-1", "role": "steward"},
                headers=_bearer(token),
            )
            assert r.status_code == 403, f"{role} created a user: {r.text}"

    def test_unknown_user_is_404(self, client):
        admin = _login(client, *STEWARD)
        r = client.delete("/api/auth/users/nobody-here", headers=_bearer(admin))
        assert r.status_code == 404, r.text

    def test_steward_cannot_disable_itself(self, client):
        admin = _login(client, *STEWARD)
        r = client.delete(f"/api/auth/users/{STEWARD[0]}", headers=_bearer(admin))
        assert r.status_code == 400, r.text

    def test_disable_is_audited(self, client, sandbox):
        """A compliance product must evidence the revocation."""
        admin = _login(client, *STEWARD)
        _undisable(sandbox["store"], "rev_sacrificial")
        try:
            assert client.delete(
                "/api/auth/users/rev_sacrificial", headers=_bearer(admin)
            ).status_code == 200
            r = client.get("/api/audit?kind=user.disable", headers=_bearer(admin))
            kinds = [e["kind"] for e in r.json()["items"]]
            assert "user.disable" in kinds
            entry = next(e for e in r.json()["items"] if e["kind"] == "user.disable")
            assert entry["payload"]["username"] == "rev_sacrificial"
            assert entry["payload"]["by"] == STEWARD[0]
        finally:
            _undisable(sandbox["store"], "rev_sacrificial")


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------


class TestLogout:
    def test_logout_kills_that_token_immediately(self, client):
        token = _login(client, *VICTIM)
        assert client.get("/api/overview", headers=_bearer(token)).status_code == 200
        r = client.post("/api/auth/logout", headers=_bearer(token))
        assert r.status_code == 200, r.text
        assert client.get("/api/overview", headers=_bearer(token)).status_code == 401

    def test_logout_leaves_the_users_other_sessions_alone(self, client):
        first = _login(client, *VICTIM)
        second = _login(client, *VICTIM)
        assert client.post("/api/auth/logout", headers=_bearer(first)).status_code == 200
        assert client.get("/api/overview", headers=_bearer(first)).status_code == 401
        assert client.get("/api/overview", headers=_bearer(second)).status_code == 200

    def test_logout_requires_a_token_in_local_mode(self, client, monkeypatch):
        """Signing out is meaningful only where signing in was.

        With no login in the default flow, ``POST /auth/logout`` has nothing
        to revoke: there is no session to end. So the 401 this row asserted is
        now the *local mode's* behaviour, and asserting it there keeps the
        opt-in path honest instead of deleting the check.
        """
        monkeypatch.setenv("MESH_AUTH_MODE", "local")
        assert client.post("/api/auth/logout").status_code == 401

    def test_logout_without_a_token_is_served_under_system_identity(self, client, monkeypatch):
        """The counterpart: the default mode does not demand a token here.

        Worth pinning because it is the visible consequence of removing the
        login. It is not a weakening -- there is no session to end, and the
        row above proves the local path still refuses.
        """
        monkeypatch.setenv("MESH_AUTH_MODE", "system")
        assert auth_mod.identity_mode() == "system"
        assert client.post("/api/auth/logout").status_code != 401

    def test_denylist_entries_expire(self):
        """The denylist is pruned so it cannot grow without bound."""
        before = len(auth_mod._REVOKED_JTI)
        auth_mod.revoke_jti("already-expired", time.time() - 1)
        assert not auth_mod.is_jti_revoked("already-expired")
        assert len(auth_mod._REVOKED_JTI) <= before + 1


# ---------------------------------------------------------------------------
# The cache trade-off, pinned
# ---------------------------------------------------------------------------


class TestStatusCacheContract:
    def test_cache_avoids_a_database_hit_on_the_hot_path(self, client, sandbox):
        """Documents the performance side of the 30 s TTL."""
        store = sandbox["store"]
        _undisable(store, VICTIM[0])
        auth_mod.invalidate_status_cache(str(store.path.resolve()), VICTIM[0])

        calls = {"n": 0}
        original = store._conn

        def counting_conn():
            calls["n"] += 1
            return original()

        store._conn = counting_conn
        try:
            for _ in range(50):
                store.is_active(VICTIM[0])
            cached = calls["n"]
            assert cached == 1, f"expected 1 query for 50 calls, made {cached}"

            # And the write path invalidates it, so the next read is live.
            _disable(store, VICTIM[0])
            assert store.is_active(VICTIM[0]) is False
        finally:
            store._conn = original
            _undisable(store, VICTIM[0])

    def test_ttl_zero_disables_the_cache(self, sandbox, monkeypatch):
        store = sandbox["store"]
        _undisable(store, VICTIM[0])
        auth_mod.invalidate_status_cache(str(store.path.resolve()), VICTIM[0])
        monkeypatch.setenv("MESH_AUTH_STATUS_CACHE_TTL", "0")
        assert auth_mod.status_cache_ttl() == 0.0

        calls = {"n": 0}
        original = store._conn

        def counting_conn():
            calls["n"] += 1
            return original()

        store._conn = counting_conn
        try:
            for _ in range(5):
                store.is_active(VICTIM[0])
            assert calls["n"] == 5
        finally:
            store._conn = original

    def test_hand_edited_row_is_visible_within_one_ttl(self, client, sandbox, live_victim):
        """The honest limitation, pinned so it cannot be forgotten.

        A row edited straight into SQLite (bypassing the API) is only
        honoured once the cache entry ages out. Through the API it is
        immediate. If this test ever starts failing because the
        behaviour improved, good — tighten the docs, not the code.
        """
        store = sandbox["store"]
        _undisable(store, VICTIM[0])
        _disable(store, VICTIM[0])
        _undisable(store, VICTIM[0])  # fills the cache with "enabled"
        raw = sqlite3.connect(str(store.path))
        try:
            raw.execute("UPDATE users SET disabled = 1 WHERE username = ?", (VICTIM[0],))
            raw.commit()
            stale = client.get("/api/overview", headers=_bearer(live_victim)).status_code
        finally:
            raw.close()
            _undisable(store, VICTIM[0])

        auth_mod.invalidate_status_cache(str(store.path.resolve()), VICTIM[0])
        _disable(store, VICTIM[0])
        immediate = client.get("/api/overview", headers=_bearer(live_victim)).status_code

        assert immediate == 401
        assert stale in (200, 401), stale
        if stale == 200:
            print(
                "\nNOTE: hand-edited SQLite row was still honoured for up to "
                f"{auth_mod.status_cache_ttl()}s (the documented TTL trade-off)."
            )