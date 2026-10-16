"""The training pipeline's testable half — everything that needs no GPU.

``docs/PRODUCT_AUDIT.md`` scored this the second-largest gap in the product:
``slm/train/`` was 483 statements at **0 %**, with no test importing ``qlora``,
``merge`` or ``hf2gguf`` at all. The audit said that was the one place where the
documentation ran *ahead* of the evidence — ``docs/FINE_TUNE.md`` and the CLI
advertise a three-stage pipeline that nothing had ever executed, not even the
parts of it that a CPU can run.

The shape of the module made this fixable without torch, and that is not an
accident of this test: every heavy import lives inside a function body
(``qlora._import_heavy``, ``merge.merge_lora``, ``hf2gguf._iter_safetensors``),
so the modules import on a CPU-only host and the *logic* is reachable. What is
tested here is that logic — the config containers, the chat template, the
tensor-name mapping, the argument wiring, and the exact error a missing GPU
produces. What is **not** tested, and cannot be here, is ``train_qlora``
actually training; the last class says so in the same words the docs now do.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest

from mesh_silos.slm.train import hf2gguf, merge, qlora
from mesh_silos.slm.train.qlora import QLoRAConfig, _format_messages

REPO = Path(__file__).resolve().parents[2]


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


class TestConfigs:
    """The config containers are the pipeline's contract with the CLI."""

    def test_qlora_defaults_are_a_sane_4bit_run(self):
        cfg = QLoRAConfig()
        assert cfg.quant_bits in (4, 8), "a quantisation level the stack understands"
        assert 0 < cfg.lora_dropout < 0.5, "a dropout outside this range is a typo"
        assert cfg.lora_alpha >= cfg.lora_r, (
            "alpha below r scales the adapter's contribution down; the EuroLLM recipe "
            "uses alpha = 2r"
        )
        assert cfg.epochs >= 1 and cfg.batch_size >= 1
        assert 0 < cfg.learning_rate < 1e-2, "QLoRA learning rates are 1e-4..1e-3"

    def test_qlora_targets_attention_and_mlp(self):
        """A LoRA on attention alone is a materially different (weaker) recipe."""
        targets = QLoRAConfig().target_modules
        assert {"q_proj", "v_proj"} <= set(targets)
        assert {"gate_proj", "up_proj", "down_proj"} <= set(targets)

    def test_qlora_paths_are_configurable_and_default_under_out(self):
        assert QLoRAConfig().dataset_path.parts[0] == "out"
        other = QLoRAConfig(dataset_path=Path("/tmp/d.jsonl"))
        assert other.dataset_path == Path("/tmp/d.jsonl")

    def test_the_qlora_config_is_a_frozen_dataclass_like_the_rest_of_the_product(self):
        assert dataclasses.is_dataclass(QLoRAConfig)
        with pytest.raises(dataclasses.FrozenInstanceError):
            QLoRAConfig().epochs = 3  # type: ignore[misc]

    def test_merge_defaults_chain_stage_to_stage(self):
        """Stage 2 reads what stage 1 wrote, so the paths must line up."""
        cfg = merge.MergeConfig()
        assert cfg.adapter_dir == QLoRAConfig().output_dir, (
            "merge reads the adapter QLoRA wrote; the defaults must agree"
        )
        assert cfg.merged_dir != cfg.adapter_dir
        assert cfg.gguf_f16 != cfg.gguf_out
        assert cfg.quant == "Q4_K_M"

    def test_merge_config_is_frozen(self):
        with pytest.raises(dataclasses.FrozenInstanceError):
            merge.MergeConfig().quant = "Q8_0"  # type: ignore[misc]


