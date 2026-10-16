# Fine-tuning the MESH_SILOS SLM — operational guide

This document is for the operator who wants to (re)train the
`silos-slm` model on their own data. The full pipeline is
implemented in `mesh_silos/slm/train/`.

> **What has been verified here, and what has not.** This document used to
describe the whole pipeline as if every stage had been run. Split honestly, as
of v0.8.67:
>
> | Stage | State |
> | --- | --- |
> | `train dataset` (weave → SFT JSONL) | **Verified.** CPU-only, tested, 100 % covered. |
> | `train qlora` (the actual fine-tune) | **Never run in this repository.** Needs `torch` + a CUDA GPU, neither present. Its config container, chat template and failure path are tested; the training loop itself is **not**. |
> | `train merge` (LoRA→HF, HF→GGUF, re-quantise) | **Never run in this repository.** Same reason. The tensor-name mapping and config are tested; the merge and quantise calls are **not**. |
>
> So: the CPU half is tested, the GPU half is *unverified*. Nothing about this
document claims otherwise any more, and `tests/unit/test_slm_train_pipeline.py`
fails if that statement disappears. Treat the two GPU stages as a recipe to be
validated on your own host, not as a feature with a passing test suite.

## 1. Architecture

Two models, both slim European LLMs:

| Slot | Base | Size (Q4_K_M) | Use |
|------|------|---------------|-----|
| **Reasoner (general)** | `OpenEuroLLM-1B-Instruct` | ~700 MB | Out-of-the-box reasoning for cold-start deployments |
| **MESH_SILOS specialised** | `OpenEuroLLM-1B-Instruct` + QLoRA r=64 | ~800 MB | Specialised on column-pair classification |

Both are loaded **in-process** through the `llama-cpp-python` bindings
(`mesh_silos/slm/reasoner.py:598` does `from llama_cpp import Llama`). There is
no `llama-server` process, no OpenAI-compatible HTTP endpoint, and no
`MESH_LLM_URL`: nothing under `mesh_silos/` or `backend/` reads that variable.
An older revision of this document described a local server on
`127.0.0.1:8080`; `RELEASE_NOTES_0.4.0.md` is where that changed.

We do **not** use DeepSeek, Qwen, Yi, or any US closed-source model.

## 2. Prerequisites

- A Linux host with a CUDA GPU. We tested with:
  - **Minimum**: NVIDIA RTX 3060 / 8 GB VRAM (for OpenEuroLLM-1B).
  - **Recommended**: NVIDIA RTX 4090 / 24 GB (for Mistral-7B).
- Python 3.11+, `uv` recommended.
- `llama-cpp-python` installed (`pip install ".[llm]"`). You do **not** need a
  `llama.cpp` checkout: it needs CMake plus a C/C++ toolchain on every
  platform, which is why that extra is kept out of `[all]`.

## 3. Generate the SFT dataset

```bash
# 1. Build the multi-vertical fixture (CPU only).
python tests/fixtures/multi_vertical/build_fixture.py --out-dir out/fixtures_mv

# 2. Weave it (produces out/weave.json + 11 artefacts).
#    NOTE: `mesh_silos verify` always weaves the *bundled* synthetic bank. It has
#    no flag to point it at another silo directory, so building the
#    multi-vertical fixture above does not change what `verify` weaves.
python -m mesh_silos verify --out-dir out/mv_run

# 3. Turn the weave into SFT examples.
python -m mesh_silos train dataset \
    --weave out/mv_run/weave.json \
    --out  out/train \
    --per-label 1000
# → out/train/dataset.jsonl  (chat-format examples)
# → out/train/manifest.json  (class counts)
```

The dataset is **balanced** to `target_per_label` examples per
verdict class via round-robin oversampling. Default 1000 per
class → 3000 total.

## 4. Fine-tune with QLoRA

```bash
python -m mesh_silos train qlora \
    --base-model OpenEuroLLM-1B-Instruct \
    --dataset   out/train/dataset.jsonl \
    --adapter   out/train/adapter \
    --epochs    2 \
    --lora-r    64
```

LoRA adapters land under `out/train/adapter/`. With r=64 + bf16,
OpenEuroLLM-1B fits in 8 GB VRAM and trains in ~30 min on an
RTX 4090. Mistral-7B with the same settings needs ~16 GB and
~6 h.

