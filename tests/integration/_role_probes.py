"""Shared HTTP probes for the roles x endpoints matrix tests.

Imported by ``test_role_matrix.py`` (which proves the matrix matches the
app) and ``test_token_revocation.py`` (which proves a disabled account
is locked out of *every* endpoint). Not a test module — the leading
underscore keeps pytest from collecting it.

Keeping the two in one place matters: if the revocation test walked a
different endpoint list than the matrix test, "all endpoints are 401"
would quietly mean "the endpoints I remembered".
"""

from __future__ import annotations

import os


def probe(key: str, token: str, sandbox: dict) -> tuple[str, str, dict]:
    """Return ``(method, path, kwargs)`` that exercises matrix row ``key``.

    ``sandbox`` must provide ``csv`` (a path to a small CSV) and
    ``sacrificial`` (a throwaway username for the disable endpoint).

    Bodies are valid on purpose: FastAPI validates the body *before* the
    handler runs, so a malformed body would answer 422 and hide whether
    authorization opened or closed.
    """
    csv_uri = f"csv:{sandbox['csv']}"

    if key == "POST /auth/token":
        # Public row. A wrong password is a 401 *from the credential
        # check itself*; the test that uses this knows that.
        return "POST", "/api/auth/token", {"json": {"username": "mx_probe", "password": "wrong-password"}}
    if key == "GET /auth/users":
        return "GET", "/api/auth/users", {}
    if key == "POST /auth/users":
        name = f"mx_probe_{os.urandom(4).hex()}"
        return "POST", "/api/auth/users", {"json": {"username": name, "password": "mx-probe-pw-1",
                                                "role": "auditor"}}
    if key == "DELETE /auth/users/{username}":
        # Must hit the real path, or the DELETE-specific gate is never
        # exercised and an engineer's "allowed" answer would be read as
        # a denial. The steward cell disables the sacrificial account,
        # which is why the name comes from the sandbox, not a literal.
        return "DELETE", f"/api/auth/users/{sandbox['sacrificial']}", {}
    if key == "POST /silos":
        return "POST", "/api/silos", {"json": {"name": "crm", "uri": csv_uri}}
    if key == "DELETE /silos/{name}":
        return "DELETE", "/api/silos/crm", {}
    if key == "POST /jobs/weave":
        return "POST", "/api/jobs/weave", {}
    if key == "POST /review":
        return "POST", "/api/review", {"json": {"pair_key": "crm.email<->erp.mail", "decision": "accept"}}
    if key == "POST /pairs/direction":
        # ``require_role`` runs before the body is applied, so a well-formed
        # body keeps a denied role at 403 and an allowed one at 201. The
        # override write is a no-op in the probe sandbox (no weave, so no
        # ``candidates_json_path``), which is exactly what a role probe wants.
        return "POST", "/api/pairs/direction", {
            "json": {"pair_key": "crm.email<->erp.mail", "direction": "1:X", "rationale": "role probe"}
        }
    if key == "POST /intake/save":
        return "POST", "/api/intake/save", {"json": {"framework_yaml": "empresa:\n  nombre: Test\n"}}
    if key == "POST /intake/document":
        # ``require_role`` runs before the suffix check, and an
        # unsupported type answers 415. So an allowed role sees 415 and
        # a denied role sees 403 — exactly the discrimination this table
        # needs, without a role probe writing a document to disk.
        return "POST", "/api/intake/document", {"json": {"filename": "probe.exe",
                                                        "content_base64": "AA=="}}
    if key == "POST /auth/logout":
        return "POST", "/api/auth/logout", {}
    if key == "GET /jobs/{job_id}":
        return "GET", "/api/jobs/job-does-not-exist", {}
    if key == "GET /compliance/{doc_name}":
        return "GET", "/api/compliance/DPIA.md", {}
    if key == "GET /artifacts/{name}":
        return "GET", "/api/artifacts/no-such-artefact.csv", {}
    if key == "GET /graph":
        return "GET", "/api/graph", {}
    if key == "GET /silos/{name}/assets":
        # A concrete, absent silo: ``authorizes`` counts 404, and an
        # allowed role reaching the handler is exactly what the row
        # asserts. Leaving it to the generic branch below would send the
        # literal ``{name}`` as the path parameter, which happens to 404
        # too -- an accident, not a probe.
        return "GET", "/api/silos/no-such-silo/assets", {}
    if key.startswith("GET /"):
        # The key is the human-readable label ("GET /overview"); the
        # path the request must actually hit is the matrix row's
        # ``path`` field, which carries the /api prefix (v0.6.5).
        # Deriving the path from the key sent every plain GET to the
        # root, where the route no longer exists.
        import mesh_silos.backend.auth as _auth
        policy = _auth.ROLE_MATRIX[key]
        return "GET", policy.path, {}
    raise AssertionError(f"no probe defined for matrix row {key!r}")


def authorizes(status: int) -> bool:
    """True when the status proves the authorization gate opened.

    404 counts: an allowed role that asks for a target which does not
    exist (``GET /jobs/nope``), or that fails a domain precondition
    (``POST /jobs/weave`` with no silos registered), still got past the
    gate. 415 counts for the same reason: an upload endpoint that refuses
    an unsupported file type has already decided *who* may call it, and
    415 is never emitted by an authorization guard in this app. 401/403/405
    never count.
    """
    return status < 400 or status in (404, 415)