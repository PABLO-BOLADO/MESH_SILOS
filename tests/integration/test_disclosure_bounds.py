"""Three disclosure bounds, measured rather than asserted in prose.

Each of these was a place where the product said or gave away more than
it should. All three were reproduced against this tree first, and each
test here fails if the bound is removed again.

1. **The air-gap claim was one vector wider than the control**
   (``v0.8.38`` audit finding). ``silos_mesh/security/air_gap.py`` patched
   ``connect``/``connect_ex``/``create_connection``/``getaddrinfo`` and
   nothing else, so ``socket.socket.sendto`` was open: a datagram could
   carry the contents of a local file off the machine — stdlib only,
   ``service.split()`` and all — while ``status()`` reported every
   egress vector patched and ``probe()`` reported ``blocked=True``.
   The bound is now a control, so it is measured here: the transmit
   call is refused by the guard, the stdlib exfiltration path is
   refused, and the loopback allowance still works.

2. **A 422 was an endpoint-discovery oracle.** FastAPI decodes the body
   before it runs dependencies, so a malformed body answered ``422``
   to an unauthenticated caller while a well-formed one answered
   ``401``. The difference told a stranger that the route exists and
   takes JSON. No body shape may now produce a body-validation answer
   without a token.

3. **An error response carried the server's filesystem layout.** A 422
   from the intake path echoed an absolute scratch path under the
   operator's home directory, and FastAPI's default validation payload
   echoed the submitted payload back — for ``POST /api/intake/document``
   that is a whole base64 document, written into whatever logs the
   response. Errors now identify the *field* and nothing else.

Not covered, and stated here rather than left for an auditor: an
unauthenticated probe still sees ``401`` for a protected route and
``404`` for one that does not exist. That is uniform across every
protected endpoint in the app and it is what lets a client know to log
in; closing it would mean answering 404 to unauthenticated callers
everywhere. What must never happen is a *third* answer — one that only
a route with a body model produces.
"""

from __future__ import annotations

import base64
import os
import socket
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

from fastapi.testclient import TestClient  # noqa: E402

from silos_mesh.security import air_gap  # noqa: E402
from silos_mesh.security.air_gap import AirGapViolation  # noqa: E402

# RFC 5737 TEST-NET-1: reserved for documentation, never globally
# routable. The guard refuses every attempt below before the kernel is
# asked, so nothing is emitted; the address is still chosen so that a
# regression fails loudly here rather than quietly reaching a host.
UNROUTABLE = ("192.0.2.1", 9)

MANAGED_ENV = (
    "SILOS_ALLOW_NETWORK",
    "SILOS_CSRF_DISABLE",
    "SILOS_DATA_ROOT",
    "SILOS_DATA_ROOTS",
    "SILOS_INTAKE_DIR",
    "SILOS_OUT_DIR",
    "SILOS_API_SECRET",
    "SILOS_AUTH_RATELIMIT_DISABLE",
    "SILOS_API_AUDIT_LOG",
)


# ---------------------------------------------------------------------------
# 1. The UDP transmit path.
# ---------------------------------------------------------------------------


@pytest.fixture
def guarded():
    """Install the real guard, then put ``socket`` back exactly.

    The guard is process-global by design, so it must not outlive the
    test: the rest of the suite legitimately needs loopback sockets.
    ``sendto``/``sendmsg`` are restored alongside the original four.
    """
    saved = {
        "create_connection": socket.create_connection,
        "getaddrinfo": socket.getaddrinfo,
        "connect": socket.socket.connect,
        "connect_ex": socket.socket.connect_ex,
        "sendto": socket.socket.sendto,
        "sendmsg": getattr(socket.socket, "sendmsg", None),
    }
    saved_allow = os.environ.pop("SILOS_ALLOW_NETWORK", None)
    try:
        assert air_gap.install_air_gap_guard(force=True) is True
        assert air_gap.guard_installed() is True
        yield
    finally:
        socket.create_connection = saved["create_connection"]
        socket.getaddrinfo = saved["getaddrinfo"]
        socket.socket.connect = saved["connect"]
        socket.socket.connect_ex = saved["connect_ex"]
        socket.socket.sendto = saved["sendto"]
        if saved["sendmsg"] is not None:
            socket.socket.sendmsg = saved["sendmsg"]
        if saved_allow is not None:
            os.environ["SILOS_ALLOW_NETWORK"] = saved_allow