class TestChatTemplate:
    """``_format_messages`` is pure and is the template the adapter is trained on.

    A wrong template here does not fail loudly — it produces a model that is
    subtly worse, which is the kind of defect a test is worth having.
    """

    def test_the_mistral_eurollm_shape(self):
        text = _format_messages(
            [
                {"role": "system", "content": "eres un asistente"},
                {"role": "user", "content": "¿son iguales?"},
                {"role": "assistant", "content": "si"},
            ]
        )
        assert text == "<s>[INST] eres un asistente\n¿son iguales? [/INST] si</s>"

    def test_a_single_turn_round_trip(self):
        assert _format_messages([{"role": "user", "content": "hola"}]) == "hola [/INST]"
        assert _format_messages([{"role": "assistant", "content": "hola"}]) == " hola</s>"

    def test_every_message_opens_and_closes_exactly_once(self):
        text = _format_messages(
            [
                {"role": "system", "content": "s"},
                {"role": "user", "content": "u"},
                {"role": "assistant", "content": "a"},
            ]
        )
        assert text.count("<s>") == 1 and text.count("</s>") == 1
        assert text.count("[INST]") == 1 and text.count("[/INST]") == 1

    def test_an_unknown_role_is_dropped_rather_than_raising(self):
        """The template iterates whatever a dataset row holds; a bad row must not
        abort a 10-hour training run at step 40 000."""
        text = _format_messages(
            [
                {"role": "user", "content": "keep"},
                {"role": "tool", "content": "drop me"},
            ]
        )
        assert "drop me" not in text
        assert "keep" in text

    def test_empty_input_is_empty_output(self):
        assert _format_messages([]) == ""


class TestTensorMapping:
    """The HF → GGUF name map is the part of conversion that is pure logic."""

    def test_every_documented_1d_tensor_maps(self):
        assert hf2gguf._map_tensor_name("model.embed_tokens.weight", 4) == "token_embd.weight"
        assert hf2gguf._map_tensor_name("model.norm.weight", 4) == "output_norm.weight"
        assert hf2gguf._map_tensor_name("lm_head.weight", 4) == "output.weight"

    def test_a_layered_tensor_carries_its_index(self):
        assert (
            hf2gguf._map_tensor_name("model.layers.3.self_attn.q_proj.weight", 4)
            == "blk.3.attn_q.weight"
        )
        assert (
            hf2gguf._map_tensor_name("model.layers.0.mlp.down_proj.weight", 4)
            == "blk.0.ffn_down.weight"
        )

    def test_a_layer_outside_the_model_is_skipped(self):
        """A tensor for layer 9 of a 4-layer model is not something to write."""
        assert hf2gguf._map_tensor_name("model.layers.9.self_attn.q_proj.weight", 4) is None
        assert hf2gguf._map_tensor_name("model.layers.-1.self_attn.q_proj.weight", 4) is None

    def test_a_non_numeric_layer_index_is_skipped(self):
        assert hf2gguf._map_tensor_name("model.layers.x.self_attn.q_proj.weight", 4) is None

    def test_an_unknown_tensor_name_is_skipped(self):
        assert hf2gguf._map_tensor_name("some.other.thing", 4) is None

    def test_the_rotation_cache_is_not_written(self):
        """This is the docstring/code disagreement, resolved and pinned.

        The mapping table listed ``rotary_emb.inv_freq`` as ``blk.{i}.rope_inv_freq``
        with the comment "optional, ignored", and the function's docstring said it
        returns ``None`` for it because it is "derived at inference time". The table
        won, so it *was* written. Both comments described ``NOT_WRITTEN``.
        """
        for layers in (1, 4, 32):
            assert hf2gguf._map_tensor_name(
                f"model.layers.{layers - 1}.rotary_emb.inv_freq", layers
            ) is None
        assert hf2gguf._map_tensor_name("model.layers.0.rotary_emb.cos_cached", 4) is None
        assert hf2gguf._map_tensor_name("model.layers.0.rotary_emb.sin_cached", 4) is None

    def test_no_mapping_points_at_a_tensor_that_is_never_written(self):
        """Guards the reverse direction: a table entry whose result the skip list
        rejects is dead configuration that reads as live."""
        for template, gguf_name in hf2gguf.HF_TO_GGUF.items():
            rendered = gguf_name.format(i=0)
            assert hf2gguf._map_tensor_name(template.replace("{i}", "0"), 4) == rendered, (
                f"{template} maps to {gguf_name} but _map_tensor_name refuses it"
            )

    def test_the_mapping_covers_a_full_transformer_block(self):
        """Nine tensors per layer: two norms, four attention, three MLP.

        Compared without the trailing ``.weight``/``.bias`` so the test is about
        *which* tensors are mapped and not about their spelling.
        """
        expected = {"attn_norm", "ffn_norm", "attn_q", "attn_k", "attn_v",
                    "attn_output", "ffn_gate", "ffn_up", "ffn_down"}
        mapped = {
            hf2gguf.HF_TO_GGUF[key].format(i=0).split("blk.0.")[-1].split(".")[0]
            for key in hf2gguf.HF_TO_GGUF
            if ".layers.{i}." in key
        }
        missing = expected - mapped
        assert not missing, f"a block is incomplete; missing {sorted(missing)}"


