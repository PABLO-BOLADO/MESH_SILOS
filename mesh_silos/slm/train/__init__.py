"""Silos SLM training pipeline — QLoRA fine-tune + slim + merge.

This package provides the offline training toolkit that turns a base
European model (OpenEuroLLM-1B-Instruct, Mistral-7B-Instruct, ...)
into a ``silos-slm`` specialised for column-pair classification.

Three stages, each with its own CLI subcommand:

  1. ``mesh_silos train dataset``  — build an SFT dataset from the
     multi-vertical fixture. Pure CPU, deterministic, fast.
  2. ``mesh_silos train qlora``    — QLoRA fine-tune (needs a GPU with
     >= 16 GB VRAM for 7B, >= 8 GB for 1B). Writes LoRA adapters
     under ``<output>/adapter``.
  3. ``mesh_silos train merge``    — merge LoRA into the base, then
     quantise to GGUF Q4_K_M. Writes ``<output>/silos-slm-Q4_K_M.gguf``.

The pipeline is intentionally **small, single-file, no external
training frameworks beyond transformers + peft + bitsandbytes**.
Operators can swap in their own trainer (axolotl, llama-factory)
by reusing the dataset builder.

Why "European" matters
---------------------
The base model is constrained to:

  - OpenEuroLLM-1B-Instruct    (EuroHPC, ~700 MB Q4_K_M)
  - OpenEuroLLM-9B-Instruct    (EuroHPC, ~5 GB Q4_K_M)
  - Mistral-7B-Instruct-v0.3   (Mistral AI, France, Apache-2.0)
  - Mixtral-8x7B-Instruct      (Mistral AI, France, Apache-2.0)

No DeepSeek, no Qwen, no Yi, no closed US models.
"""
