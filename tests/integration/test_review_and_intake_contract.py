"""`POST /api/review` and `POST /api/intake/save`: the two write paths, pinned (B15).

## Why these two

They are the only two endpoints whose whole purpose is to *put something on
disk that a human will later rely on*. Every other route reads. A shape change
here does not break a screen, it corrupts a record:

* `/review` is the custody trail. Its `audit` receipt is the only evidence a
  caller gets that the decision was signed rather than acknowledged, and the
  page that shows a green tick reads `ok` and `audit.chain_hash`.
* `/intake/save` is the only endpoint in the product that rewrites a file in
  place, and the bytes it returns (`sha256`, `bytes`) are the only thing
  letting an auditor prove the draft on disk is the draft that was submitted.

Both had tests for *behaviour* (`test_api_decision_custody.py`,
`test_intake_save_*`) and none for **shape**. That is the gap this closes.

## Why a subprocess

Same reason as `test_graph_contract.py`: importing `mesh_silos.backend.app`
here perturbs the session-wide state singleton every sibling module shares, and
whoever imports it first owns that decision. A payload produced by a real
`TestClient` inside a throwaway process is the only way to assert the *wire*
shape without taking a position on module import order.

## What is deliberately not asserted

The `anchored` value is not pinned to a constant: it reflects whether
`$MESH_AUDIT_PUBLIC_KEY_HEX` is set, and the contract is that the key is
*present and boolean*, not that this installation has an anchor. Asserting a
literal would make the test agree with whichever environment ran it.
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

#: Keys `POST /api/review` returns. `frontend/lib/api.ts::submitReview` reads
#: `ok`; the review page renders `decision`; `audit` is the custody receipt the
#: UI shows as "signed". Literal on purpose — a test that derives its
#: expectation from the code under test cannot notice the code changing.
REVIEW_KEYS = {"ok", "reviewer", "decision", "audit"}

#: Keys of the receipt `record_audit` returns. `mirror_cap` and
#: `evicted_from_mirror` are there because `/api/audit` publishes the same bound
#: and a reader must be able to reconcile the two without arithmetic.
AUDIT_RECEIPT_KEYS = {
    "chain_hash",
    "durable",
    "path",
    "anchored",
    "mirror_cap",
    "evicted_from_mirror",
}

#: Keys `POST /api/intake/save` returns. `sha256` and `bytes` are the receipt an
#: auditor uses to prove the file on disk is the one submitted.
INTAKE_KEYS = {"ok", "path", "sha256", "bytes"}

FRAMEWORK_YAML = """\
version: 1
controller: "ACME SA"
purposes:
  - name: "customer support"
    lawful_basis: "contract"
  - name: "fraud detection"
    lawful_basis: "legitimate_interest"
