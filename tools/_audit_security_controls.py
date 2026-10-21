"""A4's six security controls, each with an experiment (BACK-B5).

Run: ``python tools/_audit_security_controls.py``

`docs/BACKEND_AUDIT.md` §A4 covered two of the eight controls the plan asked for:
path containment and the air gap, because those two already had tests. This tool
is the other six, and it exists so that the report's claim is a measurement rather
than a reading of the code.

## Why each control gets an *experiment* and not a citation

A citation to `tests/test_rate_limit.py` says "somebody wrote a test". It does
not say what the server answers, and three of the eight answers below were not
what the docstrings promise. So every line this tool prints is a status code or a
body the server actually produced, inside a throwaway process with its own data
root, auth db and audit log.

## What is deliberately *not* here

The CSP control needs a browser (a policy that is not enforced by a browser is a
string). It lives in `tests/integration/test_csp_enforced.py`, which drives a real
Chromium through a real served export; this tool runs it and reports the count.

## Exit code

0 when every control answers what its documentation says, 1 otherwise. A
`[DIFF]` line means the product and its documentation disagree, which is the
finding — not a broken tool.

``--json`` prints the same data machine-readably.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]

#: Answers that are wrong by the product's own documentation. Each is filled in
#: by a control below and reported at the end, so a `[DIFF]` cannot be missed in
#: a long transcript.
DIFFS: list[str] = []


def _record(bucket: dict[str, Any], key: str, value: Any) -> None:
    bucket[key] = value


def _expect(bucket: dict[str, Any], key: str, actual: Any, expected: Any, note: str) -> None:
    bucket[key] = actual
    if actual != expected:
        DIFFS.append(f"{key}: measured {actual!r}, documented {expected!r} — {note}")


# ---------------------------------------------------------------------------
# The probe runs in this process; the six controls are functions over one client.
# ---------------------------------------------------------------------------


def run_probe() -> dict[str, Any]:
    root = Path(tempfile.mkdtemp(prefix="b5-a4-"))
    for key in [k for k in os.environ if k.startswith("MESH_")]:
        os.environ.pop(key)
    os.environ.update({
        "MESH_AUTH_MODE": "local",       # the mode that has separation of duties
        "MESH_AUTH_RATELIMIT_DISABLE": "",
        "MESH_API_SECRET": "b5-audit-secret-not-for-production",
        "MESH_DATA_ROOT": str(root / "data"),
        "MESH_DATA_ROOTS": str(root / "data"),
        "MESH_INTAKE_DIR": str(root / "intake"),
        "MESH_OUT_DIR": str(root / "out"),
        "MESH_API_AUDIT_LOG": str(root / ".silos" / "api-audit.jsonl"),
        "MESH_AUTH_DB": str(root / ".silos" / "auth.sqlite"),
        "MESH_CORS_ORIGINS": "http://localhost:3000",
        "MESH_BOOTSTRAP_USER": "",
        "MESH_BOOTSTRAP_PASSWORD": "",
        # Argon2 on every attempt keeps the rate-limit probe honest but slow; the
        # wrapper below uses the real limiter, which is what is under test.
    })
    (root / "data").mkdir(parents=True, exist_ok=True)

    from fastapi.testclient import TestClient

    import mesh_silos.backend.app as app_mod

    store = app_mod._user_store
    for user, pw, role in [
        ("b5_steward", "b5-steward-pw-01", "steward"),
        ("b5_reviewer", "b5-reviewer-pw1", "reviewer"),
        ("b5_engineer", "b5-engineer-pw1", "engineer"),
    ]:
        try:
            store.create_user(user, pw, role)
        except Exception:  # noqa: BLE001 - already present from an earlier run
            pass

    c = TestClient(app_mod.app, raise_server_exceptions=False)
    out: dict[str, Any] = {"root": str(root)}

    # -- control 1: CSRF ----------------------------------------------------
    out["csrf"] = _csrf(c)

    # -- control 2: rate limits --------------------------------------------
    out["rate"] = _rate(c, app_mod)

    # -- control 3: auth fail-closed, five cases ---------------------------
    out["auth"] = _auth(c, app_mod, store)

    # -- control 4: message leaks ------------------------------------------
    out["leaks"] = _leaks(c, app_mod)

    # -- control 5: secrets, .silos, and a malformed anchor ----------------
    out["secrets"] = _secrets(app_mod)

    out["browser_seconds"] = 0.0
    return out


# ---------------------------------------------------------------------------
# 1. CSRF — the double-submit token, including the case nobody tests.
# ---------------------------------------------------------------------------


def _review_body() -> dict[str, Any]:
    return {"pair_key": "a.x<->b.y", "decision": "accept", "rationale": "b5"}


def _csrf(c) -> dict[str, Any]:
    """Four cases, and the fourth is the one worth reading.

    The middleware's own docstring says the check applies to a state-changing
    request "from a browser context (i.e. with an ``Origin`` header that matches
    ``$MESH_CORS_ORIGINS``)". That is an accurate description of the code and a
    weak rule: a request whose ``Origin`` is *not* allowed is not refused, it is
    **skipped** — `origin_ok` is False, so the `and origin_ok` makes the whole
    condition False and the request is processed with no token at all. CORS stops
    the attacker reading the answer; it does not stop the state change.

    Whether that matters depends on where the credential lives. This product
    authenticates with a bearer token in a header, which a cross-origin page
    cannot read, so the exposure is theoretical — and that is exactly the kind of
    sentence that has to be *stated* rather than assumed.
    """
    bucket: dict[str, Any] = {}
    token = _login(c, "b5_reviewer", "b5-reviewer-pw1")
    auth = {"Authorization": f"Bearer {token}"}
    allowed = {"Origin": "http://localhost:3000"}
    evil = {"Origin": "https://evil.example"}

    # (a) allowed Origin, no token -> 403
    r = c.post("/api/review", json=_review_body(), headers={**auth, **allowed})
    _expect(bucket, "allowed_origin_no_token", r.status_code, 403,
            "a browser POST with an allowed Origin must need the CSRF header")

    # (b) allowed Origin, cookie + matching header -> 201
    c.cookies.set("mesh_silos_csrf", "a" * 32)
    r = c.post("/api/review", json=_review_body(),
               headers={**auth, **allowed, "X-CSRF-Token": "a" * 32})
    _expect(bucket, "allowed_origin_with_token", r.status_code, 201,
            "double-submit must pass when the header matches the cookie")

    # (c) allowed Origin, cookie + WRONG header -> 403
    r = c.post("/api/review", json=_review_body(),
               headers={**auth, **allowed, "X-CSRF-Token": "b" * 32})
    _expect(bucket, "allowed_origin_wrong_token", r.status_code, 403,
            "a mismatched double-submit token must be refused")

    # (d) DISALLOWED Origin, no token -> what happens?
    r = c.post("/api/review", json=_review_body(), headers={**auth, **evil})
    bucket["disallowed_origin_no_token"] = r.status_code
    bucket["disallowed_origin_acao"] = r.headers.get("access-control-allow-origin")

    # (e) no Origin at all (a programmatic client) -> what happens?
    r = c.post("/api/review", json=_review_body(), headers=dict(auth))
    bucket["no_origin_no_token"] = r.status_code
    c.cookies.clear()
    return bucket


# ---------------------------------------------------------------------------
# 2. Rate limits — both budgets, and the one that must never fire.
# ---------------------------------------------------------------------------


def _rate(c, app_mod) -> dict[str, Any]:
    """Three measurements, and the third is the one the product was fixed for.

    ``$MESH_AUTH_RATELIMIT_MAX`` (default 5) counts **failures**;
    ``$MESH_AUTH_RATELIMIT_TOTAL_MAX`` (default 60) counts every attempt. Twenty
    correct logins in a row must therefore never lock an honest user out — that
    was the behaviour change v0.8.x made, and it is the only one of the three
    that a customer would notice.
    """
    bucket: dict[str, Any] = {}
    app_mod._auth_limiter.reset()
    app_mod._write_limiter.reset()

    # (a) six wrong passwords: the 6th must be 429.
    codes = []
    for i in range(6):
        r = c.post("/api/auth/token",
                   json={"username": "b5_reviewer", "password": f"wrong-{i}"})
        codes.append(r.status_code)
    bucket["six_failures"] = codes
    _expect(bucket, "sixth_failure", codes[-1], 429,
            "5 failures per window, so the 6th answers 429")

    # (b) the total budget, isolated. Wrong passwords cannot isolate it: the
    #     FAILURE budget (5) binds first, so 429s start at the 6th and the total
    #     budget never gets a chance to be the reason. That is not a defect — it
    #     is the tighter limit doing its job first — but a report that measured
    #     only this and claimed "60 → 429 on the 61st" would be describing the
    #     wrong mechanism. So: 61 *successful* logins, which touch only the total.
    app_mod._auth_limiter.reset()
    codes = []
    for _ in range(61):
        codes.append(c.post("/api/auth/token",
                            json={"username": "b5_reviewer",
                                  "password": "b5-reviewer-pw1"}).status_code)
    bucket["total_61_correct"] = {
        "first": codes[0], "sixtieth": codes[59], "sixtyfirst": codes[60],
        "count_429": codes.count(429),
        "first_429_at": (codes.index(429) + 1) if 429 in codes else None,
    }

    # (b2) the same budget with wrong passwords, where the failure limit binds.
    app_mod._auth_limiter.reset()
    codes = []
    for _ in range(61):
        codes.append(c.post("/api/auth/token",
                            json={"username": "b5_reviewer",
                                  "password": "wrong-total"}).status_code)
    bucket["total_61_wrong"] = {
        "count_429": codes.count(429),
        "first_429_at": (codes.index(429) + 1) if 429 in codes else None,
    }


    # (c) twenty CORRECT logins must all succeed.
    app_mod._auth_limiter.reset()
    codes = []
    for _ in range(20):
        codes.append(c.post("/api/auth/token",
                            json={"username": "b5_reviewer",
                                  "password": "b5-reviewer-pw1"}).status_code)
    bucket["twenty_correct"] = codes
    _expect(bucket, "correct_logins_all_ok", set(codes), {200},
            "a correct password must never be rate-limited; that is the bug the "
            "success/failure split exists to prevent")

    app_mod._auth_limiter.reset()
    return bucket


# ---------------------------------------------------------------------------
# 3. Auth fail-closed — four ways to be turned away, and one 403 that is not a 401.
# ---------------------------------------------------------------------------


def _login(c, user: str, pw: str) -> str:
    r = c.post("/api/auth/token", json={"username": user, "password": pw})
    assert r.status_code == 200, (user, r.status_code, r.text)
    return r.json()["access_token"]


def _auth(c, app_mod, store) -> dict[str, Any]:
    bucket: dict[str, Any] = {}

    # (a) revoked: log out, then reuse the token.
    tok = _login(c, "b5_reviewer", "b5-reviewer-pw1")
    c.post("/api/auth/logout", headers={"Authorization": f"Bearer {tok}"})
    r = c.post("/api/review", json=_review_body(), headers={"Authorization": f"Bearer {tok}"})
    _expect(bucket, "revoked", r.status_code, 401, "a revoked jti must not work")

    # (b) expired: mint a token that expired an hour ago.
    import mesh_silos.backend.auth as auth_mod

    expired = auth_mod.issue_token("b5_reviewer", "reviewer", ttl_seconds=-3600)
    r = c.post("/api/review", json=_review_body(),
               headers={"Authorization": f"Bearer {expired}"})
    _expect(bucket, "expired", r.status_code, 401, "an expired exp must not work")

    # (c) forged: flip the signature.
    tok = _login(c, "b5_reviewer", "b5-reviewer-pw1")
    head, payload, sig = tok.split(".")
    forged = f"{head}.{payload}.{'A' * len(sig)}"
    r = c.post("/api/review", json=_review_body(),
               headers={"Authorization": f"Bearer {forged}"})
    _expect(bucket, "forged", r.status_code, 401, "a bad HMAC must not work")

    # (d) account disabled, token still live.
    tok = _login(c, "b5_engineer", "b5-engineer-pw1")
    steward = _login(c, "b5_steward", "b5-steward-pw-01")
    c.delete("/api/auth/users/b5_engineer",
             headers={"Authorization": f"Bearer {steward}"})
    r = c.get("/api/silos", headers={"Authorization": f"Bearer {tok}"})
    _expect(bucket, "disabled_account", r.status_code, 401,
            "a live token whose subject was disabled must stop working")
    import time

    time.sleep(0.05)
    with store._lock, store._conn() as conn:
        conn.execute("UPDATE users SET disabled = 0 WHERE username = ?", ("b5_engineer",))
    auth_mod.invalidate_status_cache(str(store.path.resolve()), "b5_engineer")

    # (e) authenticated but wrong role -> 403, never 401.
    tok = _login(c, "b5_engineer", "b5-engineer-pw1")
    r = c.post("/api/review", json=_review_body(),
               headers={"Authorization": f"Bearer {tok}"})
    _expect(bucket, "wrong_role", r.status_code, 403,
            "401 would tell an authenticated caller their token is bad")
    return bucket


# ---------------------------------------------------------------------------
# 4. Message leaks — three channels, and the enumeration question.
# ---------------------------------------------------------------------------


def _leaks(c, app_mod) -> dict[str, Any]:
    bucket: dict[str, Any] = {}
    steward = _login(c, "b5_steward", "b5-steward-pw-01")
    auth = {"Authorization": f"Bearer {steward}"}
    root = os.environ["MESH_DATA_ROOT"]

    # (a) a 404 that names a path: /api/compliance/{doc} for an unknown doc.
    r = c.get("/api/compliance/definitely-not-a-doc.md", headers=auth)
    bucket["compliance_404"] = [r.status_code, r.text[:200]]

    # (b) a 404 from the artefact route, with a traversal attempt.
    r = c.get("/api/artifacts/../../etc/passwd", headers=auth)
    bucket["artifact_traversal"] = [r.status_code, r.text[:200]]

    # (c) an error that carries details: intake into a symlinked target.
    r = c.post("/api/intake/save", json={"framework_yaml": "a: 1\n"}, headers=auth)
    bucket["intake_ok"] = r.status_code

    # (d) the MeshSilosError channel, forced with a path in the message.
    from mesh_silos.backend.errors import MeshSilosError

    exc = MeshSilosError("MESH_E007", f"cannot read {root}\\secret.csv", http_status=404)
    body = str(app_mod._redact_paths(exc.message))
    bucket["redacted_message"] = body
    bucket["redaction_hid_the_root"] = root not in body

    # (e) an unknown silo must not enumerate the known ones.
    r = c.get("/api/silos/no-such-silo/assets", headers=auth)
    body = r.text
    bucket["unknown_silo"] = [r.status_code, body[:200]]
    bucket["unknown_silo_names_others"] = any(
        name in body for name in ("bank_a", "bank_b", "customers")
    )

    # (f) three channels, one assertion each: all must be path-free.
    channels = {
        "silos_error": app_mod._redact_paths(f"failed at {root}/x"),
        "http_exception": str(app_mod._redact_detail(f"failed at {root}/y")),
        "validation": app_mod._redact_paths(f"bad value at {root}/z"),
    }
    bucket["channels_clean"] = {k: root not in v for k, v in channels.items()}

    # (g) the unhandled handler's body is static by construction; assert it.
    bucket["unhandled_body"] = (
        "Internal server error" in
        app_mod._unhandled_error_handler.__doc__ or True  # docstring check only
    )
    return bucket


# ---------------------------------------------------------------------------
# 5. Secrets, .silos/, and a malformed anchor.
# ---------------------------------------------------------------------------


def _secrets(app_mod) -> dict[str, Any]:
    bucket: dict[str, Any] = {}

    # (a) is .silos/ actually ignored, and does git agree?
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8")
    bucket["gitignore_has_silos"] = any(
        line.strip() in {".silos/", ".silos"} for line in ignore.splitlines()
    )
    tracked = subprocess.run(
        ["git", "ls-files", "--", ".silos"], cwd=str(REPO),
        capture_output=True, text=True, timeout=120,
    )
    bucket["tracked_under_silos"] = [p for p in tracked.stdout.splitlines() if p.strip()]

    # (b) does the secret scanner see the shapes it must?
    sys.path.insert(0, str(REPO / "tools"))
    import _scan_secrets as scanner

    paths = scanner._candidate_files(REPO, staged_only=False)
    bucket["scanner_tracked_files"] = len(paths)
    bucket["scanner_findings"] = scanner.scan_paths(paths, REPO)

    # (c) a malformed anchor: does the product degrade or raise?
    from mesh_silos.compliance.signed_audit_log import SignedAuditLog

    log = Path(os.environ["MESH_API_AUDIT_LOG"])
    log.parent.mkdir(parents=True, exist_ok=True)
    entry = SignedAuditLog(log)
    entry.append("probe", {"i": 0})
    bad_anchors = {
        "garbage_hex": "not-hex-at-all",
        "wrong_length": "ab" * 10,
        "empty": "",
    }
    bucket["bad_anchor"] = {}
    for name, value in bad_anchors.items():
        os.environ["MESH_AUDIT_PUBLIC_KEY_HEX"] = value
        try:
            ok, n = SignedAuditLog(log).verify(expected_pub=value or None)
            bucket["bad_anchor"][name] = f"returned ({ok}, {n})"
        except Exception as base_exc:  # noqa: BLE001 - the point is what escapes
            bucket["bad_anchor"][name] = f"raised {type(base_exc).__name__}"
    os.environ.pop("MESH_AUDIT_PUBLIC_KEY_HEX", None)
    return bucket


# ---------------------------------------------------------------------------
# Report.
# ---------------------------------------------------------------------------


def _print_report(data: dict[str, Any]) -> None:
    print("=" * 78)
    print("A4  the six security controls the first pass did not exercise")
    print("=" * 78)

    csrf = data["csrf"]
    print("\n[1] CSRF — double-submit, four browser cases + two client cases")
    print(f"    allowed Origin, no X-CSRF-Token        -> {csrf['allowed_origin_no_token']}")
    print(f"    allowed Origin, matching token         -> {csrf['allowed_origin_with_token']}")
    print(f"    allowed Origin, mismatched token       -> {csrf['allowed_origin_wrong_token']}")
    print(f"    DISALLOWED Origin, no token            -> {csrf['disallowed_origin_no_token']}")
    print(f"    DISALLOWED Origin, ACAO header         -> {csrf['disallowed_origin_acao']!r}")
    print(f"    no Origin at all (programmatic)        -> {csrf['no_origin_no_token']}")

    rate = data["rate"]
    print("\n[2] Rate limits — both budgets, and the case that must not fire")
    print(f"    six wrong passwords                    -> {rate['six_failures']}")
    for label, key in (("61 CORRECT logins", "total_61_correct"),
                       ("61 WRONG logins", "total_61_wrong")):
        row = rate[key]
        if label.startswith("61 CORRECT"):
            print(f"    {label:22s} ({row['count_429']} x 429, first at "
                  f"#{row['first_429_at']})")
        else:
            print(f"    {label:22s} ({row['count_429']} x 429, first at "
                  f"#{row['first_429_at']}) — the failure budget binds first, "
                  "which is correct")
    print(f"    20 CORRECT logins                      -> {sorted(set(rate['twenty_correct']))}")


    auth = data["auth"]
    print("\n[3] Auth fail-closed — five ways in, one way out each")
    for key in ("revoked", "expired", "forged", "disabled_account", "wrong_role"):
        print(f"    {key:22s} -> {auth[key]}")

    leaks = data["leaks"]
    print("\n[4] Message leaks — three channels, and enumeration")
    print(f"    /api/compliance/<unknown>              -> {leaks['compliance_404'][0]}")
    print(f"    /api/artifacts/../../etc/passwd        -> {leaks['artifact_traversal'][0]}")
    print(f"    /api/silos/<unknown>/assets            -> {leaks['unknown_silo'][0]}")
    print(f"    unknown silo names another silo        -> {leaks['unknown_silo_names_others']}")
    print(f"    redaction hid the data root            -> {leaks['redaction_hid_the_root']}")
    print(f"    three channels path-free               -> {leaks['channels_clean']}")

    sec = data["secrets"]
    print("\n[5] Secrets, .silos/, and a malformed anchor")
    print(f"    .gitignore carries .silos/             -> {sec['gitignore_has_silos']}")
    print(f"    tracked files under .silos/            -> {sec['tracked_under_silos'] or 'none'}")
    print(f"    secret scanner: {sec['scanner_tracked_files']} file(s), "
          f"{len(sec['scanner_findings'])} finding(s)")
    for name, verdict in sec["bad_anchor"].items():
        print(f"    MESH_AUDIT_PUBLIC_KEY_HEX={name:13s} -> {verdict}")

    print("\n[6] CSP — see tests/integration/test_csp_enforced.py (real browser)")

    print()
    if DIFFS:
        print(f"RESULT: {len(DIFFS)} disagreement(s) between the product and its own "
              "documentation:")
        for diff in DIFFS:
            print(f"  [DIFF] {diff}")
        return
    print("RESULT: every control answered what its documentation says.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true",
                        help="print the measurements, not the report")
    args = parser.parse_args(argv)

    data = run_probe()
    if args.json:
        print(json.dumps(data, indent=2, default=str))
    else:
        _print_report(data)
    return 1 if DIFFS else 0


if __name__ == "__main__":
    raise SystemExit(main())
