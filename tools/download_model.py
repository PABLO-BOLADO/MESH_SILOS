"""Download the default European reasoning model in-process.

The orchestrator ships **without** the weights by default (EUPL-1.2
permits this, and the weights are ~1 GB). To get a working
semantic reasoner, the operator runs::

    silos model download

This command pulls ``EuroLLM-1.7B-Instruct.Q4_K_M.gguf`` from
``QuantFactory/EuroLLM-1.7B-Instruct-GGUF`` (Apache-2.0) and saves
it under ``./models/``.

The model is the smallest viable European reasoning model. ~1.05 GB
on disk, runs on any 8 GB-RAM corporate laptop via llama-cpp's
pure-CPU backend. No DeepSeek, no Qwen, no US closed-source model.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


REPO_ID = os.environ.get("SILOS_LLM_REPO",
                         "QuantFactory/EuroLLM-1.7B-Instruct-GGUF")
FILENAME = os.environ.get("SILOS_LLM_FILENAME",
                          "EuroLLM-1.7B-Instruct.Q4_K_M.gguf")
LOCAL_DIR = Path(os.environ.get("SILOS_LLM_LOCAL_DIR", "./models"))


def download() -> Path:
    """Download the model file, return the on-disk path.

    Skips the download if the file is already present.
    """
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    target = LOCAL_DIR / FILENAME
    if target.is_file() and target.stat().st_size > 100_000_000:
        print(f"[model] already present: {target} ({target.stat().st_size // 1024 // 1024} MB)",
              file=sys.stderr)
        return target

    # Lazy import — huggingface_hub is an optional dep, only needed
    # to *download* the model. Inference never needs it.
    from huggingface_hub import hf_hub_download

    print(f"[model] downloading {REPO_ID}/{FILENAME} -> {target}", file=sys.stderr)
    print("[model] (this is a one-time ~1 GB download)", file=sys.stderr)
    cached = hf_hub_download(
        repo_id=REPO_ID,
        filename=FILENAME,
        local_dir=str(LOCAL_DIR),
        local_dir_use_symlinks=False,
    )
    # hf_hub_download places the file under local_dir/<filename>.
    actual = Path(cached)
    if not target.exists():
        target.write_bytes(actual.read_bytes())
        try:
            actual.unlink()
        except OSError:
            pass
    print(f"[model] downloaded: {target} ({target.stat().st_size // 1024 // 1024} MB)",
          file=sys.stderr)
    return target


if __name__ == "__main__":
    p = download()
    print(p)