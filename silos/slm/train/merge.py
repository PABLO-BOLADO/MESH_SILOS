"""Merge LoRA adapter into the base model, then quantize to GGUF.

Two stages:

1. ``merge_lora(base, adapter, out)`` — produces a full HF model
   with the LoRA weights folded in. Uses ``peft.merge_and_unload``.
2. ``quantize_gguf(hf_dir, out)`` — shells out to
   ``llama.cpp/convert_hf_to_gguf.py`` and then ``llama-quantize``.

The second stage requires the llama.cpp binaries to be on
``$PATH``; if they aren't, the function returns the path of the
intermediate HF model so operators can run the conversion on a
host that has them.

Quantization options:
    Q4_K_M   (default) — 4-bit, ~0.5 bytes per param, ~98 % of FP16 quality
    Q5_K_M            — 5-bit, ~0.6 bytes per param, ~99.5 % of FP16 quality
    Q8_0              — 8-bit, ~1 byte per param, near-lossless
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class MergeConfig:
    base_model: str = "OpenEuroLLM-1B-Instruct"
    adapter_dir: Path = Path("./out/train/adapter")
    merged_dir: Path = Path("./out/train/merged")
    gguf_out: Path = Path("./out/train/silos-slm-Q4_K_M.gguf")
    quant: str = "Q4_K_M"


def merge_lora(cfg: MergeConfig) -> Path:
    """Fold the LoRA adapter into the base model; return the merged dir."""
    import torch  # local import: only needed on GPU host
    import transformers
    import peft

    cfg.merged_dir.mkdir(parents=True, exist_ok=True)
    print(f"[merge] loading base model from {cfg.base_model}")
    base = transformers.AutoModelForCausalLM.from_pretrained(
        cfg.base_model, torch_dtype=torch.bfloat16, device_map="cpu"
    )
    print(f"[merge] loading adapter from {cfg.adapter_dir}")
    model = peft.PeftModel.from_pretrained(base, str(cfg.adapter_dir))
    print("[merge] merging adapter into base weights")
    merged = model.merge_and_unload()
    merged.save_pretrained(cfg.merged_dir, safe_serialization=True)
    tok = transformers.AutoTokenizer.from_pretrained(cfg.base_model)
    tok.save_pretrained(cfg.merged_dir)
    return cfg.merged_dir


def quantize_gguf(cfg: MergeConfig, *, llama_cpp_dir: Path | None = None) -> Path | None:
    """Convert the merged HF model to GGUF + run llama-quantize.

    Returns the GGUF path on success, or None if llama.cpp isn't
    installed (operator can run the conversion on a different host).
    """
    if llama_cpp_dir is None:
        # Common install locations
        candidates = [
            Path("C:/llama.cpp"),
            Path("/opt/llama.cpp"),
            Path.home() / "llama.cpp",
            Path("./vendor/llama.cpp"),
        ]
        for c in candidates:
            if c.exists():
                llama_cpp_dir = c
                break

    convert_py = (llama_cpp_dir / "convert_hf_to_gguf.py") if llama_cpp_dir else None
    quantize_bin = (llama_cpp_dir / "llama-quantize") if llama_cpp_dir else None
    if llama_cpp_dir is None or not convert_py or not quantize_bin:
        print(
            "[merge] llama.cpp not found in common locations — operator "
            "must run convert_hf_to_gguf.py + llama-quantize manually "
            f"on {cfg.merged_dir} to produce {cfg.gguf_out}."
        )
        return None

    intermediate = cfg.gguf_out.with_suffix(".F16.gguf")
    print(f"[merge] converting HF -> GGUF F16 -> {intermediate}")
    subprocess.check_call([
        "python", str(convert_py),
        str(cfg.merged_dir),
        "--outfile", str(intermediate),
        "--outtype", "f16",
    ])
    print(f"[merge] quantising F16 -> {cfg.quant} -> {cfg.gguf_out}")
    subprocess.check_call([
        str(quantize_bin),
        str(intermediate),
        str(cfg.gguf_out),
        cfg.quant,
    ])
    intermediate.unlink(missing_ok=True)
    return cfg.gguf_out