class TestMissingGpuStack:
    """What happens on the machine most people will run this on."""

    @NO_GPU
    def test_train_qlora_exits_with_an_actionable_message(self, tmp_path: Path):
        """Not an ImportError traceback: a sentence naming the packages and the
        command. The training path is advertised in the CLI, so it has to fail
        the way a product fails."""
        cfg = QLoRAConfig(output_dir=tmp_path / "adapter")
        with pytest.raises(SystemExit) as excinfo:
            qlora.train_qlora(cfg)
        message = str(excinfo.value)
        assert "torch" in message and "transformers" in message
        assert ".[train]" in message, "it must say how to fix it, not only what is missing"

    @NO_GPU
    def test_the_adapter_directory_is_not_created_when_the_stack_is_missing(self, tmp_path: Path):
        """The import is the first statement of the function, so a failed run
        leaves no half-made output directory for the next stage to read."""
        out = tmp_path / "adapter"
        with pytest.raises(SystemExit):
            qlora.train_qlora(QLoRAConfig(output_dir=out))
        assert not out.exists()

    @NO_GPU
    def test_import_heavy_names_every_missing_package_it_needs(self):
        with pytest.raises(SystemExit) as excinfo:
            qlora._import_heavy()
        message = str(excinfo.value)
        for package in ("torch", "transformers", "peft", "bitsandbytes", "datasets", "trl"):
            assert package in message, f"{package} is not named in the error"


class TestNothingIsImportedEagerly:
    """The property the audit's fix depends on: `import mesh_silos` must not pull
    a gigabyte of ML stack. Checked with the AST rather than by importing, so it
    holds even on a host where torch *is* installed."""

    @pytest.mark.parametrize("module", ["qlora", "merge", "hf2gguf"])
    def test_no_heavy_import_at_module_level(self, module: str):
        import ast

        source = (REPO / "mesh_silos" / "slm" / "train" / f"{module}.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        heavy = {
            "torch", "transformers", "peft", "datasets", "bitsandbytes",
            "trl", "safetensors", "sentencepiece", "gguf", "numpy",
        }
        offenders: list[str] = []
        for node in tree.body:  # module level only
            if isinstance(node, ast.Import):
                offenders.extend(
                    f"line {node.lineno}: import {a.name}"
                    for a in node.names
                    if a.name.split(".")[0] in heavy
                )
            elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in heavy:
                offenders.append(f"line {node.lineno}: from {node.module}")
        assert not offenders, (
            f"{module}.py would need the ML stack just to be imported: {offenders}"
        )

    def test_the_whole_package_imports_without_torch(self):
        """The claim in one command, in a subprocess so the current interpreter's
        sys.modules cannot make it pass by accident."""
        proc = subprocess.run(
            [
                sys.executable, "-c",
                "import sys; "
                "sys.modules['torch'] = None; "  # any real import attempt fails
                "import mesh_silos, mesh_silos.cli, mesh_silos.slm.reasoner, "
                "mesh_silos.slm.train.qlora, mesh_silos.slm.train.merge, "
                "mesh_silos.slm.train.hf2gguf; print('ok')",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=str(REPO), timeout=300,
        )
        assert proc.returncode == 0, proc.stderr[-2000:]
        assert "ok" in proc.stdout


class TestWhatCannotBeTestedHere:
    """The honest boundary, asserted so it cannot quietly move.

    ``docs/FINE_TUNE.md`` now states which stage is verified and which is not.
    This class fails if someone changes that without the evidence to back it, and
    it names the specific thing a GPU host would have to prove.
    """

    def test_training_and_merging_are_documented_as_unverified(self):
        doc = (REPO / "docs" / "FINE_TUNE.md").read_text(encoding="utf-8").lower()
        assert "not verified" in doc or "unverified" in doc, (
            "the fine-tuning guide must say which stages have never been run here"
        )
        assert "torch" in doc

    def test_the_gpu_calls_are_still_reachable_only_through_a_function(self):
        """``train_qlora``/``merge_lora`` are the two that need a GPU. If either
        one day imports its stack at module level, the CPU-only guarantee above
        disappears — and this test says which call is affected."""
        source = (REPO / "mesh_silos" / "slm" / "train" / "qlora.py").read_text(encoding="utf-8")
        assert "def _import_heavy():" in source
        body = source.split("def train_qlora", 1)[1]
        assert "_import_heavy()" in body
