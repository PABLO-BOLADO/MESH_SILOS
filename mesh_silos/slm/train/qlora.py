"""QLoRA fine-tune loop.

Runs on a single GPU (>= 16 GB for 7B, >= 8 GB for 1B). Uses
bitsandbytes 4-bit quantisation + PEFT LoRA r=64.

This module is imported only when ``mesh_silos train qlora`` is invoked
— it deliberately does NOT import ``transformers`` at the top of
the package so the test suite stays import-clean on CPU.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class QLoRAConfig:
    base_model: str = "OpenEuroLLM-1B-Instruct"
    dataset_path: Path = Path("./out/train/dataset.jsonl")
    output_dir: Path = Path("./out/train/adapter")
    epochs: int = 2
    batch_size: int = 4
    gradient_accumulation_steps: int = 4
    learning_rate: float = 2e-4
    lora_r: int = 64
    lora_alpha: int = 128
    lora_dropout: float = 0.05
    max_seq_length: int = 1024
    quant_bits: int = 4
    seed: int = 20260301
    target_modules: tuple[str, ...] = field(
        default_factory=lambda: (
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        )
    )


def _import_heavy():
    """Lazy-import the ML stack so this module is importable on CPU."""
    try:
        import bitsandbytes
        import datasets
        import peft
        import torch
        import transformers
        import trl
    except ImportError as exc:
        raise SystemExit(
            "QLoRA training needs: torch, transformers, peft, bitsandbytes, "
            "datasets, trl. Run `uv pip install '.[train]'` on a GPU host "
            "before invoking `mesh_silos train qlora`."
        ) from exc
    return torch, transformers, peft, bitsandbytes, datasets, trl


def _format_messages(messages: list[dict]) -> str:
    """Concatenate chat messages into the Mistral / EuroLLM format."""
    out = []
    for m in messages:
        role = m["role"]
        content = m["content"]
        if role == "system":
            out.append(f"<s>[INST] {content}\n")
        elif role == "user":
            out.append(f"{content} [/INST]")
        elif role == "assistant":
            out.append(f" {content}</s>")
    return "".join(out)


def train_qlora(cfg: QLoRAConfig, *, progress: Optional[callable] = None) -> dict:
    """Run QLoRA fine-tuning and save the LoRA adapter under cfg.output_dir.

    Returns a small summary dict (training loss, steps, elapsed).
    Raises SystemExit with a helpful message if the GPU/ML stack is missing.
    """
    torch, transformers, peft, bnb, datasets, trl = _import_heavy()
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    (cfg.output_dir / "config.json").write_text(
        json.dumps({k: (str(v) if isinstance(v, Path) else v) for k, v in cfg.__dict__.items()}, indent=2)
    )

    if progress:
        progress("loading base model in 4-bit")

    bnb_config = bnb.BitsAndBytesConfig(
        load_in_4bit=(cfg.quant_bits == 4),
        load_in_8bit=(cfg.quant_bits == 8),
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
        bnb_4bit_quant_type="nf4",
    )

    tokenizer = transformers.AutoTokenizer.from_pretrained(cfg.base_model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model = transformers.AutoModelForCausalLM.from_pretrained(
        cfg.base_model,
        quantization_config=bnb_config,
        device_map="auto",
        torch_dtype=torch.bfloat16,
    )
    model.config.use_cache = False
    model = peft.prepare_model_for_kbit_training(model)

    lora_cfg = peft.LoraConfig(
        r=cfg.lora_r,
        lora_alpha=cfg.lora_alpha,
        lora_dropout=cfg.lora_dropout,
        bias="none",
        task_type=peft.TaskType.CAUSAL_LM,
        target_modules=list(cfg.target_modules),
    )
    model = peft.get_peft_model(model, lora_cfg)

    raw = datasets.load_dataset("json", data_files=str(cfg.dataset_path), split="train")

    def _format(ex):
        ex["text"] = _format_messages(ex["messages"])
        return ex

    raw = raw.map(_format, remove_columns=[c for c in raw.column_names if c != "text"])

    if progress:
        progress(f"training on {len(raw)} examples for {cfg.epochs} epoch(s)")

    trainer = trl.SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=raw,
        dataset_text_field="text",
        max_seq_length=cfg.max_seq_length,
        packing=True,
        args=transformers.TrainingArguments(
            output_dir=str(cfg.output_dir),
            num_train_epochs=cfg.epochs,
            per_device_train_batch_size=cfg.batch_size,
            gradient_accumulation_steps=cfg.gradient_accumulation_steps,
            learning_rate=cfg.learning_rate,
            bf16=True,
            save_strategy="epoch",
            logging_steps=10,
            seed=cfg.seed,
            report_to=[],  # disable wandb / tb
            gradient_checkpointing=True,
        ),
    )

    trainer.train()

    if progress:
        progress(f"saving LoRA adapter to {cfg.output_dir}")
    model.save_pretrained(cfg.output_dir)
    tokenizer.save_pretrained(cfg.output_dir)

    return {
        "base_model": cfg.base_model,
        "adapter_dir": str(cfg.output_dir),
        "examples": len(raw),
        "epochs": cfg.epochs,
    }