def test_status_reports_the_udp_entry_point(guarded):
    """``status()`` must not under-report what is patched."""
    patched = air_gap.status()["patched"]
    assert patched.get("socket.sendto") is True, patched
    # ``sendmsg`` is reported only where the platform defines it. On
    # Windows ``socket.socket`` has no ``sendmsg``, and a report that
    # claimed it would be claiming a control that cannot exist.
    assert ("socket.sendmsg" in patched) == hasattr(socket.socket, "sendmsg")
    if hasattr(socket.socket, "sendmsg"):
        assert patched["socket.sendmsg"] is True


def test_udp_sendto_to_a_literal_is_refused_by_the_guard(guarded):
    """The hole: a datagram to an IP literal, which ``getaddrinfo`` allows."""
    before = air_gap.status()["refusals"]["socket.sendto"]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(AirGapViolation):
            sock.sendto(b"exfil", UNROUTABLE)
    assert air_gap.status()["refusals"]["socket.sendto"] == before + 1


def test_the_stdlib_exfiltration_path_is_refused(guarded, tmp_path):
    """The audit's own reproduction, stdlib only.

    Read a local file, loop over ``service.split()``, ``sendto`` each
    chunk. This is the shape that made the air-gap claim false: nothing
    here needs a third-party library, and an IP literal never reaches
    the ``getaddrinfo`` guard.
    """
    secret = tmp_path / "customer_pii.csv"
    secret.write_text("email,cnpj\nana@example.invalid,12345678909\n", encoding="utf-8")
    service = str(secret)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for chunk in service.split():
            with pytest.raises(AirGapViolation):
                sock.sendto(chunk.encode(), UNROUTABLE)


def test_the_loopback_allowance_survives_the_udp_guard(guarded):
    """Closing the vector must not break the product's own local traffic."""
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(5.0)
    try:
        port = rx.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
            tx.sendto(b"loopback-ok", ("127.0.0.1", port))
        assert rx.recv(64) == b"loopback-ok"
    finally:
        rx.close()


def test_probe_exercises_the_udp_vector_and_stays_green(guarded):
    """The self-report must carry the vector, not just the patch."""
    report = air_gap.probe()
    names = [v.name for v in report.vectors]
    assert "socket.sendto" in names, names
    assert report.blocked is True, report.detail
    assert report.escapees == ()
    # The verdict must not be readable as wider than it is.
    assert "gethostbyname" in report.detail


# ---------------------------------------------------------------------------
# 2 and 3. The API's error surface.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def api(tmp_path_factory):
    """Isolated API: own data root, own audit log, two known users."""
    root = tmp_path_factory.mktemp("silos-disclosure")
    saved = {k: os.environ.get(k) for k in MANAGED_ENV}
    os.environ["SILOS_ALLOW_NETWORK"] = "1"  # the app's own guard stays off
    os.environ["SILOS_CSRF_DISABLE"] = "1"
    os.environ["SILOS_AUTH_RATELIMIT_DISABLE"] = "1"
    os.environ["SILOS_API_SECRET"] = "disclosure-secret-not-production"
    os.environ["SILOS_DATA_ROOT"] = str(root / "data")
    os.environ["SILOS_DATA_ROOTS"] = str(root / "data")
    os.environ["SILOS_INTAKE_DIR"] = str(root / "intake")
    os.environ["SILOS_OUT_DIR"] = str(root / "out")
    os.environ["SILOS_API_AUDIT_LOG"] = str(root / "api-audit.jsonl")
    (root / "data").mkdir(parents=True, exist_ok=True)

    import backend.app as app_mod

    for user, pw, role in (
        ("disc_rev", "disc-reviewer-pw-01", "reviewer"),
        ("disc_eng", "disc-engineer-pw-01", "engineer"),
        ("disc_stew", "disc-steward-pw-01", "steward"),
    ):
        try:
            app_mod._user_store.create_user(user, pw, role)
        except Exception:
            pass
    try:
        yield app_mod
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@pytest.fixture
def c(api):
    with TestClient(api.app) as client:
        yield client


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _login(c: TestClient, user: str, pw: str) -> str:
    r = c.post("/api/auth/token", json={"username": user, "password": pw})
    assert r.status_code == 200, f"login failed for {user}: {r.status_code} {r.text}"
    return r.json()["access_token"]


#: Every body shape a stranger can send. None of them may produce a
#: body-validation answer without a token.
BODY_SHAPES = {
    "valid": {"json": {"pair_key": "crm.id<->erp.id", "decision": "accept"}},
    "missing-field": {"json": {"pair_key": "crm.id<->erp.id"}},
    "empty-object": {"json": {}},
    "wrong-type": {"json": {"pair_key": 5, "decision": ["accept"]}},
}