"""

_SCRIPT = textwrap.dedent(
    """
    import json, os, sys
    from pathlib import Path

    root = Path(os.environ["PROBE_DIR"])
    (root / "data").mkdir(parents=True, exist_ok=True)

    # The app is imported here, with the env above in place.
    from fastapi.testclient import TestClient
    import mesh_silos.backend.app as app_mod

    store = app_mod._user_store
    for user, pw, role in [
        ("b15_steward", "b15-steward-pw-1", "steward"),
        ("b15_reviewer", "b15-reviewer-pw1", "reviewer"),
        ("b15_engineer", "b15-engineer-pw1", "engineer"),
    ]:
        try:
            store.create_user(user, pw, role)
        except Exception:
            pass

    c = TestClient(app_mod.app, raise_server_exceptions=False)

    def login(user, pw):
        r = c.post("/api/auth/token", json={"username": user, "password": pw})
        assert r.status_code == 200, (user, r.status_code, r.text)
        return {"Authorization": "Bearer " + r.json()["access_token"]}

    steward = login("b15_steward", "b15-steward-pw-1")
    reviewer = login("b15_reviewer", "b15-reviewer-pw1")
    engineer = login("b15_engineer", "b15-engineer-pw1")

    out = {"root": str(root)}

    # -- /review ---------------------------------------------------------
    review = {"pair_key": "crm.dni<->erp.dni", "decision": "accept",
              "rationale": "same identifier, 100% uniqueness on both sides"}
    r = c.post("/api/review", json=review, headers=reviewer)
    out["review_status"] = r.status_code
    out["review_body"] = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text
    out["review_engineer_status"] = c.post("/api/review", json=review, headers=engineer).status_code
    out["review_no_separator"] = c.post("/api/review",
        json={"pair_key": "crm.dni", "decision": "accept"}, headers=reviewer).status_code
    out["review_bad_decision"] = c.post("/api/review",
        json={"pair_key": "a<->b", "decision": "maybe"}, headers=reviewer).status_code

    # The default ``MESH_AUTH_MODE=system`` answers a credential-less request as
    # the local operator (``auth.py::system_principal``), which is documented
    # and deliberate. What must not happen is the same request being answered
    # when the operator opted into ``local``, so both halves are measured:
    # flipping the env var takes effect immediately because ``identity_mode()``
    # reads it per call.
    out["anonymous_in_system_mode"] = c.post("/api/review", json=review).status_code
    os.environ["MESH_AUTH_MODE"] = "local"
    out["anonymous_in_local_mode"] = c.post("/api/review", json=review).status_code
    out["local_mode_token_still_works"] = c.post(
        "/api/review", json=review, headers=reviewer).status_code
    os.environ["MESH_AUTH_MODE"] = "system"

    # The chain on disk: the receipt says `chain_hash`; the entry must be
    # findable by it, otherwise the receipt is a UUID with a story attached.
    log = Path(os.environ["MESH_API_AUDIT_LOG"])
    out["chain_exists"] = log.exists()
    out["chain_text"] = log.read_text(encoding="utf-8") if log.exists() else ""

    from mesh_silos.compliance.signed_audit_log import SignedAuditLog, _iter_entries
    if out["chain_exists"]:
        ok, n = SignedAuditLog(log).verify()
        out["chain_verify"] = [ok, n]
        out["chain_entries"] = [list(pair) for pair in _iter_entries(out["chain_text"])]

    # 503 when the chain cannot be written. Repointing the log at a path that
    # is a *directory* makes the append fail with an OSError; the endpoint must
    # answer 503 rather than 201, and must not claim the decision was applied.
    blocked = root / "blocked-log.jsonl"
    blocked.mkdir()
    os.environ["MESH_API_AUDIT_LOG"] = str(blocked)
    r = c.post("/api/review", json=review, headers=reviewer)
    out["review_unwritable_status"] = r.status_code
    ctype = r.headers.get("content-type", "")
    out["review_unwritable_body"] = r.json() if ctype.startswith("application/json") else r.text
    os.environ["MESH_API_AUDIT_LOG"] = str(log)

    # -- /intake ---------------------------------------------------------
    payload = os.environ["PROBE_YAML"]
    intake_dir = Path(os.environ["MESH_INTAKE_DIR"])
    r = c.post("/api/intake/save", json={"framework_yaml": payload}, headers=steward)
    out["intake_status"] = r.status_code
    out["intake_body"] = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text
    out["intake_reviewer_status"] = c.post(
        "/api/intake/save", json={"framework_yaml": payload}, headers=reviewer).status_code
    stored = (intake_dir / "framework.yml")
    out["intake_bytes_on_disk"] = stored.read_bytes().decode("utf-8") if stored.exists() else None
    out["intake_dir"] = str(intake_dir)

    # A second save must *replace* the draft, not append to it.
    r2 = c.post("/api/intake/save", json={"framework_yaml": "version: 2\\n"}, headers=steward)
    out["intake_second_status"] = r2.status_code
    out["intake_after_second"] = stored.read_text(encoding="utf-8") if stored.exists() else None

    # Syntactically invalid YAML: what does the server do with it?
    r3 = c.post("/api/intake/save", json={"framework_yaml": "key: [unclosed\\n"}, headers=steward)
    out["intake_invalid_yaml_status"] = r3.status_code

    # A python-tag payload must be refused on the way in, not on the way out.
    r4 = c.post("/api/intake/save",
                json={"framework_yaml": "!!python/object/apply:os.system ['echo hi']"},
                headers=steward)
    out["intake_python_tag_status"] = r4.status_code

    # Non-ASCII: ``len(str)`` and ``len(bytes)`` differ, and only one of them
    # describes the file on disk.
    accented = "controller: Compa\\u00f1\\u00eda S.A.\\n"
    r5 = c.post("/api/intake/save", json={"framework_yaml": accented}, headers=steward)
    out["intake_accented_body"] = r5.json()
    out["intake_accented_payload"] = accented
    out["intake_accented_disk"] = stored.read_text(encoding="utf-8") if stored.exists() else None

    print("<<<JSON>>>" + json.dumps(out) + "<<<END>>>")
    """
)


@pytest.fixture(scope="module")
def wire(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("b15-contract")
    # Rule 4: no MESH_* leaks into the probe's suite-scoped environment.
    env = {k: v for k, v in os.environ.items() if not k.startswith("MESH_")}
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["MESH_CSRF_DISABLE"] = "1"
    env["MESH_AUTH_RATELIMIT_DISABLE"] = "1"
    env["MESH_API_SECRET"] = "b15-secret-not-for-production"
    env["MESH_DATA_ROOT"] = str(tmp / "data")
    env["MESH_DATA_ROOTS"] = str(tmp / "data")
    env["MESH_INTAKE_DIR"] = str(tmp / "intake")
    env["MESH_OUT_DIR"] = str(tmp / "out")
    env["MESH_API_AUDIT_LOG"] = str(tmp / "api-audit.jsonl")
    env["PROBE_DIR"] = str(tmp)
    env["PROBE_YAML"] = FRAMEWORK_YAML
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT], cwd=str(REPO), env=env,
        capture_output=True, text=True, timeout=600,
    )
    assert proc.returncode == 0, f"probe failed:\n{proc.stdout}\n{proc.stderr}"
    marker = proc.stdout.split("<<<JSON>>>", 1)
    assert len(marker) == 2, f"probe produced no payload:\n{proc.stdout}\n{proc.stderr}"
    return json.loads(marker[1].split("<<<END>>>", 1)[0])


class TestReviewContract:
    def test_it_answers_201_with_exactly_the_four_keys(self, wire):
        assert wire["review_status"] == 201, wire["review_body"]
        got = set(wire["review_body"])
        assert got == REVIEW_KEYS, (
            f"missing: {sorted(REVIEW_KEYS - got)}, extra: {sorted(got - REVIEW_KEYS)}. "
            "`frontend/lib/api.ts::submitReview` reads `ok`; the review page renders "
            "`decision`; `audit` is the receipt the UI shows as signed."
        )

    def test_the_reviewer_is_the_authenticated_subject(self, wire):
        assert wire["review_body"]["reviewer"] == "b15_reviewer", (
            "the chain of custody records who, not just that something happened: "
            "a receipt naming anyone else makes the decision unattributable"
        )
        assert wire["review_body"]["decision"] == "accept"

    def test_the_receipt_carries_the_six_fields_a_reader_needs(self, wire):
        receipt = wire["review_body"]["audit"]
        got = set(receipt)
        assert got == AUDIT_RECEIPT_KEYS, (
            f"missing: {sorted(AUDIT_RECEIPT_KEYS - got)}, "
            f"extra: {sorted(got - AUDIT_RECEIPT_KEYS)}"
        )
        assert receipt["durable"] is True, "the decision reached the signed chain"
        assert isinstance(receipt["chain_hash"], str) and len(receipt["chain_hash"]) == 64
        assert isinstance(receipt["anchored"], bool), (
            "a string here would be truthy and empty-string-falsy in different "
            "places; the field is a boolean by contract"
        )

    def test_the_chain_hash_in_the_receipt_resolves_to_the_entry_it_claims(self, wire):
        """A receipt nobody can look up is a receipt for nothing.

        The entry's chain hash is ``sha256(json_part + "\\n" + sig_hex)`` — the
        same recipe ``verify()`` walks. Recomputing the whole chain here is what
        makes the receipt checkable by a third party who was not in the
        process: they take the hash, find the entry, and read the decision out
        of the record rather than out of our word.
        """
        import hashlib

        receipt = wire["review_body"]["audit"]
        entries = wire["chain_entries"]
        assert entries, "the probe wrote to no chain, so nothing was proven"
        hashes = [
            hashlib.sha256((json_part + "\n" + sig_hex).encode("utf-8")).hexdigest()
            for json_part, sig_hex in entries
        ]
        assert receipt["chain_hash"] in hashes, (
            "the receipt's chain_hash is not the hash of any entry in the chain; "
            "an auditor cannot resolve the receipt to a record"
        )
        record = json.loads(entries[hashes.index(receipt["chain_hash"])][0])
        assert record["kind"] == "review.decision", record.get("kind")
        payload = record["payload"]
        assert payload["pair_key"] == "crm.dni<->erp.dni"
        assert payload["decision"] == "accept"
        assert payload["reviewer"] == "b15_reviewer", (
            "the chain of custody records who, not just that something happened: "
            "a record naming anyone else makes the decision unattributable"
        )

    def test_the_chain_verifies_after_the_api_wrote_to_it(self, wire):
        assert wire["chain_verify"] == [True, wire["chain_verify"][1]], (
            "the API's own append must leave a chain that verifies; a chain that "
            "cannot is a custody control failing on its own output"
        )
        assert wire["chain_verify"][1] >= 1

    def test_an_engineer_gets_403_and_writes_nothing(self, wire):
        """Separation of duties: whoever builds the pairs does not grade them."""
        assert wire["review_engineer_status"] == 403, wire["review_engineer_status"]

    def test_the_default_mode_answers_as_the_local_operator(self, wire):
        """`MESH_AUTH_MODE=system` is the documented default: no login.

        The API answers a credential-less request as the operating system's
        user with the steward role (``auth.py::system_principal``), which is
        how a single local operator runs the tool. Pinned so the behaviour is
        a decision, and so a later change to require a token cannot land
        silently.
        """
        assert wire["anonymous_in_system_mode"] == 201, (
            f"{wire['anonymous_in_system_mode']}: system mode stopped answering "
            "credential-less requests"
        )

    def test_local_mode_requires_a_token(self, wire):
        """The opt-in mode is the one that *has* separation of duties.

        Same request, same process, only ``MESH_AUTH_MODE`` changed — and in
        ``local`` mode it must be refused. If these two agreed, the mode flag
        would be decoration.
        """
        assert wire["anonymous_in_local_mode"] == 401, (
            f"{wire['anonymous_in_local_mode']}: local mode answered a "
            "credential-less request, so MESH_AUTH_MODE does not gate identity"
        )
        assert wire["local_mode_token_still_works"] == 201

    def test_a_pair_key_without_the_separator_is_422(self, wire):
        """`<->` is the only separator; a key without it cannot be resolved."""
        assert wire["review_no_separator"] == 422

    def test_a_decision_outside_the_three_is_422(self, wire):
        assert wire["review_bad_decision"] == 422

    def test_an_unwritable_chain_answers_503_and_not_2xx(self, wire):
        """The defect this replaced: a 201 for a decision in no one's custody."""
        assert wire["review_unwritable_status"] == 503, (
            f"{wire['review_unwritable_status']}: {wire['review_unwritable_body']}"
        )
        body = wire["review_unwritable_body"]
        if isinstance(body, dict):
            assert body.get("ok") is not True, (
                "a 503 body carrying ok=True is the mixed message the "
                "fail-closed path exists to avoid"
            )


