"""The `/api/pairs` contract that `/review` and `/results` read, pinned (R4).

## Why this route, and why now

`docs/BACKEND_AUDIT.md` §A8-5 left this one `DECLARED` with a reason that was true
when it was written and stopped being true on 2026-10-21: *"the front band is
editing that page right now, so pinning the payload would produce a test that has
to be rewritten in the same week."* The front band closed (`4f3b161`). The reason
expired; the gap did not close by itself.

It is the read route that moved most in the sessions that preceded this one —
`matched` was added for `/results`, which reads it at four call sites — and it is
the only read route with no shape pin. A route whose payload is asserted nowhere
is a route whose payload is whatever the last edit made it.

## What is asserted, and why each assertion earns its place

1. **The key set, in both directions.** `frontend/lib/api.ts::PagedPairs` declares
   six keys; an undeclared seventh is drift waiting to become a defect, and a
   missing one is a broken screen. The item shape (`CandidatePair`) is pinned the
   same way one level down, because that is where a renamed field actually breaks
   the table.
2. **`total` counts after every filter, `matched` before pagination.** They are
   different sets and the UI shows both, one line apart. This route exists because
   the interface used to compute those numbers from the page it had already
   fetched and label them "on this page" while a badge showed the global total.
   Pinning the arithmetic is pinning the fix.
3. **`facets` do not narrow by `promotion` or `silo`.** A facet that collapses to
   zero the moment you select it tells you nothing about what is behind the
   filter, which is the only reason to render one. This is the rule the endpoint's
   own docstring states, and the one a well-meaning refactor breaks by "fixing"
   the counts to equal `total`.
4. **`limit` is capped and `offset` is clamped.** An unbounded `limit` is a
   one-request denial of service on a 3 000-table crosswalk.
5. **With no crosswalk, the envelope is empty and the status is 200.** Not an
   error, not a 404: "nothing has been woven yet" is a state of a healthy project,
   and the route that says so is the one `/review` opens on a fresh install.

## Why a subprocess, and never a hand-written `weave.json`

Same reason as `test_graph_contract.py`: importing the backend perturbs the
session-wide state singleton the rest of the suite shares. And the weave is a
**real** one, through the CLI, because a hand-written `weave.json` produced an
empty graph on a previous attempt `[M]` — an empty payload lets every key
assertion pass while proving nothing.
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

#: Keys `frontend/lib/api.ts::PagedPairs` declares. Literal on purpose: a test
#: that parses its expectation out of the file under test cannot notice that file
#: changing. When these diverge, the failure is the reminder to update both.
PAGED_KEYS = {"items", "total", "matched", "offset", "limit", "facets"}

FACET_KEYS = {"promotion", "silo"}

#: `frontend/lib/types.ts::CandidatePair`. `direction` and `direction_source` are
#: declared optional there — the first is `None` when never computed, the second
#: only appears once a direction exists — so they are allowed, never required.
ITEM_KEYS = {"left", "right", "promotion", "best_score", "evidence"}
ITEM_KEYS_OPTIONAL = {"direction", "direction_source"}

#: `frontend/lib/types.ts::ColumnRef`, as `to_dict()` writes it.
COLUMN_REF_KEYS = {"silo", "asset", "column", "schema", "catalog"}

#: The endpoint's own cap, from its docstring and its `min(limit, 1000)`.
LIMIT_CAP = 1000

_SCRIPT = textwrap.dedent(
    """
    import json, os, subprocess, sys
    from pathlib import Path

    root = Path(os.environ["PROBE_DIR"])
    data = root / "data"
    project = root / "project"
    data.mkdir(parents=True, exist_ok=True)
    project.mkdir(parents=True, exist_ok=True)

    if os.environ.get("PROBE_SKIP_WEAVE") != "1":
        # Two silos sharing a `dni` column and nothing else, so the crosswalk
        # holds at least two distinct promotions. A fixture where every pair
        # matches would let the facet assertions pass vacuously.
        dnis = [f"{i:08d}A" for i in range(1, 21)]
        (data / "clientes.csv").write_text(
            "dni,nombre\\n"
            + "\\n".join(f"{d},Cliente {i}" for i, d in enumerate(dnis, 1)) + "\\n",
            encoding="utf-8")
        (data / "crm.csv").write_text(
            "dni,segmento\\n"
            + "\\n".join(
                f"{d},{'premium' if i % 2 else 'basico'}"
                for i, d in enumerate(dnis, 1)) + "\\n",
            encoding="utf-8")

        cli_env = dict(os.environ)
        cli_env.update({"MESH_ALLOW_NETWORK": "1", "MESH_LLM_DISABLED": "1",
                        "MESH_DATA_ROOT": str(data), "MESH_DATA_ROOTS": str(data),
                        "PYTHONPATH": os.environ["PYTHONPATH"]})
        for name in ("clientes", "crm"):
            done = subprocess.run(
                [sys.executable, "-m", "mesh_silos", "silo", "add",
                 str(data / (name + ".csv")), "--name", name,
                 "--project", str(project)],
                env=cli_env, capture_output=True, text=True, timeout=300)
            assert done.returncode == 0, done.stdout + done.stderr
        done = subprocess.run(
            [sys.executable, "-m", "mesh_silos", "weave", "--project", str(project),
             "--out", str(project / "out" / "weave.json")],
            env=cli_env, capture_output=True, text=True, timeout=600)
        assert done.returncode == 0, done.stdout + done.stderr

    # Import the backend *after* the run exists: `hydrate_project_state()` runs at
    # import and reads `$MESH_PROJECT_ROOT`, which is what the launcher does.
    # Assigning the state by hand produced an empty payload on the first attempt.
    os.environ["MESH_PROJECT_ROOT"] = str(project)
    from fastapi.testclient import TestClient
    import mesh_silos.backend.app as app
    app.hydrate_project_state()

    c = TestClient(app.app, raise_server_exceptions=False)

    def get(**params):
        r = c.get("/api/pairs", params=params)
        return {"status": r.status_code, "body": r.json() if r.content else None}

    payloads = {
        "full": get(),
        "one_promotion": get(promotion="MATCH"),
        "one_silo": get(silo="clientes"),
        "searched": get(search="dni"),
        "paged": get(offset=1, limit=1),
        "capped": get(limit=99999),
        "negative_offset": get(offset=-5, limit=2),
    }

    print("<<<JSON>>>" + json.dumps(payloads) + "<<<END>>>")
    """
)


def _probe(env: dict, tmp: Path, skip_weave: bool) -> dict:
    env = dict(env)
    env["PROBE_DIR"] = str(tmp)
    env["MESH_PROJECT_ROOT"] = str(tmp)
    if skip_weave:
        env["PROBE_SKIP_WEAVE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT], cwd=str(REPO), env=env,
        capture_output=True, text=True, timeout=600,
    )
    assert proc.returncode == 0, f"probe failed:\n{proc.stdout}\n{proc.stderr}"
    return json.loads(proc.stdout.split("<<<JSON>>>", 1)[1].split("<<<END>>>", 1)[0])


def _base_env(tmp: Path) -> dict:
    env = dict(os.environ)
    env.pop("MESH_ALLOW_NETWORK", None)
    env.pop("MESH_EGRESS_ALLOW", None)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env["MESH_AUTH_MODE"] = "system"      # the subject is the payload, not the login
    env["MESH_LLM_DISABLED"] = "1"
    env["MESH_CSRF_DISABLE"] = "1"
    env["MESH_BOOTSTRAP_USER"] = ""
    env["MESH_BOOTSTRAP_PASSWORD"] = ""
    env["MESH_DATA_ROOT"] = str(tmp)
    env["MESH_DATA_ROOTS"] = str(tmp)
    env["MESH_OUT_DIR"] = str(tmp / "out")
    env["MESH_AUTH_DB"] = str(tmp / "auth.sqlite")
    env["MESH_API_AUDIT_LOG"] = str(tmp / ".silos" / "api-audit.jsonl")
    return env


@pytest.fixture(scope="module")
def pairs(tmp_path_factory) -> dict:
    """A real weave, served through the API in a fresh interpreter."""
    tmp = tmp_path_factory.mktemp("pairs-contract")
    return _probe(_base_env(tmp), tmp, skip_weave=False)


@pytest.fixture(scope="module")
def no_crosswalk(tmp_path_factory) -> dict:
    """The same server on a project that has never been woven."""
    tmp = tmp_path_factory.mktemp("pairs-contract-empty")
    return _probe(_base_env(tmp), tmp, skip_weave=True)


class TestTheKeySet:
    def test_the_top_level_keys_are_exactly_what_the_frontend_declares(self, pairs):
        for name, response in pairs.items():
            assert response["status"] == 200, (name, response["status"])
            got = set(response["body"])
            assert got == PAGED_KEYS, (
                f"{name}: {sorted(got)} != {sorted(PAGED_KEYS)}. A key the frontend "
                "reads and the server stopped sending is a broken screen; a key the "
                "server sends and nothing declares is drift waiting to be a defect. "
                "frontend/lib/api.ts::PagedPairs."
            )

    def test_the_facets_carry_exactly_the_two_groups(self, pairs):
        for name, response in pairs.items():
            assert set(response["body"]["facets"]) == FACET_KEYS, name

    def test_an_item_carries_the_fields_the_table_renders(self, pairs):
        items = pairs["full"]["body"]["items"]
        assert items, "the probe produced no pairs, so the item shape was not proven"
        for item in items:
            assert set(item) >= ITEM_KEYS, (sorted(set(item)), sorted(ITEM_KEYS))
            assert set(item) <= ITEM_KEYS | ITEM_KEYS_OPTIONAL, (
                sorted(set(item) - ITEM_KEYS - ITEM_KEYS_OPTIONAL),
                "an item key nothing declares: frontend/lib/types.ts::CandidatePair",
            )

    def test_every_column_reference_carries_the_qualified_identity(self, pairs):
        """`schema` and `catalog` are identity since v0.8.64, not decoration.

        `ventas.orders` and `staging.orders` are different tables; a `ColumnRef`
        without its schema is an identity that silently merges them.
        """
        for item in pairs["full"]["body"]["items"]:
            for side in ("left", "right"):
                assert set(item[side]) == COLUMN_REF_KEYS, (
                    side, sorted(set(item[side])), sorted(COLUMN_REF_KEYS)
                )


class TestTheCountsDescribeDifferentSets:
    def test_the_fixture_produces_a_crosswalk_worth_filtering(self, pairs):
        """Anti-vacuity: a one-pair, one-promotion crosswalk proves nothing.

        Every narrowing assertion below is of the form "this number went down".
        On a payload with one row and one promotion value they would all pass
        while comparing equal numbers, so the fixture's own shape is asserted
        first. Measured: 4 pairs, `{'MATCH': 1, 'NO': 3}`.
        """
        body = pairs["full"]["body"]
        assert body["total"] >= 2, f"only {body['total']} pair(s) came back"
        assert len(body["facets"]["promotion"]) >= 2, (
            f"only one promotion value in the crosswalk ({body['facets']['promotion']}); "
            "a promotion filter over a single value cannot prove it narrows"
        )

    def test_matched_equals_total_when_no_filter_is_applied(self, pairs):
        body = pairs["full"]["body"]
        assert body["matched"] == body["total"], (
            f"matched={body['matched']} total={body['total']} on an unfiltered "
            "request; with no `search` and no filter the two counts describe the "
            "same set, and a screen that shows both must not read as a contradiction"
        )

    def test_a_promotion_filter_narrows_total_and_leaves_matched_alone(self, pairs):
        full = pairs["full"]["body"]
        one = pairs["one_promotion"]["body"]
        assert one["total"] < full["total"], (
            f"promotion=MATCH returned every one of the {full['total']} pairs, so the "
            "filter was not applied and this test proves nothing"
        )
        assert one["matched"] == full["matched"], (
            "`matched` is the count *before* pagination and after `search` only, so "
            f"a promotion filter must not move it: {one['matched']} vs "
            f"{full['matched']}"
        )
        assert all(
            item["promotion"] == "MATCH" for item in one["items"]
        ), "the promotion filter returned a pair it was told to exclude"

    def test_a_silo_filter_narrows_total_and_keeps_the_pairs_that_touch_it(self, pairs):
        one = pairs["one_silo"]["body"]
        assert one["total"] < pairs["full"]["body"]["total"], (
            "silo=clientes returned every pair, so the filter was not applied"
        )
        for item in one["items"]:
            sides = {item["left"]["silo"], item["right"]["silo"]}
            assert "clientes" in sides, (
                f"a pair with neither side in the filtered silo: {sorted(sides)}"
            )

    def test_paging_moves_neither_total_nor_matched(self, pairs):
        full = pairs["full"]["body"]
        paged = pairs["paged"]["body"]
        assert paged["total"] == full["total"]
        assert paged["matched"] == full["matched"]
        assert len(paged["items"]) == 1, (
            f"limit=1 returned {len(paged['items'])} item(s)"
        )
        assert paged["offset"] == 1 and paged["limit"] == 1

    def test_search_narrows_matched_and_total_together(self, pairs):
        searched = pairs["searched"]["body"]
        full = pairs["full"]["body"]
        assert searched["matched"] < full["matched"], (
            "search=dni matched every pair in the fixture, so this proves nothing"
        )
        assert searched["total"] == searched["matched"], (
            "with `search` alone and no promotion/silo filter, total and matched "
            f"describe the same set: {searched['total']} vs {searched['matched']}"
        )


class TestTheFacetsDoNotNarrow:
    def test_selecting_a_promotion_does_not_collapse_the_promotion_facet(self, pairs):
        """The rule the endpoint's docstring states, and the one a refactor breaks.

        A facet that drops to zero the moment you select it cannot tell you what
        is available behind the filter, which is the only reason to render one.
        """
        full = pairs["full"]["body"]["facets"]["promotion"]
        one = pairs["one_promotion"]["body"]["facets"]["promotion"]
        assert one == full, (
            "selecting promotion=MATCH changed the promotion facet "
            f"{full} -> {one}. Facets are computed over the set narrowed by "
            "`search` only — not by `promotion`, not by `silo`."
        )

    def test_selecting_a_silo_does_not_collapse_the_silo_facet(self, pairs):
        full = pairs["full"]["body"]["facets"]["silo"]
        one = pairs["one_silo"]["body"]["facets"]["silo"]
        assert one == full, (
            f"selecting silo=clientes changed the silo facet {full} -> {one}"
        )

    def test_the_promotion_facet_counts_every_row_when_nothing_is_searched(self, pairs):
        body = pairs["full"]["body"]
        assert sum(body["facets"]["promotion"].values()) == body["matched"], (
            "the promotion facet is a partition of the search-narrowed set, so its "
            f"counts must sum to matched: {body['facets']['promotion']} vs "
            f"matched={body['matched']}"
        )

    def test_a_silo_appears_twice_for_a_pair_between_two_silos(self, pairs):
        """The silo facet counts *sides*, not pairs, and that is deliberate.

        It is what makes "show me everything touching clientes" answerable: a
        pair with clientes on one side and crm on the other contributes to both.
        """
        body = pairs["full"]["body"]
        silo_counts = body["facets"]["silo"]
        assert silo_counts, "no silo facet at all"
        assert sum(silo_counts.values()) >= body["matched"], (
            f"{silo_counts} sums to less than matched={body['matched']}, so a side "
            "of some pair was not counted"
        )


class TestTheLimits:
    def test_limit_is_capped_at_a_thousand(self, pairs):
        capped = pairs["capped"]["body"]
        assert capped["limit"] == LIMIT_CAP, (
            f"limit=99999 came back as {capped['limit']}; an unbounded limit is a "
            "one-request denial of service on a large crosswalk"
        )

    def test_a_negative_offset_is_clamped_to_zero(self, pairs):
        body = pairs["negative_offset"]["body"]
        assert body["offset"] == 0, (
            f"offset=-5 came back as {body['offset']}; a negative slice would "
            "silently return the tail of the list"
        )


class TestTheProjectWithNoCrosswalk:
    def test_it_is_an_empty_envelope_and_a_200(self, no_crosswalk):
        response = no_crosswalk["full"]
        assert response["status"] == 200, (
            f"{response['status']} on a project that has never been woven. Not an "
            "error and not a 404: this is the state `/review` opens on, and the "
            "screen draws it as an empty queue rather than as a failure."
        )
        body = response["body"]
        assert set(body) == PAGED_KEYS
        assert body["items"] == []
        assert body["total"] == 0 and body["matched"] == 0
        assert body["facets"] == {"promotion": {}, "silo": {}}
