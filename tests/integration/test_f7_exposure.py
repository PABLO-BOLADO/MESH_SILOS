"""v0.6.3 audit finding F7 — unauthenticated disclosure.

The audit measured, against a default install:

    GET /version      -> 200 {"version": "0.6.3", "python": "3.14.6",
                             "platform": "win32", ...}
    GET /openapi.json -> 200  17 KB of the whole API surface, no auth
    POST /silos       -> 400  "... Allowed roots: ['C:\\\\Users\\\\<operator>\\\\...']"

These tests pin the three fixes: the schema needs auth, ``/version`` is
reduced to the two fields a monitoring probe needs, and no error body
hands out the server's filesystem layout or a traceback.

Route paths are discovered from the app rather than hard-coded, so this
module survives the ``/api`` prefix work going on in ``backend/app.py``
in parallel.
"""

from __future__ import annotations

import os
import socket
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# Deterministic, isolated, and — importantly — the air-gap guard stays
# OFF for the rest of the suite (these tests opt back in explicitly where
# they need it, and restore the socket module afterwards).
os.environ.setdefault("SILOS_CSRF_DISABLE", "1")
os.environ.setdefault("SILOS_LLM_DISABLED", "1")
os.environ.setdefault("SILOS_OUT_DIR", str(REPO / "out" / "_integration_api"))
os.environ.setdefault("SILOS_BOOTSTRAP_USER", "f7-auditor")
os.environ.setdefault("SILOS_BOOTSTRAP_PASSWORD", "f7-auditor-password-4d2")
os.environ.setdefault("SILOS_API_SECRET", "f7-secret-not-for-production")
os.environ.setdefault("SILOS_AUTH_DB", str(REPO / "out" / "_integration_api" / "auth.sqlite"))
os.environ.setdefault("SILOS_DATA_ROOT", str(Path(tempfile.gettempdir()).resolve()))

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

from fastapi.testclient import TestClient  # noqa: E402

import backend.app as app_mod  # noqa: E402
from silos_mesh.security import air_gap  # noqa: E402

_MANAGED_ENV = (
    "SILOS_CSRF_DISABLE",
    "SILOS_LLM_DISABLED",
    "SILOS_OUT_DIR",
    "SILOS_BOOTSTRAP_USER",
    "SILOS_BOOTSTRAP_PASSWORD",
    "SILOS_API_SECRET",
    "SILOS_AUTH_DB",
    "SILOS_DATA_ROOT",
    "SILOS_ALLOW_NETWORK",
    "SILOS_ALLOW_DNS_NAMES",
)


@pytest.fixture(scope="module", autouse=True)
def _restore_env():
    saved = {k: os.environ.get(k) for k in _MANAGED_ENV}
    yield
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app_mod.app) as c:
        # Path discovered, not hard-coded: the ``/api`` migration moves
        # the business endpoints, and this module must keep working on
        # either side of that move.
        r = c.post(route_path_any("auth_token", "/api/auth/token"), json={
            "username": os.environ["SILOS_BOOTSTRAP_USER"],
            "password": os.environ["SILOS_BOOTSTRAP_PASSWORD"],
        })
        assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
        c.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})
        yield c


def route_path(name: str, default: str) -> str:
    """Live path of an endpoint, found by handler name.

    Immune to the ``/api`` prefix: what these tests care about is that a
    route is authenticated, not where it is mounted.
    """
    for route in app_mod.app.routes:
        if getattr(route, "name", None) != name:
            continue
        if "GET" in (getattr(route, "methods", None) or set()):
            return route.path
    return default


def route_path_any(name: str, default: str) -> str:
    for route in app_mod.app.routes:
        if getattr(route, "name", None) == name and getattr(route, "path", None):
            return route.path
    return default


# ---------------------------------------------------------------------------
# F7.1 — the API schema is no longer a public document.
# ---------------------------------------------------------------------------