@pytest.mark.parametrize("shape", sorted(BODY_SHAPES))
def test_no_body_shape_answers_with_validation_while_unauthenticated(c, shape):
    """Finding 2: 422 must never be observable without a token."""
    r = c.post("/api/review", **BODY_SHAPES[shape])
    assert r.status_code == 401, f"{shape} -> {r.status_code} {r.text}"
    assert r.json()["detail"]["code"] == "SILOS_E004"


def test_malformed_json_also_answers_401_and_not_422(c):
    """The shape that was the oracle: the body never reaches a dependency."""
    r = c.post(
        "/api/review",
        content="{not json",
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 401, f"{r.status_code} {r.text}"


def test_the_same_body_without_and_with_a_token(c):
    """The proof in one line: same body, different caller, different answer."""
    body = {"pair_key": "crm.id<->erp.id"}
    anon = c.post("/api/review", json=body)
    reviewer = c.post("/api/review", json=body, headers=_bearer(_login(c, "disc_rev", "disc-reviewer-pw-01")))
    assert anon.status_code == 401
    assert reviewer.status_code == 422, reviewer.text
    # ...and the field is named, so the caller who *is* authorised still
    # learns what to fix.
    assert reviewer.json()["detail"][0]["loc"] == ["body", "decision"]


def test_the_role_gate_still_answers_403(c):
    """A fix that made every failure 401 would have removed this control."""
    engineer = _login(c, "disc_eng", "disc-engineer-pw-01")
    r = c.post(
        "/api/review",
        json={"pair_key": "crm.id<->erp.id", "decision": "accept"},
        headers=_bearer(engineer),
    )
    assert r.status_code == 403, r.text


def test_the_public_login_route_still_answers_its_own_validation_error(c):
    """``POST /api/auth/token`` has no token yet; 401 there locks users out."""
    r = c.post("/api/auth/token", json={})
    assert r.status_code == 422, r.text
    assert [e["loc"] for e in r.json()["detail"]] == [["body", "username"], ["body", "password"]]


def test_validation_errors_do_not_echo_the_request(c):
    """Finding 3: no ``input``, no ``ctx`` — they carried the payload."""
    reviewer = _bearer(_login(c, "disc_rev", "disc-reviewer-pw-01"))
    r = c.post("/api/review", json={"pair_key": "crm.id<->erp.id"}, headers=reviewer)
    body = r.text
    assert r.status_code == 422
    assert '"input"' not in body, body
    assert '"ctx"' not in body, body
    # Still useful: the field, and why.
    assert '"decision"' in body and "required" in body.lower()


def test_validation_errors_do_not_echo_an_uploaded_document(c):
    """``input`` on the intake route was the whole base64 document."""
    steward = _bearer(_login(c, "disc_stew", "disc-steward-pw-01"))
    secret = base64.b64encode(b"CONFIDENTIAL-PAYSLIP-BYTES" * 40).decode()
    r = c.post("/api/intake/document", json={"content_base64": secret}, headers=steward)
    assert r.status_code == 422
    assert secret[:40] not in r.text, "the submitted document was echoed back"
    assert "filename" in r.text


def test_an_http_exception_detail_cannot_carry_a_server_path(c, api, monkeypatch):
    """Finding 3, second channel: ``HTTPException.detail`` is free-form.

    The intake path interpolates an extractor message into ``detail``,
    and those messages embed the file path — that is how an absolute
    path under the operator's home directory reached a 422. The intake
    route itself is not edited; the handler closes the channel.
    """
    import silos_mesh.extractors as extractors

    def boom(path):
        raise extractors.ExtractionError(f"file not found: {path}")

    monkeypatch.setattr(extractors, "extract", boom)
    steward = _bearer(_login(c, "disc_stew", "disc-steward-pw-01"))
    r = c.post(
        "/api/intake/document",
        json={
            "filename": "report.pdf",
            "content_base64": base64.b64encode(b"%PDF-1.4 fake").decode(),
        },
        headers=steward,
    )
    assert r.status_code == 422, r.text
    assert "<path redacted>" in r.text, r.text
    assert api.__file__ not in r.text
    for leak in (":\\", "/home/", "Users"):
        assert leak not in r.text, f"absolute path leaked ({leak}): {r.text}"


def test_routing_shapes_other_code_depends_on_are_unchanged(c):
    """404/405 must keep their bodies; a sanitiser that ate them would
    break the launcher's "did I print a route that exists" check."""
    assert c.post("/api/definitely-not-here", json={}).status_code == 404
    assert c.post("/api/definitely-not-here", json={}).json() == {"detail": "Not Found"}
    assert c.request("GET", "/api/review").status_code == 405
    unauth = c.post("/api/review", json={"pair_key": "a<->b"})
    assert unauth.status_code == 401
    assert unauth.json() == {
        "detail": {"code": "SILOS_E004", "message": "Authorization header missing"}
    }