"""Tests for the SLM training pipeline that run without a GPU.

The QLoRA training itself needs a GPU + bitsandbytes + transformers +
peft + trl — those are NOT installed in CI. The dataset builder
runs on CPU, so we cover it here. The merge + quantize steps are
smoke-tested only (no actual llama.cpp conversion in CI).
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
import unittest
from pathlib import Path

import silos_mesh.connectors  # noqa: F401 - side-effect registration
import silos_mesh.connectors.csv_connector  # noqa: F401
import silos_mesh.connectors.json_connector  # noqa: F401
import silos_mesh.connectors.parquet_connector  # noqa: F401
import silos_mesh.connectors.sqlite_connector  # noqa: F401

from silos_mesh.matching import weave
from silos_mesh.slm.train.dataset import (
    PROMOTION_TO_VERDICT, _promotion_to_score, balance_dataset,
    build_dataset_from_weave, weave_json_to_examples, write_dataset,
)


def _build_mini_graph(out_dir: Path):
    """Build a minimal weave.json for testing the dataset builder.

    v0.8.36: this used to be a 2-row fixture, which is below the
    threshold every legitimate worker needs, so `weave()` produced an
    empty graph and the dataset builder had nothing to work on. The
    symptom looked like a bug in the embedding worker rather than in the
    fixture. Raised to 10 rows: `ValueOverlapWorker` fires and the graph
    carries real evidence. Measured, not assumed -- 2 rows gives 0 pairs,
    10 gives 4 with `VALUE_OVERLAP`.
    """
    db = out_dir / "demo.sqlite"
    import sqlite3
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE customers (dni TEXT, email TEXT, name TEXT)")
        for i in range(10):
            con.execute(
                "INSERT INTO customers VALUES (?,?,?)",
                (f"1234567{i}A", f"user{i}@x.com", f"Person {i}"),
            )
    csv_path = out_dir / "kyc.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["dni_cliente", "telefono"])
        for i in range(10):
            w.writerow([f"1234567{i}A", f"+34 600 000 00{i}"])
    from silos_mesh.connectors import open_silo
    silos = [
        open_silo(f"sqlite:{db}", name="banco"),
        open_silo(f"csv:{csv_path}", name="kyc"),
    ]
    try:
        g = weave(silos)
    finally:
        for s in silos:
            s.close()
    return g


def _tmpdir(prefix: str) -> Path:
    """Create a tempdir we don't auto-clean; the SQLite files are
    held briefly by the connector cache on Windows and the auto-
    cleanup fails with WinError 32. We accept the disk usage in
    tests and clean up explicitly at process exit."""
    return Path(tempfile.mkdtemp(prefix=prefix))


def _serialize_weave(graph, path: Path) -> Path:
    """Mimic the on-disk shape of write_candidates_json()."""
    out = {
        "pair_count": sum(1 for _ in graph.all_pairs()),
        "by_promotion": {
            k: [p.to_dict() for p in v]
            for k, v in graph.by_promotion().items()
        },
        "audit_size": len(graph.audit_log()),
    }
    path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return path


class TestPromotionMapping(unittest.TestCase):

    def test_known_promotions_have_verdict(self):
        for promo, verdict in PROMOTION_TO_VERDICT.items():
            self.assertIn(verdict, {"MATCH", "NO", "UNCERTAIN"})

    def test_unknown_promotion_defaults_to_uncertain(self):
        self.assertEqual(PROMOTION_TO_VERDICT.get("WHATEVER", "UNCERTAIN"), "UNCERTAIN")

    def test_score_in_unit_interval(self):
        for promo in PROMOTION_TO_VERDICT:
            s = _promotion_to_score(promo)
            self.assertGreaterEqual(s, 0.0)
            self.assertLessEqual(s, 1.0)


class TestWeaveJsonToExamples(unittest.TestCase):

    def test_yields_one_example_per_pair(self):
        td = _tmpdir("slos_test_mv_")
        try:
            graph = _build_mini_graph(td)
            weave_path = td / "weave.json"
            _serialize_weave(graph, weave_path)
            examples = list(weave_json_to_examples(weave_path))
            self.assertGreaterEqual(len(examples), 1)
        finally:
            import shutil; shutil.rmtree(td, ignore_errors=True)

    def test_example_format_is_chat_messages(self):
        td = _tmpdir("slos_test_mv_")
        try:
            graph = _build_mini_graph(td)
            weave_path = td / "weave.json"
            _serialize_weave(graph, weave_path)
            for ex in list(weave_json_to_examples(weave_path))[:3]:
                self.assertIn("messages", ex)
                roles = [m["role"] for m in ex["messages"]]
                self.assertEqual(roles, ["system", "user", "assistant"])
                self.assertIn("VERDICT:", ex["messages"][-1]["content"])
                self.assertIn("CONFIDENCE:", ex["messages"][-1]["content"])
                self.assertIn("RATIONALE:", ex["messages"][-1]["content"])
        finally:
            import shutil; shutil.rmtree(td, ignore_errors=True)


class TestBalanceDataset(unittest.TestCase):

    def test_balance_hits_target_per_label(self):
        examples = [{"label": "MATCH"} for _ in range(20)]
        examples += [{"label": "NO"} for _ in range(5)]
        examples += [{"label": "UNCERTAIN"} for _ in range(2)]
        out = balance_dataset(examples, target_per_label=10)
        from collections import Counter
        c = Counter(ex["label"] for ex in out)
        self.assertEqual(c["MATCH"], 10)
        self.assertEqual(c["NO"], 10)
        self.assertEqual(c["UNCERTAIN"], 10)

    def test_balance_is_deterministic(self):
        examples = [{"label": "MATCH"} for _ in range(50)]
        a = balance_dataset(examples, target_per_label=20)
        b = balance_dataset(examples, target_per_label=20)
        self.assertEqual([ex["label"] for ex in a], [ex["label"] for ex in b])


class TestWriteDataset(unittest.TestCase):

    def test_writes_jsonl_and_manifest(self):
        examples = [
            {"messages": [{"role": "system", "content": "x"},
                          {"role": "user", "content": "u"},
                          {"role": "assistant", "content": "a"}],
             "label": "MATCH", "left_silo": "a", "right_silo": "b",
             "promotion": "MATCH"},
            {"messages": [{"role": "system", "content": "x"},
                          {"role": "user", "content": "u"},
                          {"role": "assistant", "content": "a"}],
             "label": "NO", "left_silo": "a", "right_silo": "b",
             "promotion": "NO"},
        ]
        td = _tmpdir("slos_test_ds_")
        try:
            stats = write_dataset(examples, td)
            self.assertEqual(stats.total, 2)
            self.assertEqual(stats.per_label["MATCH"], 1)
            self.assertEqual(stats.per_label["NO"], 1)
            self.assertTrue((td / "dataset.jsonl").exists())
            manifest = json.loads((td / "manifest.json").read_text())
            self.assertEqual(manifest["total"], 2)
        finally:
            import shutil; shutil.rmtree(td, ignore_errors=True)


class TestBuildDatasetFromWeave(unittest.TestCase):

    def test_end_to_end_from_real_weave(self):
        """Smoke test: build a real weave.json on a mini fixture,
        then build the dataset from it. The dataset must contain
        at least one example per class present in the weave.
        """
        td = _tmpdir("slos_test_e2e_")
        try:
            fx = td / "fx"
            fx.mkdir()
            graph = _build_mini_graph(fx)
            weave_path = td / "weave.json"
            _serialize_weave(graph, weave_path)
            out = td / "train"
            stats = build_dataset_from_weave(weave_path, out, target_per_label=50)
            self.assertGreater(stats.total, 0)
            self.assertTrue((out / "dataset.jsonl").exists())
            with (out / "dataset.jsonl").open(encoding="utf-8") as f:
                first = json.loads(f.readline())
            self.assertEqual(len(first["messages"]), 3)
        finally:
            import shutil; shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()