class TestOpenApiIsNotPublic:
    def test_openapi_requires_auth(self, client):
        path = route_path("openapi_json", "/api/openapi.json")
        anon = TestClient(app_mod.app).get(path)
        assert anon.status_code == 401, (
            f"{path} is served without auth: {anon.status_code} "
            f"{anon.text[:200]}"
        )
        assert "openapi" not in anon.text.lower()

    def test_openapi_served_to_an_authenticated_operator(self, client):
        r = client.get(route_path("openapi_json", "/api/openapi.json"))
        assert r.status_code == 200, r.text
        assert "paths" in r.json()

    @pytest.mark.parametrize("docs_path", ["/docs", "/redoc", "/docs/oauth2-redirect"])
    def test_docs_shells_are_gone(self, client, docs_path):
        """A browser-hosted docs page fetches the schema without a token.

        Re-exposing it "behind auth" would render a page that silently
        fails, so the shells are removed rather than gated.
        """
        r = TestClient(app_mod.app).get(docs_path)
        assert r.status_code == 404, f"{docs_path} still answers {r.status_code}"

    def test_nothing_shadows_the_removed_routes(self):
        """The 404 above must come from the route being absent.

        v0.8.14: ``silos_mesh.launcher._mount_static`` appends a
        ``StaticFiles(html=True)`` catch-all at ``/`` to the *global* app.
        ``tests/unit/test_launcher.py`` mounts into a tempdir and deletes
        it without restoring the route table, so under some orderings
        ``/docs`` stopped answering 404 and started answering 500 from a
        dead mount -- the assertion failed for the wrong reason, and would
        have passed for the wrong reason too had the stale mount 404'd.

        This checks the invariant directly rather than through a status
        code, so it holds whatever order the suite runs in. pytest
        collects ``tests/integration`` before ``tests/unit``, so a plain
        ``pytest tests`` never reproduced the ordering that exposed this.
        """
        from starlette.routing import Mount

        catch_alls = sorted(
            getattr(r, "path", "")
            for r in app_mod.app.router.routes
            if isinstance(r, Mount) and getattr(r, "path", "") in ("", "/")
        )
        assert catch_alls == [], (
            "a StaticFiles catch-all is mounted on the global app; the OpenAPI "
            "shells are unreachable by accident rather than by design. If a test "
            "mounted it, that test has to restore app.router.routes in tearDown."
        )

    def test_schema_is_not_reachable_through_a_prefix_alias(self, client):
        """No unauthenticated copy may survive the re-mount."""
        for path in ("/api/openapi.json", "/api/openapi.json"):
            r = TestClient(app_mod.app).get(path)
            assert r.status_code in (401, 404), f"{path} leaked: {r.status_code}"


# ---------------------------------------------------------------------------
# F7.2 — /version stays public, but says less.
# ---------------------------------------------------------------------------


class TestVersionIsMinimal:
    def test_version_is_public(self, client):
        """Monitoring and the launcher poll this before login."""
        r = TestClient(app_mod.app).get(route_path("version", "/version"))
        assert r.status_code == 200

    def test_version_publishes_no_interpreter_fingerprint(self, client):
        """``python: 3.14.6`` + ``platform: win32`` is a CVE-targeting set."""
        body = TestClient(app_mod.app).get(route_path("version", "/version")).json()
        assert "version" in body
        assert "outbound_network_blocked" in body
        assert "python" not in body, "exact interpreter version must not be public"
        assert "platform" not in body, "OS fingerprint must not be public"
        import sys

        assert sys.version.split(" ")[0] not in str(body)

    def test_version_reports_the_guard_not_the_env_var(self, client):
        """With the hatch open the endpoint must not claim isolation."""
        body = TestClient(app_mod.app).get(route_path("version", "/version")).json()
        if os.environ.get("SILOS_ALLOW_NETWORK") == "1":
            assert body["outbound_network_blocked"] is False
        else:
            assert body["outbound_network_blocked"] == air_gap.air_gap_enforced()


# ---------------------------------------------------------------------------
# F7.3 — error bodies do not describe the server filesystem.
# ---------------------------------------------------------------------------


class TestErrorsDoNotLeakTheFilesystem:
    def test_rejected_uri_does_not_list_allowed_roots(self, client):
        path = route_path_any("register_silo", "/api/silos")
        r = client.post(path, json={"name": "escape", "uri": "csv:../etc/passwd"})
        assert r.status_code == 400, r.text
        body = r.text
        assert "Allowed roots" not in body
        assert "Path outside the configured data root" in body  # still actionable

    def test_rejected_uri_does_not_reveal_the_data_root(self, client):
        roots = [str(Path(p).resolve()) for p in (
            os.environ.get("SILOS_DATA_ROOTS", "").split(os.pathsep)
            + [os.environ.get("SILOS_DATA_ROOT", "")]
        ) if p.strip()]
        assert roots, "test needs a configured data root to prove it is not leaked"
        path = route_path_any("register_silo", "/api/silos")
        r = client.post(path, json={"name": "escape2", "uri": "csv:../etc/passwd"})
        assert r.status_code == 400
        for root in roots:
            assert root not in r.text, f"data root leaked: {root}"
            # The Windows user segment (C:\Users\<operator>) is the useful
            # part of that leak, so assert on it independently too.
            parts = Path(root).parts
            if "Users" in parts:
                assert parts[parts.index("Users") + 1] not in r.text

    def test_redaction_helper_is_the_central_choke_point(self):
        """Every SilosError body goes through it, not just the URI one."""
        redacted = app_mod._redact_paths(
            "cannot open C:\\Users\\operator\\silos\\data\\bank.sqlite and /etc/shadow"
        )
        assert "operator" not in redacted
        assert "bank.sqlite" not in redacted
        assert "etc/shadow" not in redacted
        assert "cannot open" in redacted and "and" in redacted

    def test_no_traceback_reaches_an_unhandled_error(self):
        """A crashing handler must answer a generic 500, not a stack."""
        sentinel = "f7-secret-internal-path-C-users-operator"

        def boom() -> dict:
            raise RuntimeError(f"kaboom {sentinel}")

        app_mod.app.router.add_api_route(
            "/__f7_boom", boom, methods=["GET"], include_in_schema=False
        )
        try:
            # raise_server_exceptions=False models a real ASGI server: the
            # client gets the response, the traceback goes to the log.
            with TestClient(app_mod.app, raise_server_exceptions=False) as c:
                r = c.get("/__f7_boom")
        finally:
            app_mod.app.router.routes[:] = [
                rt for rt in app_mod.app.router.routes
                if getattr(rt, "path", "") != "/__f7_boom"
            ]

        assert r.status_code == 500, r.text
        assert sentinel not in r.text
        assert "Traceback" not in r.text
        assert "RuntimeError" not in r.text
        assert "kaboom" not in r.text
        assert r.json()["error"]["code"] == "SILOS_E500"


