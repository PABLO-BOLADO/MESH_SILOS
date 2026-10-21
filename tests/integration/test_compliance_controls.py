"""`/api/compliance` says what its score is made of (BACK-B5, A8-1).

## The defect this pins

`_compliance_payload` computed seven booleans, summed them, and published the
sum as four readiness scores. Two of the seven were also published by name
(`sbom_present`, `chain_of_custody_present`); the other four — DPIA, DPA,
Annex IV, ENS readiness — were counted and then discarded.

Measured before the fix, in `tools/_audit_route_failures.py`'s `absent_out_dir`
scenario: deleting `out/` moved every score (rgpd `0.85 -> 0.57`, lopdgdd
`0.8245 -> 0.5529`) and **the key set was identical**. A reader could not tell

* "your posture is 57 %" — a real assessment, from
* "I could not read your artefacts, so I scored you as if none existed".

That is the class of defect the audit's plan calls a P1, and it is the same one
`_artifact_payload` fixed for `/api/artifacts` in BACK-B2: a number cannot say
what is not there.

## What each assertion earns

1. **The seven inputs are named.** Not "some metadata": the exact booleans the
   score was derived from, so a reader can recompute `0.5 + 0.07 * present`.
2. **The count agrees with them.** A `controls_present` that disagreed with
   `controls` would be a second source of truth for the same number — the
   failure mode `LOOSE_ENDS` already records once in this tree.
3. **A missing artefact is visible, and it is the *right* one.** The test deletes
   `compliance/DPIA.md` and asserts that exactly that control flips, which is
   what makes the field worth having.
4. **The score moves when the field does.** If the two could disagree, the
   published score would not be the thing the fields describe.

## Why a subprocess

Same as `test_graph_contract.py`: `_out_dir()` and `_install_root()` are resolved
from the environment, and several sibling modules reset the state singleton.
A throwaway process with its own `out/` is the only way to assert the payload
against a known directory.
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

#: The seven inputs the score is a function of. Literal on purpose: a test that
#: derived this set from the builder could not notice the builder dropping one.
CONTROLS = {
    "dpia",
    "dpa",
    "annex_iv",
    "ens_readiness",
    "signed_chain",
    "sbom",
    "chain_of_custody",
}

_SCRIPT = textwrap.dedent(
    """
    import json, os
    from pathlib import Path

    root = Path(os.environ["PROBE_DIR"])
    out = root / "out"
    (out / "compliance").mkdir(parents=True, exist_ok=True)
    for name in ("DPIA.md", "DPA.md", "annex_iv.md", "ens_readiness.md"):
        (out / "compliance" / name).write_text("# " + name + "\\n", encoding="utf-8")

    from fastapi.testclient import TestClient
    import mesh_silos.backend.app as app_mod

    store = app_mod._user_store
    try:
        store.create_user("b5_comp", "b5-comp-pw-0001", "steward")
    except Exception:
        pass

    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/api/auth/token",
               json={"username": "b5_comp", "password": "b5-comp-pw-0001"})
    assert r.status_code == 200, (r.status_code, r.text)
    h = {"Authorization": "Bearer " + r.json()["access_token"]}

    OUT = {}
    OUT["all_present"] = c.get("/api/compliance", headers=h).json()

    # Remove exactly one compliance document and ask again.
    (out / "compliance" / "DPIA.md").unlink()
    OUT["no_dpia"] = c.get("/api/compliance", headers=h).json()

    # Remove the whole directory: the failure the audit found.
    import shutil
    shutil.rmtree(out)
    OUT["no_out_dir"] = c.get("/api/compliance", headers=h).json()

    print("<<<JSON>>>" + json.dumps(OUT) + "<<<END>>>")
    """
)


@pytest.fixture(scope="module")
def payloads(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("b5-compliance")
    env = {k: v for k, v in os.environ.items() if not k.startswith("MESH_")}
    env.update({
        "PYTHONPATH": str(REPO) + os.pathsep + env.get("PYTHONPATH", ""),
        "MESH_AUTH_MODE": "local",
        "MESH_AUTH_RATELIMIT_DISABLE": "1",
        "MESH_CSRF_DISABLE": "1",
        "MESH_API_SECRET": "b5-compliance-secret-not-for-production",
        "MESH_DATA_ROOT": str(tmp / "data"),
        "MESH_DATA_ROOTS": str(tmp / "data"),
        "MESH_OUT_DIR": str(tmp / "out"),
        "MESH_INTAKE_DIR": str(tmp / "intake"),
        "MESH_AUTH_DB": str(tmp / "auth.sqlite"),
        "MESH_API_AUDIT_LOG": str(tmp / ".silos" / "api-audit.jsonl"),
        "MESH_BOOTSTRAP_USER": "",
        "MESH_BOOTSTRAP_PASSWORD": "",
        "PROBE_DIR": str(tmp),
    })
    (tmp / "data").mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT], cwd=str(REPO), env=env,
        capture_output=True, text=True, timeout=600,
    )
    assert proc.returncode == 0, f"probe failed:\n{proc.stdout}\n{proc.stderr}"
    marker = proc.stdout.split("<<<JSON>>>", 1)
    assert len(marker) == 2, f"probe produced no payload:\n{proc.stdout}\n{proc.stderr}"
    return json.loads(marker[1].split("<<<END>>>", 1)[0])


class TestTheScoreIsAuditable:
    def test_the_seven_inputs_are_named(self, payloads):
        body = payloads["all_present"]
        assert "controls" in body, (
            "/api/compliance no longer carries `controls`. The four document "
            "booleans (DPIA, DPA, Annex IV, ENS) are computed, summed into the "
            "score and discarded, so the number cannot be audited."
        )
        assert set(body["controls"]) == CONTROLS, (
            sorted(set(body["controls"]) ^ CONTROLS)
        )

    def test_the_count_agrees_with_the_booleans(self, payloads):
        for scenario in ("all_present", "no_dpia", "no_out_dir"):
            body = payloads[scenario]
            named = sum(1 for value in body["controls"].values() if value)
            assert body["controls_present"] == named, (
                f"{scenario}: controls_present={body['controls_present']} but "
                f"{named} of the named controls are true — two sources of truth "
                "for one number"
            )
            assert body["controls_total"] == len(CONTROLS)

    def test_the_score_is_the_function_of_the_count_it_publishes(self, payloads):
        """``0.5 + 0.07 * present``, capped, to the published rounding.

        The formula is in the source; asserting it here is what stops the payload
        describing a derivation it no longer performs.
        """
        body = payloads["all_present"]
        base = 0.5 + 0.07 * body["controls_present"]
        assert body["rgpd_score"] == pytest.approx(min(base, 0.99), abs=1e-9)
        assert body["ens_media_score"] == pytest.approx(min(base * 0.88, 0.99), abs=1e-9)

    def test_a_missing_document_flips_exactly_that_control(self, payloads):
        before = payloads["all_present"]["controls"]
        after = payloads["no_dpia"]["controls"]
        assert before["dpia"] is True
        assert after["dpia"] is False, "deleting DPIA.md did not flip its control"
        changed = {k for k in CONTROLS if before[k] != after[k]}
        assert changed == {"dpia"}, f"deleting DPIA.md also changed {changed - {'dpia'}}"
        assert payloads["no_dpia"]["rgpd_score"] < payloads["all_present"]["rgpd_score"]

    def test_losing_the_whole_directory_is_visible(self, payloads):
        """The finding, as an assertion.

        Before the fix these two answers had the same key set, so the only
        difference between "four documents missing" and "the directory is gone"
        was the size of a number nobody could decompose.
        """
        body = payloads["no_out_dir"]
        assert body["out_dir_present"] is False, (
            "/api/compliance cannot say the out/ directory is absent, so a "
            "collapsed score is indistinguishable from a low one"
        )
        assert body["controls"]["dpia"] is False
        assert body["controls"]["dpa"] is False
        assert body["controls"]["annex_iv"] is False
        assert body["controls"]["ens_readiness"] is False
        assert body["controls_present"] < payloads["all_present"]["controls_present"]