class TestIntakeContract:
    def test_it_answers_200_with_exactly_the_four_keys(self, wire):
        assert wire["intake_status"] == 200, wire["intake_body"]
        got = set(wire["intake_body"])
        assert got == INTAKE_KEYS, (
            f"missing: {sorted(INTAKE_KEYS - got)}, extra: {sorted(got - INTAKE_KEYS)}"
        )

    def test_the_bytes_on_disk_are_the_bytes_submitted(self, wire):
        """`framework.yml` is rewritten in place; the draft must survive it."""
        assert wire["intake_bytes_on_disk"] is not None, (
            "the endpoint answered 200 and wrote no file"
        )
        # Read back *before* the second save — the fixture captured the file
        # after the first POST, so this is the submitted payload.
        assert wire["intake_bytes_on_disk"] == FRAMEWORK_YAML

    def test_the_returned_sha256_is_the_sha256_of_what_landed(self, wire):
        import hashlib

        body = wire["intake_body"]
        raw = FRAMEWORK_YAML.encode("utf-8")
        assert body["sha256"] == hashlib.sha256(raw).hexdigest(), (
            "the receipt's digest does not match the bytes the endpoint was given"
        )
        assert body["bytes"] == len(raw)

    def test_the_path_is_inside_the_configured_intake_directory(self, wire):
        body = wire["intake_body"]
        stored = Path(body["path"]).resolve()
        intake_dir = Path(wire["intake_dir"]).resolve()
        assert stored.parent == intake_dir, (stored, intake_dir)
        assert stored.name == "framework.yml"

    def test_a_second_save_replaces_the_draft(self, wire):
        """Replacing is the contract; appending would make the digest a lie."""
        assert wire["intake_second_status"] == 200
        assert wire["intake_after_second"] == "version: 2\n", (
            "the second save did not replace the file; the first draft is still "
            "there or the two were concatenated"
        )

    def test_the_receipt_describes_the_bytes_that_were_written(self, wire):
        """Every clause here failed before v0.8.68, in two different ways.

        1. The file was opened in text mode without ``newline=""``, so on
           Windows every ``\\n`` became ``\\r\\n`` *after* the digest was taken.
           An auditor recomputing ``sha256`` over ``framework.yml`` got a
           different answer from the one the API had returned, which makes the
           receipt useless for the one thing it exists for.
        2. ``bytes`` was ``len(str)`` — characters, not bytes — while the
           digest was over the UTF-8 encoding. For a draft containing "ñ" the
           two halves of the receipt described different files.

        The measurement is the file itself: the bytes on disk, digested, must
        equal what the endpoint reported.
        """
        import hashlib

        body = wire["intake_accented_body"]
        payload = wire["intake_accented_payload"]
        raw = payload.encode("utf-8")
        assert wire["intake_accented_disk"] == payload, (
            "the file on disk is not the text that was submitted — text-mode "
            "newline translation is rewriting it after the hash"
        )
        assert body["bytes"] == len(raw), (
            f"bytes={body['bytes']} but the payload is {len(raw)} bytes "
            f"({len(payload)} characters): the receipt counts characters"
        )
        assert body["sha256"] == hashlib.sha256(raw).hexdigest()
        assert body["sha256"] == hashlib.sha256(
            wire["intake_accented_disk"].encode("utf-8")
        ).hexdigest(), "the digest does not match the bytes an auditor would read"

    def test_a_reviewer_cannot_write_the_draft(self, wire):
        assert wire["intake_reviewer_status"] == 403

    def test_a_python_yaml_tag_is_refused(self, wire):
        """A blocklist is weak, but it is the control the endpoint documents."""
        assert wire["intake_python_tag_status"] == 422, wire["intake_python_tag_status"]

    def test_syntactically_invalid_yaml_is_accepted_and_stored(self, wire):
        """Measured, not endorsed: this endpoint does not parse YAML.

        It validates *shape* (length, UTF-8, the python-tag blocklist) and
        writes the text. A malformed draft is therefore persisted and the
        failure surfaces at whatever later parses it — which today is the
        intake page, not the server. Pinned here so the behaviour is a
        decision on the record rather than an accident, and so that the day
        somebody adds validation, this test fails and forces the change to be
        deliberate.
        """
        assert wire["intake_invalid_yaml_status"] == 200, (
            "server-side YAML validation was added — good, but the contract "
            "changed: update this test and the endpoint's docstring together"
        )
