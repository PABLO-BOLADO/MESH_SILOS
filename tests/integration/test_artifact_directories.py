"""The artefact API must serve what the product writes.

## The defect this pins

`mesh_silos/outputs/real_artefacts.py::write_translation_tables` writes
`out/translation_tables/{concept}.csv`, and `write_compliance_documents` writes
`out/compliance/{DPIA,DPA}.md`. Both are **directories**.

`GET /api/artifacts` walked `out_dir.iterdir()` and kept only `f.is_file()`, so
those two directories never appeared. `GET /api/artifacts/{name}` declared a
single path segment, so a name containing `/` never reached the handler at all —
the request 404'd at the router, one layer before any check of ours could say
why. Measured on a project with `out/translation_tables/dni.csv` on disk:

    GET /api/artifacts              -> 200  names: ['id_crosswalk.csv', 'weave.json']
    GET /api/artifacts/translation_tables/dni.csv -> 404

So the product wrote translation tables and its own API could neither list nor
serve them. The writer and the reader disagreed about the shape of the produced
set and nothing compared the two — the same *class* of defect as
`docs/ARCHITECTURE.md` §8.15, where `export` and `verify` wrote different sets
for three releases because no test compared them.

## Both directions, or the guard can loosen unseen

The dangerous half is not the listing; it is that widening a path parameter
from `{name}` to `{name:path}` is how a traversal block becomes a traversal
hole. So every refusal is asserted as well as every permission, and one
invariant ties the two ends together: **every name the listing returns must be
downloadable**. That is the check that would have caught the original defect,
and the one that catches the next one — a listing that offers a name the server
will not serve is the same bug wearing different clothes.

Run in its own interpreter, following `test_route_health.py`: importing the
backend here would perturb the session-wide state singleton the rest of the
suite shares, and this module has to set `MESH_PROJECT_ROOT`-style paths of its
own.

## The envelope, and why this file asserts two lists now

`GET /api/artifacts` no longer returns a bare array: it returns
`{"items", "produced_groups", "missing_groups"}` (BACK-B2). The listing is what
this module was written for and `items` is unchanged; the two group lists are
asserted here because **this** probe is the one run that produces both group
directories with files in them, which is the only place where "nothing is
missing" means anything. The empty-directory case — the one that decides whether
`missing_groups` is a field or decoration — lives in
`test_artifact_missing_groups.py`, next to the real runs that expose it.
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

#: What the probe writes into its throwaway `out/`, and the status each name is
#: expected to earn. Kept as data so a reader can see the whole contract at once
#: instead of reconstructing it from a dozen assertions.
_SCRIPT = textwrap.dedent(
    """
    import json, os, sys
    from pathlib import Path
    from fastapi.testclient import TestClient
    import mesh_silos.backend.app as app

    root = Path(os.environ["PROBE_DIR"])
    out = root / "out"
    (out / "translation_tables").mkdir(parents=True)
    (out / "compliance").mkdir(parents=True)
    (out / "deeper" / "two" / "levels").mkdir(parents=True)
    (out / "weave.json").write_text('{"pairs": []}', encoding="utf-8")
    (out / "id_crosswalk.csv").write_text("a,b\\n", encoding="utf-8")
    (out / "translation_tables" / "dni.csv").write_text("codigo,valor\\n1,uno\\n", encoding="utf-8")
    (out / "translation_tables" / "seguro.csv").write_text("codigo,valor\\nA,alfa\\n", encoding="utf-8")
    (out / "compliance" / "DPIA.md").write_text("# DPIA\\n", encoding="utf-8")
    (out / "deeper" / "two" / "levels" / "deep.csv").write_text("x\\n", encoding="utf-8")

    app._state.project.weave_json_path = out / "weave.json"
    client = TestClient(app.app)

    listing = client.get("/api/artifacts")
    spec = client.get("/api/openapi.json").json()

    probes = {
        "id_crosswalk.csv": "flat, unchanged",
        "translation_tables/dni.csv": "one level, raw slash",
        "translation_tables%2Fdni.csv": "one level, what encodeURIComponent sends",
        "compliance/DPIA.md": "the other produced directory",
        "..%2Fweave.json": "traversal, encoded so it reaches the handler",
        "/etc/passwd": "absolute",
        "C:/Windows/System32/x": "drive letter",
        "out\\\\weave.json": "backslash",
        "deeper/two/levels/deep.csv": "two levels under out/",
        "translation_tables": "a directory, not a file",
        "nope/missing.csv": "legitimate shape, absent file",
    }
    statuses = {name: client.get("/api/artifacts/" + name).status_code for name in probes}

    dispositions = {name: client.get("/api/artifacts/" + name).headers.get("content-disposition", "")
                    for name in ("translation_tables/dni.csv", "id_crosswalk.csv")}

    # Every listed name, fetched. This is the invariant the module docstring
    # describes: a listing that offers what it will not serve is the defect.
    body = listing.json()
    listed = [item["name"] for item in body["items"]]
    listed_statuses = {name: client.get("/api/artifacts/" + name).status_code for name in listed}

    sys.stdout.write("<<<JSON>>>" + json.dumps({
        "listing_status": listing.status_code,
        "listing": body["items"],
        # The envelope's other two keys, kept apart from the entries so the
        # assertions below can name them: every directory artefact this probe
        # writes is a produced group, so `missing_groups` must be empty here.
        "produced_groups": body["produced_groups"],
        "missing_groups": body["missing_groups"],
        "listed_statuses": listed_statuses,
        "statuses": statuses,
        "dispositions": dispositions,
        "on_disk_sizes": {
            rel: (out / rel).stat().st_size
            for rel in ("weave.json", "id_crosswalk.csv", "translation_tables/dni.csv")
        },
        "openapi_artifact_paths": sorted(p for p in spec["paths"] if "artifact" in p),
        "openapi_params": spec["paths"].get("/api/artifacts/{name}", {}),
    }) + "<<<END>>>")
    """
)


@pytest.fixture(scope="module")
def probe(tmp_path_factory) -> dict:
    tmp = tmp_path_factory.mktemp("artifact-dirs")
    env = dict(os.environ)
    env.pop("MESH_ALLOW_NETWORK", None)
    env.pop("MESH_EGRESS_ALLOW", None)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["MESH_AUTH_MODE"] = "system"  # the subject is the path guard, not the login
    env["MESH_LLM_DISABLED"] = "1"
    env["MESH_CSRF_DISABLE"] = "1"
    env["MESH_BOOTSTRAP_USER"] = ""
    env["MESH_BOOTSTRAP_PASSWORD"] = ""
    env["MESH_DATA_ROOT"] = str(tmp)
    env["MESH_DATA_ROOTS"] = str(tmp)
    env["MESH_OUT_DIR"] = str(tmp / "out")
    env["MESH_AUTH_DB"] = str(tmp / "auth.sqlite")
    env["MESH_API_AUDIT_LOG"] = str(tmp / ".silos" / "api-audit.jsonl")
    env["PROBE_DIR"] = str(tmp)
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT], cwd=str(REPO), env=env,
        capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, f"probe failed:\n{proc.stdout}\n{proc.stderr}"
    return json.loads(proc.stdout.split("<<<JSON>>>", 1)[1].split("<<<END>>>", 1)[0])


def _by_name(probe: dict) -> dict:
    return {item["name"]: item for item in probe["listing"]}


class TestTheListingCoversTheProducedDirectories:
    def test_the_two_directory_artefacts_are_listed(self, probe):
        """The defect, stated as the thing that must now be true."""
        names = _by_name(probe)
        assert "translation_tables/dni.csv" in names, names
        assert "translation_tables/seguro.csv" in names, names
        assert "compliance/DPIA.md" in names, names

    def test_each_grouped_entry_names_its_group(self, probe):
        names = _by_name(probe)
        assert names["translation_tables/dni.csv"]["group"] == "translation_tables"
        assert names["compliance/DPIA.md"]["group"] == "compliance"

    def test_the_flat_array_keeps_its_shape_and_its_entries(self, probe):
        """What the front band consumes must not have moved under it."""
        for item in probe["listing"]:
            assert set(item) >= {"name", "size"}, item
            assert isinstance(item["name"], str) and item["name"]
            assert isinstance(item["size"], int)
        names = _by_name(probe)
        # Compared against the file on disk, not against a literal length: the
        # point is that the listing reports the true size, and a literal would
        # only re-encode whatever this test author believed text mode does.
        for rel, size in probe["on_disk_sizes"].items():
            assert names[rel]["size"] == size, (rel, names[rel], size)
        # An entry that was already a plain file carries no group key.
        assert "group" not in names["id_crosswalk.csv"]
        assert "group" not in names["weave.json"]

    def test_the_groups_come_from_the_one_definition_of_the_set(self, probe):
        """Not a second literal list — the module that exists for that reason."""
        from mesh_silos.outputs.artefact_set import PRODUCED_BY_EVERY_PATH

        expected = {e[:-1] for e in PRODUCED_BY_EVERY_PATH if e.endswith("/")}
        got = {item["group"] for item in probe["listing"] if "group" in item}
        assert got == expected, (got, expected)

    def test_a_file_no_group_owns_is_not_invented(self, probe):
        """`out/deeper/...` is not part of the produced set, so it is not offered."""
        assert "deeper/two/levels/deep.csv" not in _by_name(probe)


class TestTheEnvelopeReportsTheGroups:
    """The two group lists, on a run that produced both directories.

    Kept here rather than in the envelope's own module because this probe is
    the one that writes **both** group directories with files in them: the
    answer "nothing is missing" is only meaningful next to a run that really
    produced everything.
    """

    def test_a_run_that_produced_every_group_misses_nothing(self, probe):
        assert probe["missing_groups"] == [], probe["missing_groups"]

    def test_the_produced_groups_are_the_two_that_exist(self, probe):
        # Ordered as `PRODUCED_BY_EVERY_PATH` states them, not alphabetically:
        # the order is part of what a client can rely on.
        assert probe["produced_groups"] == ["translation_tables", "compliance"], (
            probe["produced_groups"]
        )

    def test_the_two_lists_partition_the_definition_of_the_set(self, probe):
        """Union and disjointness, against the module — not against a literal."""
        from mesh_silos.outputs.artefact_set import PRODUCED_BY_EVERY_PATH

        expected = [e[:-1] for e in PRODUCED_BY_EVERY_PATH if e.endswith("/")]
        union = probe["produced_groups"] + probe["missing_groups"]
        assert set(union) == set(expected), (union, expected)
        assert len(union) == len(set(union)), f"a group is in both lists: {union}"
        assert sorted(union) == sorted(expected), (union, expected)


class TestEveryListedNameIsServable:
    def test_the_invariant_that_ties_the_two_ends(self, probe):
        """A listing that offers what it will not serve is the original defect."""
        bad = {n: s for n, s in probe["listed_statuses"].items() if s != 200}
        assert bad == {}, f"listed but not downloadable: {bad}"

    def test_the_invariant_is_not_vacuous(self, probe):
        """It would pass trivially on an empty listing, so say what it covered."""
        assert len(probe["listed_statuses"]) >= 5, probe["listed_statuses"]


class TestTheDownloadServesWhatItLists:
    @pytest.mark.parametrize(
        "name",
        [
            "id_crosswalk.csv",
            "translation_tables/dni.csv",
            "translation_tables%2Fdni.csv",
            "compliance/DPIA.md",
        ],
    )
    def test_permitted_names_are_served(self, probe, name):
        assert probe["statuses"][name] == 200, (name, probe["statuses"])

    def test_the_encoded_form_is_served_too(self, probe):
        """`lib/api.ts` sends `encodeURIComponent(name)`; if that did not route,
        the fix would be invisible to the client that asked for it."""
        assert probe["statuses"]["translation_tables%2Fdni.csv"] == 200

    def test_a_nested_download_is_named_as_a_file_not_a_path(self, probe):
        """`Content-Disposition` with a slash in it saves a path, not a file."""
        assert 'filename="dni.csv"' in probe["dispositions"]["translation_tables/dni.csv"], (
            probe["dispositions"]
        )
        assert 'filename="id_crosswalk.csv"' in probe["dispositions"]["id_crosswalk.csv"]


class TestTheGuardStillRefuses:
    """The half that loosens silently if only the happy path is tested."""

    @pytest.mark.parametrize(
        "name",
        [
            "..%2Fweave.json",
            "/etc/passwd",
            "C:/Windows/System32/x",
            "out\\weave.json",
            "deeper/two/levels/deep.csv",
        ],
    )
    def test_forbidden_names_are_refused(self, probe, name):
        status = probe["statuses"][name]
        assert status in (400, 404), (name, status)
        assert status != 200, f"{name} was served"

    def test_two_levels_under_out_are_refused_by_shape(self, probe):
        """Not merely absent: the depth bound is what refuses it."""
        assert probe["statuses"]["deeper/two/levels/deep.csv"] == 400

    def test_a_directory_is_not_a_file(self, probe):
        assert probe["statuses"]["translation_tables"] == 404

    def test_an_absent_file_of_a_permitted_shape_is_404_not_400(self, probe):
        """Absent and forbidden are different answers; collapsing them hides
        which one happened."""
        assert probe["statuses"]["nope/missing.csv"] == 404


class TestTheGuardDirectly:
    """The name as the handler sees it, with URL normalisation out of the way.

    `GET /api/artifacts/../weave.json` never reaches the handler — the client
    and the server both normalise `..` out of a URL path first — so the HTTP
    status alone cannot show whether the guard would have refused it. It has to
    be called with the literal string.
    """

    @pytest.mark.parametrize("bad", ["", ".", "..", "a/..", "/etc/passwd", "C:/x", "x\\y", "a/b/c.csv"])
    def test_refused(self, tmp_path_factory, bad, monkeypatch):
        import mesh_silos.backend.app as app

        root = tmp_path_factory.mktemp("guard")
        out = root / "out"
        (out / "translation_tables").mkdir(parents=True)
        (out / "weave.json").write_text("{}", encoding="utf-8")
        (out / "translation_tables" / "dni.csv").write_text("a\n", encoding="utf-8")
        monkeypatch.setattr(app._state.project, "weave_json_path", out / "weave.json")

        with pytest.raises(app.MeshSilosError) as ctx:
            app._safe_artifact_path(bad)
        assert ctx.value.http_status == 400, (bad, ctx.value.http_status)

    def test_allowed_at_exactly_one_level(self, tmp_path_factory, monkeypatch):
        import mesh_silos.backend.app as app

        root = tmp_path_factory.mktemp("guard-ok")
        out = root / "out"
        (out / "translation_tables").mkdir(parents=True)
        (out / "weave.json").write_text("{}", encoding="utf-8")
        (out / "translation_tables" / "dni.csv").write_text("a\n", encoding="utf-8")
        monkeypatch.setattr(app._state.project, "weave_json_path", out / "weave.json")

        assert app._safe_artifact_path("translation_tables/dni.csv").name == "dni.csv"
        assert app._safe_artifact_path("weave.json").name == "weave.json"

    def test_the_depth_bound_is_one(self):
        import mesh_silos.backend.app as app

        assert app._ARTIFACT_MAX_DEPTH == 1


class TestNoClientBreaks:
    def test_the_openapi_path_template_is_unchanged(self, probe):
        """`{name:path}` is an implementation detail; the published template is
        not, and a client that generated from the schema must see no change."""
        assert probe["openapi_artifact_paths"] == ["/api/artifacts", "/api/artifacts/{name}"], (
            probe["openapi_artifact_paths"]
        )

    def test_the_path_parameter_is_still_a_single_named_parameter(self, probe):
        operation = probe["openapi_params"]["get"]
        params = [p for p in operation["parameters"] if p["in"] == "path"]
        assert [p["name"] for p in params] == ["name"], params