# ---------------------------------------------------------------------------
# F3 end-to-end — /air-gap can report failure over HTTP.
# ---------------------------------------------------------------------------


class TestAirGapEndpointCanFail:
    def test_air_gap_requires_auth(self):
        r = TestClient(app_mod.app).get(route_path("air_gap", "/air-gap"))
        assert r.status_code == 401

    def test_reports_the_open_escape_hatch(self, client):
        """Tests run with SILOS_ALLOW_NETWORK=1 — say so, do not hide it."""
        if os.environ.get("SILOS_ALLOW_NETWORK") != "1":
            pytest.skip("hatch is closed in this process")
        body = client.get(route_path("air_gap", "/air-gap")).json()
        assert body["ok"] is False, "a process with the hatch open is not air-gapped"
        assert body["escape_hatch"] == "SILOS_ALLOW_NETWORK=1"
        assert body["escapees"], "an un-enforced guard must name what got through"
        assert {v["name"] for v in body["vectors"]} == {
            "create_connection", "socket.connect", "getaddrinfo", "socket.sendto",
        }

    def test_reports_enforcement_when_the_real_guard_is_installed(self, client):
        """Install the guard for real and the same endpoint reports blocked."""
        saved = {
            "create_connection": socket.create_connection,
            "getaddrinfo": socket.getaddrinfo,
            "connect": socket.socket.connect,
            "connect_ex": socket.socket.connect_ex,
            "sendto": socket.socket.sendto,
            "sendmsg": getattr(socket.socket, "sendmsg", None),
        }
        hatch = os.environ.get("SILOS_ALLOW_NETWORK")
        os.environ.pop("SILOS_ALLOW_NETWORK", None)
        air_gap.install_air_gap_guard(force=True)
        try:
            body = client.get(route_path("air_gap", "/air-gap")).json()
        finally:
            socket.create_connection = saved["create_connection"]
            socket.getaddrinfo = saved["getaddrinfo"]
            socket.socket.connect = saved["connect"]
            socket.socket.connect_ex = saved["connect_ex"]
            socket.socket.sendto = saved["sendto"]
            if saved["sendmsg"] is not None:
                socket.socket.sendmsg = saved["sendmsg"]
            if hatch is not None:
                os.environ["SILOS_ALLOW_NETWORK"] = hatch

        assert body["ok"] is True, body
        assert body["escapees"] == []
        assert body["status"]["air_gap_enforced"] is True
        assert all(v["blocked"] for v in body["vectors"]), body["vectors"]

    def test_reports_a_tampered_guard_over_http(self, client):
        """The auditor's exact demo, end to end: break it, watch it lie."""
        saved_cc, saved_gi = socket.create_connection, socket.getaddrinfo
        saved_conn = socket.socket.connect
        socket.create_connection = lambda *a, **kw: (_ for _ in ()).throw(
            OSError("leaky: bypassed the guard")
        )
        socket.getaddrinfo = lambda *a, **kw: (_ for _ in ()).throw(
            OSError("leaky: bypassed the guard")
        )
        socket.socket.connect = lambda *a, **kw: (_ for _ in ()).throw(
            OSError("leaky: bypassed the guard")
        )
        try:
            body = client.get(route_path("air_gap", "/air-gap")).json()
        finally:
            socket.create_connection = saved_cc
            socket.getaddrinfo = saved_gi
            socket.socket.connect = saved_conn

        assert body["ok"] is False, (
            "the endpoint certified a guard that was replaced with a leaky "
            f"stub: {body}"
        )
        assert {"create_connection", "socket.connect", "getaddrinfo"} <= set(body["escapees"])
        assert body["status"]["guard_installed"] is False


class TestWhatStaysPublic:
    """Documented, deliberate exceptions — so a future agent does not
    'fix' them by accident."""

    @pytest.mark.parametrize("name,default", [("healthz", "/healthz"), ("metrics_endpoint", "/metrics")])
    def test_monitoring_routes_stay_public(self, name, default):
        r = TestClient(app_mod.app).get(route_path(name, default))
        assert r.status_code == 200, f"{default} must stay scrapable"