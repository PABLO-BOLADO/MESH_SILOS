"""Executable, versioned roles x endpoints matrix (audit finding F6).

The 2026-09 security audit found ``engineer`` in ``POST /review``'s
allow-list while ``mesh_silos/backend/auth.py`` documented engineers as "read +
register silos + start weaves" only. The effect was that the engineer
who registered the silos could accept or reject the candidate pairs he
had just built — no separation of duties at all, in a product whose
whole purpose is to evidence control effectiveness.

This module makes that class of drift impossible rather than merely
fixed today:

1. :data:`mesh_silos.backend.auth.ROLE_MATRIX` is the only place a role list is
   written down. Handlers call ``require_role(principal, "<key>")``.
2. ``test_every_matrix_cell_matches_the_live_app`` walks every cell of
   that table against the real FastAPI app over HTTP.
3. ``test_no_handler_inlines_its_own_allow_list`` greps the handler
   source so nobody can bypass the matrix.
4. ``test_every_route_is_declared_in_the_matrix`` fails when a new
   endpoint is added without a matrix row.
5. ``test_role_docstring_matches_the_matrix`` fails when the docs in
   ``auth.py`` stop matching the table.

Editing the matrix without the code (or vice versa) fails the suite.
"""

from __future__ import annotations

import os
import re
import sys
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
from tests.integration._role_probes import authorizes, probe  # noqa: E402

PASSWORDS = {
    "steward": "matrix-steward-pw-1",
    "engineer": "matrix-engineer-pw-1",
    "reviewer": "matrix-reviewer-pw-1",
    "auditor": "matrix-auditor-pw-1",
}
ADMIN = ("mx_admin", "mx-admin-pw-0001")

_MANAGED_ENV = (
    "MESH_CSRF_DISABLE",
    "MESH_AUTH_DB",
    "MESH_DATA_ROOT",
    "MESH_DATA_ROOTS",
    "MESH_INTAKE_DIR",
    "MESH_OUT_DIR",
    "MESH_API_SECRET",
    "MESH_AUTH_RATELIMIT_DISABLE",
)

#: Accounts this module creates in the shared store, purged afterwards.
_SCRATCH = [f"mx_{role}" for role in PASSWORDS] + [ADMIN[0], "mx_sacrificial"]


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory) -> dict:
    """A throwaway world: own data root, intake dir and out dir.

    We deliberately do NOT reload ``mesh_silos.backend.app``. A reload swaps the
    module-level singletons for every other integration test in the
    process (which is why ``tests/integration/test_backend.py`` reaches
    through the live module for its user store). Instead we isolate
    through the same env vars an operator sets, and clean up after.
    """
    root = tmp_path_factory.mktemp("silos-role-matrix")
    saved = {k: os.environ.get(k) for k in _MANAGED_ENV}
    os.environ["MESH_CSRF_DISABLE"] = "1"  # programmatic client, no browser
    os.environ["MESH_AUTH_RATELIMIT_DISABLE"] = "1"
    os.environ["MESH_API_SECRET"] = "matrix-secret-not-for-production"
    os.environ["MESH_DATA_ROOT"] = str(root / "data")
    os.environ["MESH_DATA_ROOTS"] = str(root / "data")
    os.environ["MESH_INTAKE_DIR"] = str(root / "intake")
    os.environ["MESH_OUT_DIR"] = str(root / "out")
    (root / "data").mkdir(parents=True, exist_ok=True)

    store = app_mod._user_store
    for user, pw, role in [
        (ADMIN[0], ADMIN[1], "steward"),
        ("mx_sacrificial", "mx-sacrificial-pw-1", "auditor"),
        *[(f"mx_{role}", PASSWORDS[role], role) for role in PASSWORDS],
    ]:
        try:
            store.create_user(user, pw, role)
        except Exception:
            pass  # seeded by an earlier module in this process

    csv = root / "data" / "crm.csv"
    csv.write_text("id,email\n1,a@b.example\n2,d@e.example\n", encoding="utf-8")
    try:
        yield {"root": root, "csv": csv, "store": store, "sacrificial": "mx_sacrificial"}
    finally:
        for user in _SCRATCH:
            _purge(store, user)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _purge(store, username: str) -> None:
    """Hard-delete a test account.

    The product deliberately has no delete-account endpoint, so tests
    clean up the shared store directly.
    """
    import sqlite3

    with store._lock, store._conn() as c:
        c.execute("DELETE FROM users WHERE username = ?", (username,))
    auth_mod.invalidate_status_cache(str(store.path.resolve()), username)


