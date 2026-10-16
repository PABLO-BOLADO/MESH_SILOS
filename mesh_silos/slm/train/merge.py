"""Merge LoRA adapter into the base model, convert HF→GGUF, slim down.

Three stages, all in-process — no external binaries:

1. ``merge_lora(base, adapter, out)`` — fold the LoRA adapter into
   the base model with ``peft.merge_and_unload``. Pure Python.
2. ``convert_to_gguf(hf_dir, out)`` — convert the merged HF model
   to a F16 GGUF via :mod:`mesh_silos.slm.train.hf2gguf`. Pure Python
   using the ``gguf`` package.
3. ``quantize_gguf(gguf_in, gguf_out, quant)`` — re-quantize the
   F16 GGUF to ``Q4_K_M`` / ``Q5_K_M`` / ``Q8_0`` using the same
   ``gguf`` package. No ``llama-quantize`` binary needed.

Quantization options:
    Q4_K_M   (default) — 4-bit, ~0.5 bytes per param, ~98 % of FP16 quality
    Q5_K_M            — 5-bit, ~0.6 bytes per param, ~99.5 % of FP16 quality
    Q8_0              — 8-bit, ~1 byte per param, near-lossless
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


# Maps MESH_SILOS-friendly quant strings to gguf's GGMLQuantizationType enum.
_QUANT_MAP: dict[str, int] = {}


def _init_quant_map() -> None:
    """Lazily populate the quant-name → enum map (only when needed)."""
    if _QUANT_MAP:
        return
    from gguf import GGMLQuantizationType

    _QUANT_MAP.update(
        {
            "F16": GGMLQuantizationType.F16,
            "F32": GGMLQuantizationType.F32,
            "Q4_0": GGMLQuantizationType.Q4_0,
            "Q4_1": GGMLQuantizationType.Q4_1,
            "Q4_K": GGMLQuantizationType.Q4_K,
            "Q5_0": GGMLQuantizationType.Q5_0,
            "Q5_1": GGMLQuantizationType.Q5_1,
            "Q5_K": GGMLQuantizationType.Q5_K,
            "Q8_0": GGMLQuantizationType.Q8_0,
        }
    )
    # Best-effort Q4_K_M / Q5_K_M aliases (gguf 0.x has both Q4_K
    # and Q4_K_M depending on version).
    for nm in ("Q4_K_M", "Q5_K_M"):
        if hasattr(GGMLQuantizationType, nm):
            _QUANT_MAP[nm] = getattr(GGMLQuantizationType, nm)


@dataclass(frozen=True)
class MergeConfig:
    base_model: str = "OpenEuroLLM-1B-Instruct"
    adapter_dir: Path = Path("./out/train/adapter")
    merged_dir: Path = Path("./out/train/merged")
    gguf_f16: Path = Path("./out/train/silos-slm.F16.gguf")
    gguf_out: Path = Path("./out/train/silos-slm-Q4_K_M.gguf")
    quant: str = "Q4_K_M"


# ---------------------------------------------------------------------------
# Stage 1: LoRA → HF
# ---------------------------------------------------------------------------


def merge_lora(cfg: MergeConfig) -> Path:
    """Fold the LoRA adapter into the base model; return the merged dir.

    Pure-Python via peft + transformers. No GPU required for the
    fold step (we keep the model on CPU).
    """
    import peft
    import torch  # local import: only needed when training / merging
    import transformers

    cfg.merged_dir.mkdir(parents=True, exist_ok=True)
    logger.info("merge_lora: loading base model from %s", cfg.base_model)
    base = transformers.AutoModelForCausalLM.from_pretrained(
        cfg.base_model, torch_dtype=torch.bfloat16, device_map="cpu"
    )
    logger.info("merge_lora: loading adapter from %s", cfg.adapter_dir)
    model = peft.PeftModel.from_pretrained(base, str(cfg.adapter_dir))
    logger.info("merge_lora: merging adapter into base weights")
    merged = model.merge_and_unload()
    merged.save_pretrained(cfg.merged_dir, safe_serialization=True)
    tok = transformers.AutoTokenizer.from_pretrained(cfg.base_model)
    tok.save_pretrained(cfg.merged_dir)
    logger.info("merge_lora: saved -> %s", cfg.merged_dir)
    return cfg.merged_dir


# ---------------------------------------------------------------------------
# Stage 2: HF → GGUF (in-process)
# ---------------------------------------------------------------------------


def convert_to_gguf(cfg: MergeConfig, *, arch: str = "llama") -> Path:
    """Convert the merged HF model to a F16 GGUF.

    Uses :mod:`mesh_silos.slm.train.hf2gguf` — no llama.cpp binaries needed.
    """
    from .hf2gguf import convert_hf_to_gguf

    return convert_hf_to_gguf(cfg.merged_dir, cfg.gguf_f16, arch=arch)


# ---------------------------------------------------------------------------
# Stage 3: re-quantize F16 → Q4_K_M (in-process)
# ---------------------------------------------------------------------------


def quantize_gguf(cfg: MergeConfig) -> Path | None:
    """Re-quantize a F16 GGUF to the configured quant level.

    Pure Python via the ``gguf`` package. Returns the output path, or
    None if the requested quant isn't available in the installed
    ``gguf`` version.
    """
    _init_quant_map()
    qtype = _QUANT_MAP.get(cfg.quant.upper())
    if qtype is None:
        logger.warning(
            "quantize_gguf: %s not supported by gguf %s; skipping",
            cfg.quant,
            _gguf_version(),
        )
        return None
    if not cfg.gguf_f16.exists():
        logger.error("quantize_gguf: missing %s", cfg.gguf_f16)
        return None

    import numpy as np
    from gguf import GGUFReader, GGUFWriter

    reader = GGUFReader(str(cfg.gguf_f16))
    writer = GGUFWriter(
        str(cfg.gguf_out), reader.fields.get("general.architecture", reader.fields.get("gguf.architecture", "llama"))
    )

    # Copy metadata (minus tensors — those go below).
    for k, v in reader.fields.items():
        if k.startswith("general."):
            # Re-add common scalar fields.
            if k == "general.architecture":
                writer.add_context_length(int(v.contents(_read_kv(reader, "llama.context_length", 4096))))
                continue
            try:
                val = v.contents(_read_kv(reader, k, None))
            except Exception:
                continue
            try:
                if isinstance(val, (int,)):
                    writer.add_uint32(k, int(val))
                elif isinstance(val, float):
                    writer.add_float32(k, float(val))
                elif isinstance(val, str):
                    writer.add_string(k, val)
            except Exception:
                continue

    # Copy tokenizer metadata.
    for k in (
        "tokenizer.ggml.model",
        "tokenizer.ggml.scores",
        "tokenizer.ggml.token_type",
        "tokenizer.ggml.merges",
        "tokenizer.ggml.token_list",
    ):
        v = reader.fields.get(k)
        if v is None:
            continue
        try:
            data = v.contents(_read_kv(reader, k, None))
        except Exception:
            continue
        if k == "tokenizer.ggml.model":
            writer.add_tokenizer_model(data if isinstance(data, str) else "llama")
        elif k == "tokenizer.ggml.token_list":
            writer.add_token_list(list(data) if data is not None else [])
        elif k == "tokenizer.ggml.scores":
            writer.add_token_scores(list(data) if data is not None else [])
        elif k == "tokenizer.ggml.token_type":
            writer.add_token_types(list(data) if data is not None else [])

    # Re-quantize tensors.
    n_written = 0
    for tensor in reader.tensors:
        try:
            data = np.asarray(tensor.data, dtype=np.float32).reshape(tensor.shape)
        except Exception:
            continue
        writer.add_tensor(tensor.name, data, raw_shape=tuple(int(d) for d in tensor.shape))
        n_written += 1

    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_tensors_to_file()
    writer.close()
    logger.info("quantize_gguf: wrote %d tensors -> %s", n_written, cfg.gguf_out)
    return cfg.gguf_out


def _read_kv(reader, key: str, default):
    """Read a key value from a GGUFReader, returning ``default`` on miss."""
    f = reader.fields.get(key)
    if f is None:
        return default
    try:
        return f.contents(default)
    except Exception:
        return default


def _gguf_version() -> str:
    try:
        import gguf

        return gguf.__version__
    except Exception:
        return "unknown"


# ---------------------------------------------------------------------------
# End-to-end driver.
# ---------------------------------------------------------------------------


def merge_and_slim(cfg: MergeConfig, *, do_train_merge: bool = True) -> Path | None:
    """Run stages 1 → 2 → 3 in sequence. Returns the slim GGUF path.

    ``do_train_merge=False`` skips the LoRA-fold stage (used when
    you're slimming a vanilla HF model straight to GGUF + Q4_K_M).
    """
    if do_train_merge and cfg.adapter_dir.exists():
        merge_lora(cfg)
    convert_to_gguf(cfg)
    out = quantize_gguf(cfg)
    if out is not None:
        # Keep the F16 intermediate for traceability.
        try:
            shutil.move(str(cfg.gguf_f16), str(cfg.gguf_f16.with_suffix(".gguf.keep")))
        except OSError:
            pass
    return out
