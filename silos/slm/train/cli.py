"""``silos train`` — CLI for the SLM training pipeline.

Subcommands:

  silos train dataset --weave PATH [--out DIR] [--per-label N]
      Build an SFT dataset from a weave.json produced by `silos verify`.

  silos train qlora --base-model MODEL --dataset PATH --adapter PATH
      Run QLoRA fine-tuning (needs GPU + ML stack).

  silos train merge --base-model MODEL --adapter PATH --gguf PATH
      Merge LoRA into the base model and quantise to GGUF.

  silos train all --base-model MODEL --weave PATH --out DIR
      Convenience: dataset -> qlora -> merge.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _cmd_dataset(args) -> int:
    from silos.matching.evidence_graph import EvidenceGraph
    from silos.slm.train.dataset import build_dataset

    weave_path = Path(args.weave)
    if not weave_path.exists():
        print(f"[train] weave.json not found at {weave_path}", file=sys.stderr)
        return 2
    graph = EvidenceGraph.from_json_file(weave_path)
    out = Path(args.out)
    stats = build_dataset(graph, out, target_per_label=args.per_label)
    print(f"[train] wrote {stats.total} SFT examples to {out}/dataset.jsonl")
    print(f"[train] class distribution: {stats.per_label}")
    return 0


def _cmd_qlora(args) -> int:
    from silos.slm.train.qlora import QLoRAConfig, train_qlora
    cfg = QLoRAConfig(
        base_model=args.base_model,
        dataset_path=Path(args.dataset),
        output_dir=Path(args.adapter),
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.lr,
        lora_r=args.lora_r,
    )
    summary = train_qlora(cfg)
    print(f"[train] done: {summary}")
    return 0


def _cmd_merge(args) -> int:
    from silos.slm.train.merge import MergeConfig, merge_lora, quantize_gguf
    cfg = MergeConfig(
        base_model=args.base_model,
        adapter_dir=Path(args.adapter),
        merged_dir=Path(args.merged),
        gguf_out=Path(args.gguf),
        quant=args.quant,
    )
    merged = merge_lora(cfg)
    out = quantize_gguf(cfg)
    if out:
        print(f"[train] merged GGUF: {out}")
    else:
        print(f"[train] merged HF model: {merged}")
        print(f"[train] (run llama-quantize manually on {merged} to produce GGUF)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="silos train", description="SLM training pipeline (QLoRA + slim + merge).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # dataset
    p = sub.add_parser("dataset", help="Build an SFT dataset from a weave.json")
    p.add_argument("--weave", required=True, help="Path to weave.json from `silos verify`")
    p.add_argument("--out", default="./out/train", help="Output directory")
    p.add_argument("--per-label", type=int, default=1000, help="Target examples per verdict class")
    p.set_defaults(func=_cmd_dataset)

    # qlora
    p = sub.add_parser("qlora", help="Run QLoRA fine-tuning (needs GPU)")
    p.add_argument("--base-model", required=True, help="HF model id, e.g. OpenEuroLLM-1B-Instruct")
    p.add_argument("--dataset", required=True, help="Path to dataset.jsonl")
    p.add_argument("--adapter", required=True, help="Output directory for LoRA adapter")
    p.add_argument("--epochs", type=int, default=2)
    p.add_argument("--batch-size", type=int, default=4)
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--lora-r", type=int, default=64)
    p.set_defaults(func=_cmd_qlora)

    # merge
    p = sub.add_parser("merge", help="Merge LoRA + quantize to GGUF")
    p.add_argument("--base-model", required=True)
    p.add_argument("--adapter", required=True)
    p.add_argument("--merged", default="./out/train/merged")
    p.add_argument("--gguf", default="./out/train/silos-slm-Q4_K_M.gguf")
    p.add_argument("--quant", default="Q4_K_M",
                   choices=["Q2_K", "Q3_K_S", "Q4_0", "Q4_K_M", "Q5_0", "Q5_K_M", "Q6_K", "Q8_0"])
    p.set_defaults(func=_cmd_merge)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())