@pytest.fixture(scope="module")
def client(sandbox) -> TestClient:
    app_mod._state.reset()
    with TestClient(app_mod.app) as c:
        yield c
        app_mod._state.reset()


def _login(c: TestClient, user: str, pw: str) -> str:
    r = c.post("/api/auth/token", json={"username": user, "password": pw})
    assert r.status_code == 200, f"login failed for {user}: {r.status_code} {r.text}"
    return r.json()["access_token"]


def _tok(c: TestClient, role: str) -> str:
    return _login(c, f"mx_{role}", PASSWORDS[role])


# ---------------------------------------------------------------------------
# 1. The matrix itself
# ---------------------------------------------------------------------------


class TestRoleMatrixTable:
    def test_matrix_is_versioned(self):
        assert auth_mod.ROLE_MATRIX_VERSION >= 1

    def test_every_row_has_a_unique_key_matching_method_and_path(self):
        """Keys stay human-readable; paths carry the /api prefix.

        v0.6.5 moved the business API under /api. The matrix key is a
        label an operator reads in a report ("POST /auth/token"), so it
        stays unprefixed; the path is what the request actually hits,
        so it carries the prefix. The two must still agree modulo
        that prefix, or the matrix would document a route that does
        not exist.
        """
        for policy in auth_mod.ROLE_MATRIX.values():
            served = policy.path
            if served.startswith("/api"):
                served = served[len("/api"):]
            assert policy.key == f"{policy.method} {served}", policy
            assert set(policy.roles) <= set(auth_mod.VALID_ROLES), policy

    def test_engineer_cannot_review_its_own_pairs(self):
        """The actual F6 finding, pinned in the table itself."""
        review = auth_mod.ROLE_MATRIX["POST /review"]
        assert "engineer" not in review.roles
        assert "reviewer" in review.roles and "steward" in review.roles

    def test_role_docstring_matches_the_matrix(self):
        """Docs cannot drift: the docstring embeds the rendered table."""
        rendered = auth_mod.render_role_matrix_doc()
        assert rendered in auth_mod.__doc__, (
            "mesh_silos/backend/auth.py's module docstring no longer contains the rendered "
            "ROLE_MATRIX. Re-paste render_role_matrix_doc() output into it."
        )


# ---------------------------------------------------------------------------
# 2. Matrix x live app, cell by cell
# ---------------------------------------------------------------------------


