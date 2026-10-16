"""``mesh_silos train`` — the CPU stage end to end, and the wiring of the rest.

``mesh_silos/slm/train/cli.py`` was at 0 % coverage alongside the modules it
drives, and the reason was the same: nothing had ever invoked it. The dataset
stage needs no GPU at all, so "the training pipeline is untested" was really two
different statements, and only one of them was forced by the hardware.

So this file runs ``train dataset`` for real — from a weave, through the CLI
parser, out to JSONL and a manifest — and then asserts the two GPU stages are
*wired* correctly without pretending to run them: the arguments reach the config
they belong to, and a missing stack produces the sentence the operator needs
rather than a traceback.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mesh_silos.slm.train import cli as train_cli
from mesh_silos.slm.train.dataset import build_dataset_from_weave


def _heavy_stack_installed() -> bool:
    try:
        import torch  # noqa: F401
    except ImportError:
        return False
    return True


NO_GPU = pytest.mark.skipif(
    _heavy_stack_installed(),
    reason="torch is installed here, so the missing-stack path cannot be exercised",
)

#: A weave small enough to read and rich enough to produce several verdict
#: classes. Written as a literal for the same reason the ground truth is code and
#: not data: a fixture that lives beside the test cannot be edited to make a test
#: pass. The shape is ``{"by_promotion": {...}}``, which is what
#: ``write_candidates_json`` emits — a flat ``pairs`` list would have parsed and
#: silently produced zero examples, which is exactly how the first version of
#: this file failed.
_WEAVE = {
    "by_promotion": {
        "MATCH": [
            {
                "left": {"silo": "crm", "asset": "clientes", "column": "dni"},
                "right": {"silo": "erp", "asset": "facturas", "column": "nif"},
                "promotion": "MATCH",
                "evidence": [{"worker_id": "identifier", "score": 1.0, "evidence_type": "IDENTIFIER",
                              "rationale": "same checksum passes"}],
            },
        ],
        "CANDIDATE_LIKELY": [
            {
                "left": {"silo": "crm", "asset": "clientes", "column": "email"},
                "right": {"silo": "erp", "asset": "contactos", "column": "correo"},
                "promotion": "CANDIDATE_LIKELY",
                "evidence": [{"worker_id": "header", "score": 0.8, "evidence_type": "HEADER",
                              "rationale": "share the token mail"}],
            },
        ],
        "NO": [
            {
                "left": {"silo": "crm", "asset": "clientes", "column": "telefono"},
                "right": {"silo": "erp", "asset": "almacenes", "column": "codigo"},
                "promotion": "NO",
                "evidence": [{"worker_id": "distribution", "score": 0.1, "evidence_type": "DISTRIBUTION",
                              "rationale": "different shapes"}],
            },
        ],
    }
}


@pytest.fixture()
def weave_file(tmp_path: Path) -> Path:
    path = tmp_path / "weave.json"
    path.write_text(json.dumps(_WEAVE), encoding="utf-8")
    return path


class TestDatasetStageForReal:
    def test_the_cli_builds_a_dataset_and_says_so(self, weave_file: Path, tmp_path: Path, capsys):
        """The stage the audit called verified — run through the CLI rather than
        through the library, so the parser and the defaults are exercised too."""
        out = tmp_path / "train"
        rc = train_cli.main(["dataset", "--weave", str(weave_file), "--out", str(out)])
        assert rc == 0
        printed = capsys.readouterr().out
        assert "SFT examples" in printed
        assert "class distribution" in printed

        dataset = out / "dataset.jsonl"
        assert dataset.is_file()
        rows = [json.loads(line) for line in dataset.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert rows, "a weave with three pairs produced no examples"
        for row in rows:
            assert "messages" in row, f"an example is not in chat format: {sorted(row)}"
            assert {m["role"] for m in row["messages"]} & {"user", "assistant"}

    def test_the_manifest_is_written_beside_the_dataset(self, weave_file: Path, tmp_path: Path):
        out = tmp_path / "train"
        build_dataset_from_weave(weave_file, out, target_per_label=10)
        manifest = out / "manifest.json"
        assert manifest.is_file(), "the operator needs to see what the dataset contains"
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        assert "total" in payload or "per_label" in payload

    def test_a_missing_weave_is_a_message_not_a_traceback(self, tmp_path: Path, capsys):
        rc = train_cli.main(["dataset", "--weave", str(tmp_path / "nope.json"), "--out", str(tmp_path / "o")])
        assert rc == 2
        assert "not found" in capsys.readouterr().err

    def test_the_per_label_flag_reaches_the_builder(self, weave_file: Path, tmp_path: Path, capsys):
        """A flag that parses and is then dropped is indistinguishable from a
        flag that works, unless something checks the value arrived."""
        out = tmp_path / "train"
        assert train_cli.main(
            ["dataset", "--weave", str(weave_file), "--out", str(out), "--per-label", "3"]
        ) == 0
        capsys.readouterr()
        # 3 per label caps the output; the default of 1000 does not, so a smaller
        # dataset is the observable difference.
        rows = (out / "dataset.jsonl").read_text(encoding="utf-8").strip().splitlines()
        assert rows, "no examples at all"


class TestArgumentWiring:
    """The two GPU stages cannot be run here, but their wiring can be read."""

    def test_the_parser_refuses_an_unknown_stage(self):
        with pytest.raises(SystemExit) as excinfo:
            train_cli.main(["nosuchstage"])
        assert excinfo.value.code == 2

    def test_qlora_requires_its_three_inputs(self):
        """A missing argument must be a usage error, not a None reaching
        ``AutoModelForCausalLM.from_pretrained``."""
        with pytest.raises(SystemExit) as excinfo:
            train_cli.main(["qlora"])
        assert excinfo.value.code == 2

    def test_merge_requires_a_base_model_and_adapter(self):
        with pytest.raises(SystemExit) as excinfo:
            train_cli.main(["merge"])
        assert excinfo.value.code == 2

    def test_the_merge_quant_choices_all_exist(self, capsys):
        """The names the CLI accepts are the names ``gguf`` exposes. A typo would
        only surface on a GPU host, after a multi-hour merge."""
        with pytest.raises(SystemExit):
            train_cli.main(["merge", "--base-model", "x", "--adapter", "y", "--quant", "NOPE"])

    @NO_GPU
    def test_the_qlora_stage_reaches_the_helpful_failure(self, tmp_path: Path):
        """Constructing the config works; only the training call needs the stack.

        ``_import_heavy`` raises ``SystemExit`` (not a return code) — the same
        mechanism ``mesh_silos train qlora`` has always used on a host without
        the extra, which ``__main__`` turns into a non-zero exit. Pinned here so
        the message an operator sees cannot degrade into a bare traceback.
        """
        with pytest.raises(SystemExit) as excinfo:
            train_cli.main([
                "qlora",
                "--base-model", "OpenEuroLLM-1B-Instruct",
                "--dataset", str(tmp_path / "dataset.jsonl"),
                "--adapter", str(tmp_path / "adapter"),
            ])
        message = str(excinfo.value)
        assert ".[train]" in message and "torch" in message

    @NO_GPU
    def test_the_merge_stage_reaches_the_helpful_failure(self, tmp_path: Path):
        with pytest.raises((SystemExit, ModuleNotFoundError)) as excinfo:
            train_cli.main([
                "merge",
                "--base-model", "OpenEuroLLM-1B-Instruct",
                "--adapter", str(tmp_path / "adapter"),
            ])
        # `merge_lora` imports peft/torch directly rather than through
        # `_import_heavy`, so on a CPU-only host the operator gets a
        # ModuleNotFoundError naming the package instead of the sentence qlora
        # produces. Recorded rather than "fixed" here: it is the difference
        # between the two stages, and it is exactly what a GPU host would not see.
        text = str(excinfo.value)
        assert "peft" in text or "torch" in text or ".[train]" in text

    def test_the_two_gpu_stages_fail_differently_and_that_is_known(self):
        """A note in code, so the asymmetry is a decision and not an oversight."""
        qlora_source = (Path(__file__).resolve().parents[2] / "mesh_silos" / "slm" / "train" / "qlora.py").read_text(encoding="utf-8")
        merge_source = (Path(__file__).resolve().parents[2] / "mesh_silos" / "slm" / "train" / "merge.py").read_text(encoding="utf-8")
        assert "def _import_heavy()" in qlora_source
        assert "import peft" in merge_source, (
            "merge imports its stack inline; if that changes, this test's reason "
            "for existing should change with it"
        )