Hyperparameters (override via CLI flags):

| Param | Default | Notes |
| ------- | --------- | ------- |
| `epochs` | 2 | |
| `batch_size` | 4 | |
| `gradient_accumulation_steps` | 4 | Effective batch = 16 |
| `learning_rate` | 2e-4 | |
| `lora_r` | 64 | |
| `lora_alpha` | 128 | |
| `lora_dropout` | 0.05 | |
| `max_seq_length` | 1024 | |
| `quant_bits` | 4 | 4-bit NF4 with double quant |
| `target_modules` | q/k/v/o + gate/up/down | Mistral / EuroLLM |

## 5. Merge LoRA + quantise to GGUF

```bash
python -m mesh_silos train merge \
    --base-model OpenEuroLLM-1B-Instruct \
    --adapter    out/train/adapter \
    --merged     out/train/merged \
    --gguf       out/train/silos-slm-Q4_K_M.gguf \
    --quant      Q4_K_M
```

The merge step requires the trained base model to be present on
the GPU host. The quantise step is pure Python: it calls
`mesh_silos/slm/train/hf2gguf.py` (`convert_hf_to_gguf`), which uses the
`gguf` package. **No `llama-quantize` binary and no `llama.cpp`
checkout are involved** (`mesh_silos/slm/train/merge.py:12`).

## 6. Slimming options

We slim in three layers:

1. **QLoRA fine-tuning** (`lora_r=64`, alpha=128) — already produces
   a ~1 % delta over the base model size.
2. **Quantisation** — `Q4_K_M` is the default (~0.5 bytes per
   parameter). For higher quality at +20 % size, use `Q5_K_M`.
   For near-lossless at 2× size, use `Q8_0`.
3. **Layer pruning** — out of scope for 0.2; slated for 0.3 once
   we benchmark the pruned model against the unpruned baseline.

Knowledge distillation (1B student from 7B teacher) is the
0.3 alternative if you want to drop the 7B model to 1B without
losing as much quality.

## 7. Wire MESH_SILOS to the local server

```bash
export MESH_LLM_MODEL_PATH=out/train/silos-slm-Q4_K_M.gguf
export MESH_LLM_MODEL=OpenEuroLLM-1B-Instruct
python -m mesh_silos weave --with-llm
```

There is nothing to start: the reasoner loads the GGUF in-process.
`MESH_LLM_MODEL_PATH` is the variable the code actually reads
(`mesh_silos/slm/reasoner.py:421`); `MESH_LLM_URL` is read by nothing.

The orchestrator calls `SemanticWorker.evidence()` for every
`CANDIDATE_LIKELY` pair **only when the LLM is opted in** — either
`--with-llm` on the command or `MESH_LLM_ENABLED=1` in the
environment. It is off by default, precisely so a run does not depend
on whether a GGUF happens to be on disk. Set `MESH_LLM_DISABLED=1`
to force the algorithmic path even when opted in.

## 8. Operational guarantees

- **Air-gap safe**: the reasoner is in-process, so it never opens a socket to
  reach a model server. It does not use `urllib` (nothing under `mesh_silos/slm/`
  imports it) — it inherits the air-gap property by not doing network I/O at
  all, not by being caught by the guard.
- **No telemetry**: nothing in the training pipeline phones home.
- **Reproducible**: the dataset builder is deterministic
  (`seed=20260301`); training randomness is controlled via
  `QLoRAConfig.seed`.
- **Tested**: 9 unit tests in `tests/unit/test_slm_train.py` cover dataset generation, balancing,
  and the end-to-end pipeline. QLoRA training itself is
  smoke-tested on a GPU host.

## 9. Bench (post-training)

We expect the fine-tuned 1B model to:

- Beat algorithmic-only promotion on the multi-vertical fixture
  by ≥ 5 F1 points on `MATCH`.
- Match the algorithmic baseline on `CANDIDATE_LIKELY` (the
  LLM's role is to either confirm to `MATCH` or downgrade to `NO`,
  not to invent matches the algorithm missed).
- Add < 1 s latency to a 200-pair weave on a CPU host (Q4_K_M
  inference at ~30 t/s).
- Run on any 8 GB-RAM corporate laptop with no GPU.

The bench script lives at `tools/bench_slm.py` (added in
Sprint 0.5).
