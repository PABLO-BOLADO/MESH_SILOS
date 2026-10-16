"""The B0 hydration helpers in ``mesh_silos/backend/state.py``.

``load_project_registry`` reads a CLI's ``mesh_silos.json``; ``absorb_registry``
is idempotent by name; ``adopt_weave`` fills the served-crosswalk slots only when
they are empty, so a served run always wins. These are the pure pieces behind the
CLI<->server link; the end-to-end proof lives in
``tests/integration/test_state_registry_link.py`` and this is the unit-level
companion, including the malformed-input branches the happy path never reaches.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mesh_silos.backend.state import StateManager, load_project_registry


class TestLoadProjectRegistry:
    def test_reads_name_uri_and_assets(self, tmp_path: Path):
        cfg = tmp_path / "mesh_silos.json"
        cfg.write_text(
            json.dumps({
                "silos": [
                    {"name": "bank", "uri": "csv:bank.csv",
                     "assets": [{"name": "bank", "columns": ["dni"]}]},
                    {"name": "crm", "uri": "csv:crm.csv"},
                ]
            }),
            encoding="utf-8",
        )
        silos = load_project_registry(cfg)
        assert [s["name"] for s in silos] == ["bank", "crm"]
        assert silos[0]["assets"] == [{"name": "bank", "columns": ["dni"]}]
        # An asset-less row gets an empty list, never None: the shape must match
        # register_silo's.
        assert silos[1]["assets"] == []

    def test_a_non_dict_payload_returns_nothing(self, tmp_path: Path):
        cfg = tmp_path / "mesh_silos.json"
        cfg.write_text("[1, 2, 3]", encoding="utf-8")
        assert load_project_registry(cfg) == []

    def test_a_missing_or_non_list_silos_key_returns_nothing(self, tmp_path: Path):
        cfg = tmp_path / "mesh_silos.json"
        cfg.write_text(json.dumps({"silos": {"bank": "csv:x.csv"}}), encoding="utf-8")
        assert load_project_registry(cfg) == []

    def test_rows_without_a_name_or_uri_are_dropped(self, tmp_path: Path):
        cfg = tmp_path / "mesh_silos.json"
        cfg.write_text(
            json.dumps({"silos": [
                {"name": "ok", "uri": "csv:ok.csv"},
                {"name": "no-uri"},
                {"uri": "csv:no-name.csv"},
                "not even a dict",
                {"name": "", "uri": "csv:empty-name.csv"},
            ]}),
            encoding="utf-8",
        )
        silos = load_project_registry(cfg)
        assert [s["name"] for s in silos] == ["ok"]

    def test_malformed_json_raises(self, tmp_path: Path):
        cfg = tmp_path / "mesh_silos.json"
        cfg.write_text("{ not json", encoding="utf-8")
        with pytest.raises(ValueError):
            load_project_registry(cfg)

    def test_a_missing_file_raises(self, tmp_path: Path):
        with pytest.raises(OSError):
            load_project_registry(tmp_path / "nope.json")


class TestAbsorbRegistry:
    def test_adds_new_silos_and_reports_the_count(self):
        state = StateManager()
        added = state.absorb_registry([
            {"name": "bank", "uri": "csv:bank.csv", "assets": []},
            {"name": "crm", "uri": "csv:crm.csv", "assets": []},
        ])
        assert added == 2
        assert {s["name"] for s in state.project.silos} == {"bank", "crm"}

    def test_is_idempotent_by_name(self):
        state = StateManager()
        silos = [{"name": "bank", "uri": "csv:bank.csv", "assets": []}]
        assert state.absorb_registry(silos) == 1
        assert state.absorb_registry(silos) == 0
        assert len(state.project.silos) == 1

    def test_does_not_overwrite_a_silo_the_api_already_registered(self):
        state = StateManager()
        state.project.register_silo("csv:api.csv", "bank", [])
        added = state.absorb_registry([{"name": "bank", "uri": "csv:disk.csv", "assets": []}])
        assert added == 0
        assert state.project.silos[0]["uri"] == "csv:api.csv"

    def test_rows_without_a_name_are_skipped(self):
        state = StateManager()
        added = state.absorb_registry([{"uri": "csv:x.csv"}, {"name": "", "uri": "csv:y.csv"}])
        assert added == 0
        assert state.project.silos == []


class TestAdoptWeave:
    def test_adopts_when_the_slots_are_empty(self, tmp_path: Path):
        state = StateManager()
        weave = tmp_path / "weave.json"
        assert state.adopt_weave(weave) is True
        assert state.project.weave_json_path == weave
        assert state.project.candidates_json_path == weave

    def test_a_served_run_wins(self, tmp_path: Path):
        """Once a run is served, hydration never overwrites it."""
        state = StateManager()
        served = tmp_path / "job-abc" / "candidates.json"
        state.project.candidates_json_path = served
        assert state.adopt_weave(tmp_path / "weave.json") is False
        assert state.project.candidates_json_path == served
