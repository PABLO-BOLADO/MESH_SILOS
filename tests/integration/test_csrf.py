"""CSRF: the middleware, the four cases, and the hole (BACK-B5, A4 control 1).

## Why this is a subprocess

`CSRFMiddleware.enabled` is decided **at import time** from
``$MESH_CSRF_DISABLE``, and several sibling modules set that variable to keep
their own subject readable. Whoever imports ``mesh_silos.backend.app`` first wins
— the same import-order problem ``test_api_decision_custody.py`` documents at
length. A throwaway process with its own environment is the only way to assert
what a *default* installation does.

## What is pinned, and what is pinned *as a defect*

Three of the four cases are the control working. The fourth is the finding:

    DISALLOWED Origin, no X-CSRF-Token  ->  201

`CSRFMiddleware` computes ``origin_ok`` and then requires it for the check to
happen at all:

    if method not in self.SAFE_METHODS and origin_str and origin_ok:

so an ``Origin`` outside ``$MESH_CORS_ORIGINS`` does not *fail* the check — it
**skips** it. CORS stops the attacker reading the answer; it does not undo the
state change. And because the deployed UI is mounted at ``/`` (the launcher's
``_mount_static``: "SPA + API share origin"), the app's own origin is not in the
default allowlist either, which is why "reject anything not in the list" is not a
one-line fix.

The mitigation is real and is the reason this is P2 and not P1: the credential is
a **bearer token in a header**, which a cross-origin page cannot read or forge.
That is a sentence that has to be true, so the test asserts it too: the same
hostile request **without** a token is refused, and refused as 401 — not silently
processed.

``test_a_disallowed_origin_is_processed_without_the_token`` is written so that
**fixing** the middleware makes it fail, and its failure message says which way
to update it. That is deliberate: the current behaviour is a decision on the
record, not an accident to be discovered again later.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

_SCRIPT = textwrap.dedent(
    """
    import json, os
    from pathlib import Path

    root = Path(os.environ["PROBE_DIR"])
    (root / "data").mkdir(parents=True, exist_ok=True)

    from fastapi.testclient import TestClient
    import mesh_silos.backend.app as app_mod

    store = app_mod._user_store
    try:
        store.create_user("b5_csrf", "b5-csrf-pw-0001", "reviewer")
    except Exception:
        pass

    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/api/auth/token",
               json={"username": "b5_csrf", "password": "b5-csrf-pw-0001"})
    assert r.status_code == 200, (r.status_code, r.text)
    tok = r.json()["access_token"]
    auth = {"Authorization": "Bearer " + tok}
    body = {"pair_key": "a.x<->b.y", "decision": "accept", "rationale": "csrf probe"}

    OUT = {}
    allowed = {"Origin": "http://localhost:3000"}
    evil = {"Origin": "https://evil.example"}

    # (a) allowed Origin, no header
    OUT["allowed_no_token"] = c.post("/api/review", json=body,
                                     headers={**auth, **allowed}).status_code

    # (b) allowed Origin, cookie + matching header
    c.cookies.set("mesh_silos_csrf", "a" * 32)
    OUT["allowed_matching"] = c.post(
        "/api/review", json=body,
        headers={**auth, **allowed, "X-CSRF-Token": "a" * 32}).status_code

    # (c) allowed Origin, mismatched header
    OUT["allowed_mismatch"] = c.post(
        "/api/review", json=body,
        headers={**auth, **allowed, "X-CSRF-Token": "b" * 32}).status_code

    # (d) disallowed Origin, no header  -- the finding
    OUT["disallowed_no_token"] = c.post("/api/review", json=body,
                                       headers={**auth, **evil}).status_code
    OUT["disallowed_acao"] = c.post("/api/review", json=body, headers={
        **auth, **evil}).headers.get("access-control-allow-origin")

    # (e) no Origin at all: a programmatic client, documented as exempt
    c.cookies.clear()
    OUT["no_origin"] = c.post("/api/review", json=body, headers=dict(auth)).status_code

    # (f) the hostile request WITHOUT a credential: 401, not a silent 201
    OUT["disallowed_no_auth"] = c.post("/api/review", json=body,
                                       headers=dict(evil)).status_code
    OUT["no_origin_no_auth"] = c.post("/api/review", json=body).status_code

    print("<<<JSON>>>" + json.dumps(OUT) + "<<<END>>>")
    """
)


@pytest.fixture(scope="module")
def csrf(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("b5-csrf")
    env = {k: v for k, v in os.environ.items() if not k.startswith("MESH_")}
    env.update({
        "PYTHONPATH": str(REPO) + os.pathsep + env.get("PYTHONPATH", ""),
        "MESH_AUTH_MODE": "local",
        "MESH_AUTH_RATELIMIT_DISABLE": "1",
        "MESH_API_SECRET": "b5-csrf-secret-not-for-production",
        "MESH_DATA_ROOT": str(tmp / "data"),
        "MESH_DATA_ROOTS": str(tmp / "data"),
        "MESH_INTAKE_DIR": str(tmp / "intake"),
        "MESH_OUT_DIR": str(tmp / "out"),
        "MESH_AUTH_DB": str(tmp / "auth.sqlite"),
        "MESH_API_AUDIT_LOG": str(tmp / ".silos" / "api-audit.jsonl"),
        "MESH_CORS_ORIGINS": "http://localhost:3000",
        "MESH_BOOTSTRAP_USER": "",
        "MESH_BOOTSTRAP_PASSWORD": "",
        "PROBE_DIR": str(tmp),
        # MESH_CSRF_DISABLE deliberately absent: this module tests the default.
    })
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT], cwd=str(REPO), env=env,
        capture_output=True, text=True, timeout=600,
    )
    assert proc.returncode == 0, f"probe failed:\n{proc.stdout}\n{proc.stderr}"
    marker = proc.stdout.split("<<<JSON>>>", 1)
    assert len(marker) == 2, f"probe produced no payload:\n{proc.stdout}\n{proc.stderr}"
    return json.loads(marker[1].split("<<<END>>>", 1)[0])


class TestTheControlWorksWhereItApplies:
    def test_an_allowed_origin_without_the_header_is_refused(self, csrf):
        assert csrf["allowed_no_token"] == 403, (
            "a browser POST from an allowed Origin carried no X-CSRF-Token and "
            f"was answered {csrf['allowed_no_token']}"
        )

    def test_an_allowed_origin_with_the_matching_header_passes(self, csrf):
        assert csrf["allowed_matching"] == 201

    def test_an_allowed_origin_with_a_mismatched_header_is_refused(self, csrf):
        assert csrf["allowed_mismatch"] == 403, (
            "double-submit compares the header against the cookie; a mismatch "
            "must be refused or the token proves nothing"
        )


class TestTheHole:
    def test_a_disallowed_origin_is_processed_without_the_token(self, csrf):
        """The finding. A cross-site request is *skipped*, not refused.

        This is the case CSRF exists for: the attacker's page sends
        ``Origin: https://evil.example``, which is by definition not in
        ``$MESH_CORS_ORIGINS``, so ``origin_ok`` is False, so the ``and
        origin_ok`` in the middleware makes the whole condition False and the
        request is processed with no token at all.

        **When the middleware is fixed**, this test will fail. That is the
        intent: the correct replacement asserts 403 here, and the docstring of
        ``CSRFMiddleware`` grows the sentence that says a same-origin request
        (the mounted UI) is legitimate even though it is not in the allowlist.
        """
        assert csrf["disallowed_no_token"] == 201, (
            "measured "
            f"{csrf['disallowed_no_token']}. If this is now 403, the hole was "
            "closed — update this test and the CSRF paragraph in "
            "docs/BACKEND_AUDIT.md together, and move A4-3 to FIXED."
        )

    def test_cors_does_not_hand_the_answer_to_the_attacker(self, csrf):
        """The half that does hold: no ACAO header, so the browser blocks the read."""
        assert csrf["disallowed_acao"] is None, (
            "a disallowed Origin was echoed back in Access-Control-Allow-Origin, "
            "so the attacker could read the response as well as cause it"
        )

    def test_the_same_hostile_request_without_a_credential_is_401(self, csrf):
        """The mitigation, measured. The state change needs a token it cannot have."""
        assert csrf["disallowed_no_auth"] == 401
        assert csrf["no_origin_no_auth"] == 401


class TestTheProgrammaticClientIsDeliberate:
    def test_a_request_with_no_origin_is_exempt(self, csrf):
        """Documented in the middleware's own docstring, and true.

        A programmatic client cannot be a CSRF attacker: CSRF is a property of
        browsers attaching ambient credentials. It is exempt by design, and
        pinned so a later change cannot make it an accident.
        """
        assert csrf["no_origin"] == 201