class TestRoleMatrixAgainstLiveApp:
    def test_every_matrix_cell_matches_the_live_app(self, client, sandbox):
        """Walk all roles x endpoints and check both directions.

        For each authenticated row and each of the 4 roles:
          * allowed in the matrix  -> app must NOT answer 401/403
          * denied in the matrix   -> app must answer exactly 403

        Each cell mints its own token because ``POST /auth/logout``
        revokes the token it is called with.
        """
        rows, cells, failures = [], 0, []

        # One cached token per role, minted lazily. Argon2 costs ~100 ms
        # per login, so this is the difference between a 2-minute walk
        # and a fast one.
        tokens: dict[str, str] = {}

        for policy in auth_mod.ROLE_MATRIX.values():
            if policy.public:
                continue
            results = {}
            for role in auth_mod.VALID_ROLES:
                if policy.key == "POST /auth/logout":
                    # Throwaway, never cached: that call revokes the
                    # token it was made with, so caching it would leave
                    # every later row holding a dead token.
                    token = _tok(client, role)
                else:
                    if role not in tokens:
                        tokens[role] = _tok(client, role)
                    token = tokens[role]
                method, path, kwargs = probe(policy.key, token, sandbox)
                r = client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)
                expect_allowed = policy.allows(role)
                ok = authorizes(r.status_code) if expect_allowed else r.status_code == 403
                results[role] = (r.status_code, expect_allowed, ok)
                cells += 1
                if not ok:
                    failures.append(
                        f"{policy.key} as {role}: matrix says "
                        f"{'ALLOW' if expect_allowed else 'DENY'}, app answered {r.status_code}"
                    )
            rows.append((policy.key, results))

        # The human-readable matrix, printed with the app's real answers.
        print()
        print(f"ROLE_MATRIX_VERSION = {auth_mod.ROLE_MATRIX_VERSION}")
        header = "{:<34}".format("endpoint") + "".join("{:<20}".format(r) for r in auth_mod.VALID_ROLES)
        print(header)
        print("-" * len(header.rstrip()))
        for key, results in rows:
            cells_txt = []
            for role in auth_mod.VALID_ROLES:
                status, expect_allowed, ok = results[role]
                want = "allow" if expect_allowed else "deny"
                verdict = "OK" if ok else "MISMATCH"
                cells_txt.append("{:<20}".format(f"{status} want:{want} {verdict}"))
            print("{:<34}".format(key) + "".join(cells_txt))
        print(f"\nchecked {cells} cells across {len(rows)} authenticated rows")
        print(f"(200/201/202/204 = allowed, 403 = denied, 404 = allowed-but-no-such-target)")

        assert not failures, "\n".join(failures)

    def test_public_rows_really_are_public(self, client, sandbox):
        """A row documented public must not be gated.

        ``POST /auth/token`` is the one exception to the "never 401"
        rule, and for a good reason: its 401 *is* the credential check,
        not an authorization gate. So for that row we only assert it is
        reachable without a token (not 403 / not 405).
        """
        for policy in auth_mod.ROLE_MATRIX.values():
            if not policy.public:
                continue
            method, path, kwargs = probe(policy.key, "", sandbox)
            r = client.request(method, path, **kwargs)
            assert r.status_code != 403, f"{policy.key} is documented public but answers 403"
            if policy.key == "POST /auth/token":
                continue
            assert r.status_code != 401, f"{policy.key} demands auth but is documented public"

    def test_unauthenticated_request_is_401_everywhere(self, client, sandbox, monkeypatch):
        """No authenticated row may be reachable without a token -- in local mode.

        Uses each row's own method and a *valid* body: FastAPI resolves
        the auth dependency before validating the body, so a 401 here
        means the gate closed regardless of payload.

        With no login in the default flow there are two modes, and this gate
        is only meaningful in one of them. ``MESH_AUTH_MODE=local`` restores
        the opt-in hardening; the sibling test covers the system-identity
        mode, where the same requests are *expected* to be answered. Both
        matter: if only the default were tested, the local mode could rot
        silently, and if only local were tested, the default's behaviour
        would be unasserted.
        """
        monkeypatch.setenv("MESH_AUTH_MODE", "local")
        for policy in auth_mod.ROLE_MATRIX.values():
            if policy.public:
                continue
            method, path, kwargs = probe(policy.key, "", sandbox)
            r = client.request(method, path, **kwargs)
            assert r.status_code == 401, f"{policy.key} answered {r.status_code} without a token"

    def test_system_identity_mode_answers_without_a_token(self, client, sandbox, monkeypatch):
        """The default mode has no login, so a credential-less request is served.

        This is the counterpart to the test above, and it is what stops the
        default mode from being an unasserted exception. It checks that the
        rows are *reachable*, not that they are unrestricted: a token that
        does not verify must still be refused, or "no login" would quietly
        become "any token is fine" and revocation would stop meaning anything.

        The suite pins ``MESH_AUTH_MODE=local`` (see ``tests/conftest.py``), so
        this test has to ask for the default back explicitly -- which is the
        right shape: a test about the no-login default has to say so.
        """
        monkeypatch.setenv("MESH_AUTH_MODE", "system")
        assert auth_mod.identity_mode() == "system"
        for policy in auth_mod.ROLE_MATRIX.values():
            if policy.public:
                continue
            method, path, kwargs = probe(policy.key, "", sandbox)
            r = client.request(method, path, **kwargs)
            assert r.status_code != 401, (
                f"{policy.key} still demands a token in system-identity mode"
            )
            bad = client.request(
                method, path, **kwargs,
                headers={"Authorization": "Bearer not-a-valid-token"},
            )
            assert bad.status_code == 401, (
                f"{policy.key} accepted an invalid token ({bad.status_code}); "
                "the credential-less fallback must not cover present-but-invalid ones"
            )

    def test_local_mode_still_demands_a_token(self, client, sandbox, monkeypatch):
        """``MESH_AUTH_MODE=local`` puts the login back, unchanged."""
        monkeypatch.setenv("MESH_AUTH_MODE", "local")
        assert auth_mod.system_principal() is None
        for policy in auth_mod.ROLE_MATRIX.values():
            if policy.public:
                continue
            method, path, kwargs = probe(policy.key, "", sandbox)
            r = client.request(method, path, **kwargs)
            assert r.status_code == 401, (
                f"{policy.key} answered {r.status_code} without a token in local mode"
            )

    def test_system_identity_is_read_locally_and_says_so(self, monkeypatch):
        """The audit chain must name a real local user, or admit it could not.

        ``getpass.getuser`` raises when no name variable is set; the
        principal must then say the identity is unavailable rather than
        substituting something plausible, because an audit entry that
        invents an actor is worse than one that admits there is none.

        Asks for the no-login default explicitly; the suite pins local mode.
        """
        monkeypatch.setenv("MESH_AUTH_MODE", "system")
        principal = auth_mod.system_principal()
        assert principal is not None
        assert principal.role in auth_mod.VALID_ROLES
        user, host, resolved = auth_mod.local_identity()
        if resolved:
            assert user in principal.sub
            assert host in principal.sub
        else:
            assert "unknown-user" in principal.sub

    def test_engineer_review_returns_403(self, client):
        """The exact assertion from the audit, as its own test."""
        token = _tok(client, "engineer")
        r = client.post(
            "/api/review",
            json={"pair_key": "crm.email<->erp.mail", "decision": "accept"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 403, r.text

    def test_reviewer_and_steward_review_still_work(self, client):
        for role in ("reviewer", "steward"):
            token = _tok(client, role)
            r = client.post(
                "/api/review",
                json={"pair_key": "crm.email<->erp.mail", "decision": "accept"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 201, f"{role} was blocked from /review: {r.text}"


# ---------------------------------------------------------------------------
# 3. The matrix cannot be bypassed
# ---------------------------------------------------------------------------


def _require_role_keys() -> list:
    """Every ``require_role(...)`` policy key in ``mesh_silos/backend/app.py``.

    Walks the AST rather than the text, so the ``require_role(principal,
    "<key>")`` mentioned in the module docstring cannot be mistaken for a
    real call site, and so a non-literal argument (``*roles``) is caught
    instead of silently skipped.
    """
    import ast

    tree = ast.parse((REPO / "mesh_silos" / "backend" / "app.py").read_text(encoding="utf-8"))
    keys = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id != "require_role":
            continue
        assert len(node.args) >= 2, f"require_role at line {node.lineno} has no policy argument"
        second = node.args[1]
        assert isinstance(second, ast.Constant) and isinstance(second.value, str), (
            f"require_role at line {node.lineno} does not pass a quoted matrix key. "
            "Role allow-lists belong in ROLE_MATRIX only."
        )
        keys.append(second.value)
    return keys


_CONVERTER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*):[A-Za-z_]+\}")


def _endpoint_identity(path: str) -> str:
    """The path with FastAPI's ``:converter`` suffixes removed.

    A route converter narrows what the *router* accepts; it is not part of the
    endpoint's identity, and FastAPI publishes the normalised template in the
    OpenAPI schema (``/api/artifacts/{name:path}`` is published as
    ``/api/artifacts/{name}``). Comparing the raw route path against a declared
    one therefore failed the moment ``GET /api/artifacts/{name}`` gained a
    ``:path`` converter — needed to serve the files inside
    ``translation_tables/`` — while the identity being asked about had not
    changed at all.

    The check it serves is unchanged and is not weakened: every served route
    still needs a declared matrix row, and a converter cannot make a route
    escape the matrix. Only ``:converter`` is stripped (see
    ``test_the_identity_normaliser_only_strips_converters``), so a route with a
    different parameter name is still a different identity.
    """
    return _CONVERTER.sub(r"{\1}", path)


class TestMatrixCannotBeBypassed:
    def test_every_route_is_declared_in_the_matrix(self):
        """A new endpoint without a matrix row fails the suite."""
        declared = {(p.method, _endpoint_identity(p.path)) for p in auth_mod.ROLE_MATRIX.values()}
        for route in app_mod.app.routes:
            path = getattr(route, "path", "")
            methods = getattr(route, "methods", None) or set()
            if not path or not getattr(route, "include_in_schema", False):
                continue
            for method in methods:
                if method in {"HEAD", "OPTIONS"}:
                    continue
                assert (method, _endpoint_identity(path)) in declared, (
                    f"{method} {path} is served but has no ROLE_MATRIX row. Add it to "
                    "mesh_silos/backend/auth.py so it is authorized by the matrix."
                )

    def test_the_identity_normaliser_only_strips_converters(self):
        """The check above compares identities; this pins what an identity is.

        A normaliser that quietly stripped more than the converter would make
        the check above pass for routes that are not declared. It removes
        ``:converter`` and nothing else: not the parameter, not a segment.
        """
        assert _endpoint_identity("/api/artifacts/{name:path}") == "/api/artifacts/{name}"
        assert _endpoint_identity("/api/artifacts/{name}") == "/api/artifacts/{name}"
        assert _endpoint_identity("/api/x/{a:int}/{b}") == "/api/x/{a}/{b}"
        assert _endpoint_identity("/unrelated") == "/unrelated"
        assert _endpoint_identity("/api/silos/{name}") != "/api/artifacts/{name}"
        # A different parameter name is a different identity.
        assert _endpoint_identity("/api/artifacts/{other:path}") == "/api/artifacts/{other}"
        assert _endpoint_identity("/api/artifacts/{other:path}") != _endpoint_identity(
            "/api/artifacts/{name:path}"
        )

    def test_no_handler_inlines_its_own_allow_list(self):
        """``require_role`` takes a matrix key, never role names."""
        keys = _require_role_keys()
        assert keys, "no require_role call found — did the app change?"
        for key in keys:
            assert key in auth_mod.ROLE_MATRIX, f"require_role uses unknown policy key {key!r}"

    def test_every_restricted_row_is_actually_enforced(self):
        """A restricted row nobody calls require_role for is a lie."""
        enforced = set(_require_role_keys())
        for policy in auth_mod.ROLE_MATRIX.values():
            if not policy.restricted:
                continue
            assert policy.key in enforced, (
                f"{policy.key} is role-restricted to {policy.roles} but no handler calls "
                f"require_role with that key — the gate is missing."
            )

    def test_no_role_gated_endpoint_is_left_open(self):
        """Every require_role key must be a genuinely restricted row."""
        for key in _require_role_keys():
            policy = auth_mod.ROLE_MATRIX[key]
            assert policy.restricted, (
                f"{key} calls require_role but allows every role "
                f"({policy.roles}) — the gate is decorative."
            )

    def test_unknown_policy_key_fails_closed(self):
        """A typo in a key must deny, never allow."""
        import time

        from mesh_silos.backend.errors import MeshSilosError

        principal = auth_mod.Principal(
            sub="mx_steward", role="steward", expires_at=time.time() + 60, issued_at=0.0, jti="x"
        )
        with pytest.raises(MeshSilosError) as ctx:
            auth_mod.require_role(principal, "GET /nonexistent")
        assert ctx.value.http_status == 403