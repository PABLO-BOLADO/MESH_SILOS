"""`/api/artifacts` must be able to say "not produced", not only "not there".

## The question a list cannot answer

The route listed what the project **produced**. A screen showing that list could
not distinguish two states that need different words: *this run had nothing of
this kind to write* and *nobody ever looked*. The front band asked for the
difference (BACK-B2 §1), and the only honest source of it is
:data:`mesh_silos.outputs.artefact_set.PRODUCED_BY_EVERY_PATH` — the module that
exists because `export` and `verify` drifted apart for three releases — minus
what is actually on disk.

So the body became an envelope: ``{"items", "produced_groups", "missing_groups"}``.
That is a breaking change to the response shape, and the break is the point: a
client reading the array fails on its first request instead of rendering
"nothing produced" over a panel that should have said "not produced by this
run".

## What was measured before the rule was chosen, and why it changed the rule

A group is reported as produced when it holds **at least one artefact**, not
when its directory exists. The naive rule (`Path.is_dir()`) is wrong here, and
the measurement is the reason:

* `write_translation_tables` calls ``mkdir(parents=True, exist_ok=True)``
  **before** it decides whether it has anything to write, so a run that samples
  no enum values leaves an **empty** ``translation_tables/`` behind `[M]`.
* No shipped entry point passes the ``fetch_values`` provider that populates it:
  the two `cli.py` call sites pass nothing, and the only caller in the tree is a
  unit test. A real `verify` run therefore says "10 artefact(s)" and leaves the
  directory empty `[M]`.

Under the directory rule, `missing_groups` would be `[]` on exactly the project
that has no translation tables to offer — decoration in the one case it exists
for. Under the rule asserted below, that project reports the group as missing,
which is true, and a run that really wrote translation tables reports nothing
missing, which is also true. `test_the_group_is_listed_as_missing_while_its_directory_exists`
is the assertion that pins the distinction: it checks the empty directory on
disk **and** the group in `missing_groups` in the same test, so a future edit
back to `is_dir()` cannot pass quietly.

## Why real runs, in their own interpreter

The `verify` output is produced by the real command, as a subprocess, because
the question is what the product actually writes. The HTTP side runs in a second
subprocess because importing the backend perturbs the session-wide state
singleton the rest of the suite shares (same reason as `test_route_health.py`).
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

#: Runs inside a fresh interpreter. Every scenario sets ``weave_json_path`` and
#: asks the route; the health report is asked in the same breath, because the
#: claim "the envelope did not change what the probe counts" has to be measured
#: on the same directory the route just served.
_SCRIPT = textwrap.dedent(
    """
    import json, os, shutil
    from pathlib import Path

    from fastapi.testclient import TestClient

    import mesh_silos.backend.app as app
    from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
    from mesh_silos.outputs.real_artefacts import write_translation_tables

    root = Path(os.environ["B2_DIR"])
    verify_out = Path(os.environ["B2_VERIFY_OUT"])

    def payload(out_dir):
        app._state.project.weave_json_path = out_dir / "weave.json" if out_dir else None
        body = client.get("/api/artifacts").json()
        health = {
            entry["path"]: entry
            for entry in client.get("/api/health/routes").json()["routes"]
        }["/api/artifacts"]
        return {"body": body, "health": health}

    client = TestClient(app.app, raise_server_exceptions=False)

    # 1. Before any run at all.
    no_run = payload(None)

    # 2. The output of a real `verify`, copied so the next scenario can add to
    #    it without touching the original.
    copied = root / "with_translation"
    shutil.copytree(verify_out, copied)

    no_enum = payload(verify_out)
    translation_dir_exists = (verify_out / "translation_tables").is_dir()
    translation_dir_files = sorted(
        p.name for p in (verify_out / "translation_tables").iterdir() if p.is_file()
    ) if translation_dir_exists else None

    # 3. The same run, with the translation writer given values — the only way
    #    the product populates that directory, and it is the shape
    #    `tests/unit/test_real_artefacts.py` uses.
    pair = CandidatePair(
        left=ColumnRef(silo="a", asset="t", column="segmento"),
        right=ColumnRef(silo="b", asset="t", column="segment"),
        evidence=(Evidence("identifier_worker_v1", 1.0, "match", EvidenceType.IDENTIFIER),),
    )
    written = write_translation_tables(
        [pair], copied, fetch_values=lambda *a, **k: iter(["v_0", "v_1"])
    )
    with_translation = payload(copied)

    # 4. A group whose directory exists and is empty, next to one that is not.
    hollow = root / "hollow"
    (hollow / "translation_tables").mkdir(parents=True)
    (hollow / "compliance").mkdir(parents=True)
    (hollow / "weave.json").write_text("{}", encoding="utf-8")
    (hollow / "translation_tables" / "x.csv").write_text("a\\n1\\n", encoding="utf-8")
    hollow_report = payload(hollow)

    print("<<<JSON>>>" + json.dumps({
        "no_run": no_run,
        "no_enum": no_enum,
        "with_translation": with_translation,
        "hollow": hollow_report,
        "translation_dir_exists": translation_dir_exists,
        "translation_dir_files": translation_dir_files,
        "written_translation_files": [Path(p).name for p in written],
    }) + "<<<END>>>")
    """
)


def _run(args: list[str], env: dict[str, str], timeout: float = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "mesh_silos", *args],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=timeout,
    )


@pytest.fixture(scope="module")
def report(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("b2-artifacts")
    verify_out = tmp / "verify"

    # The real command, so "a project that produced nothing here" is the
    # product's own behaviour and not a directory this test invented.
    base_env = dict(os.environ)
    base_env.pop("MESH_ALLOW_NETWORK", None)
    base_env.pop("MESH_EGRESS_ALLOW", None)
    base_env["PYTHONPATH"] = str(REPO) + os.pathsep + base_env.get("PYTHONPATH", "")
    base_env["MESH_LLM_DISABLED"] = "1"
    built = _run(["verify", "--out-dir", str(verify_out)], base_env)
    assert built.returncode == 0, f"`verify` failed:\n{built.stdout}\n{built.stderr}"

    env = dict(base_env)
    env["MESH_AUTH_MODE"] = "system"  # the subject is the envelope, not the login
    env["MESH_CSRF_DISABLE"] = "1"
    env["MESH_BOOTSTRAP_USER"] = ""
    env["MESH_BOOTSTRAP_PASSWORD"] = ""
    env["MESH_DATA_ROOT"] = str(tmp)
    env["MESH_DATA_ROOTS"] = str(tmp)
    env["MESH_PROJECT_ROOT"] = str(tmp)
    env["MESH_OUT_DIR"] = str(tmp / "out")
    env["MESH_AUTH_DB"] = str(tmp / "auth.sqlite")
    env["MESH_API_AUDIT_LOG"] = str(tmp / ".silos" / "api-audit.jsonl")
    env["B2_DIR"] = str(tmp)
    env["B2_VERIFY_OUT"] = str(verify_out)

    probe = subprocess.run(
        [sys.executable, "-c", _SCRIPT], cwd=str(REPO), env=env,
        capture_output=True, text=True, timeout=300,
    )
    assert probe.returncode == 0, f"probe failed:\n{probe.stdout}\n{probe.stderr}"
    return json.loads(probe.stdout.split("<<<JSON>>>", 1)[1].split("<<<END>>>", 1)[0])


def _groups() -> list[str]:
    from mesh_silos.outputs.artefact_set import PRODUCED_BY_EVERY_PATH

    return [entry[:-1] for entry in PRODUCED_BY_EVERY_PATH if entry.endswith("/")]


class TestTheEnvelopeShape:
    def test_the_body_is_an_object_with_three_keys(self, report):
        for scenario in ("no_run", "no_enum", "with_translation", "hollow"):
            body = report[scenario]["body"]
            assert isinstance(body, dict), (scenario, type(body).__name__, body)
            assert set(body) == {"items", "produced_groups", "missing_groups"}, (
                scenario, sorted(body)
            )

    def test_the_two_lists_partition_the_definition_of_the_set(self, report):
        """Union and disjointness, in every scenario — not just the happy one."""
        expected = _groups()
        for scenario in ("no_run", "no_enum", "with_translation", "hollow"):
            body = report[scenario]["body"]
            union = body["produced_groups"] + body["missing_groups"]
            assert set(union) == set(expected), (scenario, union, expected)
            assert len(union) == len(set(union)), (scenario, f"a group is in both: {union}")
            # Stable order: each list follows the order
            # `PRODUCED_BY_EVERY_PATH` states, so a client never has to sort to
            # compare two responses. Asserted per list, because the union is
            # not in module order — `produced` comes first by construction.
            for key in ("produced_groups", "missing_groups"):
                listed = body[key]
                assert listed == [g for g in expected if g in set(listed)], (
                    scenario, key, listed
                )

    def test_no_flat_file_is_ever_a_missing_group(self, report):
        """`weave.json` is a file, not a group; mixing them makes the field useless."""
        assert "weave.json" not in report["no_run"]["body"]["missing_groups"]
        for scenario in ("no_enum", "with_translation", "hollow"):
            body = report[scenario]["body"]
            for name in body["missing_groups"]:
                assert name in _groups(), (scenario, name)

    def test_before_any_run_every_group_is_missing_and_the_listing_is_empty(self, report):
        body = report["no_run"]["body"]
        assert body["items"] == []
        assert body["produced_groups"] == []
        assert body["missing_groups"] == _groups()


class TestAProjectWithNoEnumValues:
    def test_the_translation_group_is_listed_as_missing(self, report):
        body = report["no_enum"]["body"]
        assert body["missing_groups"] == ["translation_tables"], body["missing_groups"]
        assert body["produced_groups"] == ["compliance"], body["produced_groups"]

    def test_the_group_is_listed_as_missing_while_its_directory_exists(self, report):
        """The assertion that pins the content rule against the directory rule.

        `write_translation_tables` creates the directory unconditionally, and
        since BACK-B3 it also leaves a `README.txt` in it explaining what would
        populate it. So the directory holds **one file** and still has no table:

          * a `is_dir()` implementation would call the group produced;
          * a "holds any file" implementation would too, now that the
            explanation exists.

        Both halves are asserted together, which is why the explanation file had
        to be named in the product code (`GROUP_EXPLANATION_NAME`) rather than
        special-cased in this test.
        """
        assert report["translation_dir_exists"] is True
        assert report["translation_dir_files"] == ["README.txt"], report["translation_dir_files"]
        assert "translation_tables" in report["no_enum"]["body"]["missing_groups"]

    def test_the_items_are_what_the_listing_always_was(self, report):
        """The envelope must not have moved the entries under the front band."""
        items = report["no_enum"]["body"]["items"]
        names = {item["name"] for item in items}
        assert "weave.json" in names
        assert "id_crosswalk.csv" in names
        for item in items:
            assert set(item) >= {"name", "size"}
            assert isinstance(item["size"], int)
        # The group's **only** entry is the explanation, and an explanation is
        # not a delivery: that is why the group is missing.
        grouped = [item for item in items if item.get("group") == "translation_tables"]
        assert [item["name"] for item in grouped] == ["translation_tables/README.txt"], grouped


class TestAProjectThatProducedEveryGroup:
    def test_nothing_is_missing(self, report):
        body = report["with_translation"]["body"]
        assert report["written_translation_files"], "the writer produced no table"
        assert body["missing_groups"] == [], body["missing_groups"]

    def test_the_written_table_is_listed_under_its_group(self, report):
        body = report["with_translation"]["body"]
        assert body["produced_groups"] == ["translation_tables", "compliance"], (
            body["produced_groups"]
        )
        grouped = [item for item in body["items"] if item.get("group") == "translation_tables"]
        assert grouped, body["items"]
        for item in grouped:
            assert item["name"].startswith("translation_tables/")


class TestAHollowDirectoryIsNotADelivery:
    def test_only_the_group_with_an_artefact_is_produced(self, report):
        body = report["hollow"]["body"]
        assert body["produced_groups"] == ["translation_tables"], body["produced_groups"]
        assert body["missing_groups"] == ["compliance"], body["missing_groups"]


class TestTheRouteHealthProbeIsUnchanged:
    """The envelope is a new shape for the body, not a new count for the probe."""

    def test_the_probe_counts_exactly_the_items(self, report):
        for scenario in ("no_enum", "with_translation", "hollow"):
            entry = report[scenario]["health"]
            items = report[scenario]["body"]["items"]
            assert entry["ok"] is True, (scenario, entry)
            assert entry["detail"].startswith(f"{len(items)} file(s) in "), (
                scenario, entry, len(items)
            )

    def test_before_a_run_the_probe_still_says_so(self, report):
        entry = report["no_run"]["health"]
        assert entry["ok"] is False
        assert entry["detail"] == "no weave output directory yet"
