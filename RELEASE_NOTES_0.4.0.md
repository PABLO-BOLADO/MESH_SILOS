# MESH_SILOS 0.4.0 — Self-contained, no external model server

Released: 2026-09-16 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

The headline change in 0.4.0: **everything runs in a single Python
process**. No more external `llama-server`, no more shell-outs to
`llama-quantize`, no more HTTP between the orchestrator and the model.

---

## Why this release exists

Before 0.4.0 the MESH_SILOS semantic reasoner talked to a separate
`llama.cpp` HTTP server. That meant:

* Two processes to manage (orchestrator + server).
* A separate dependency to install on every laptop.
* Network sockets, even on `127.0.0.1`, that the air-gap guard had
  to whitelist.
* A `convert_hf_to_gguf.py` shell-out for the QLoRA merge step.
* A `llama-quantize` binary for re-quantization.

None of that is acceptable for a "single-binary, double-click to run"
deployment (master-prompt §10).

0.4.0 collapses the whole stack into **one Python process** with
in-process llama.cpp inference.

---

## What's new

### In-process GGUF inference (`llama-cpp-python`)

* `mesh_silos/slm/reasoner.py` now uses `llama_cpp.Llama` directly — no
  HTTP, no `urllib.request`, no socket.
* The model loads lazily on first `reason()` call (~1 s on a
  corporate laptop) and stays resident in the same process.
* Chat template rendering for the European model family
  (`system\n…\nuser\n…\nassistant\n`) is done in Python — no
  dependency on llama-cpp-python's auto-template, which doesn't match
  EuroLLM's tokens.
* Output parser is now robust to small-model rambling: it tries the
  strict `VERDICT:` field first, then falls back to a
  sentence-level Spanish heuristic, then to `UNCERTAIN` so the
  orchestrator keeps the pair as `CANDIDATE_LIKELY` (no silent
  promotion to MATCH).
* Verified end-to-end with the real model:
  * Model loaded in 1.2 s.
  * Inference latency: 0.4-3.2 s per pair (small 1.7B model).
  * Parser correctly classifies `iban vs prima → NO`.

### Self-contained model download

* `mesh_silos model download` — one-shot ~1 GB pull of
  `EuroLLM-1.7B-Instruct.Q4_K_M.gguf` from
  `QuantFactory/EuroLLM-1.7B-Instruct-GGUF` via the
  `huggingface_hub` SDK. **This is the only network call in
  MESH_SILOS.** Everything else is air-gap safe; download requires
  `$MESH_ALLOW_NETWORK=1`.
* `mesh_silos model info` — shows the resolved model path, file existence
  and in-process health check (loads the model + reports `True`).
* Default path resolver now picks `EuroLLM-1.7B-Instruct.Q4_K_M.gguf`
  first, with `OpenEuroLLM-1B-Instruct.Q4_K_M.gguf` kept as a
  fallback for older projects.

### Pure-Python HF → GGUF + re-quantization

* New `mesh_silos/slm/train/hf2gguf.py` converts a HuggingFace
  LlamaForCausalLM model to a F16 GGUF in pure Python via the
  `gguf` package. Supports Llama / Mistral / EuroLLM / OpenEuroLLM
  (same architecture, same tensor names).
* `mesh_silos/slm/train/merge.py` no longer shell-outs to
  `convert_hf_to_gguf.py` or `llama-quantize`. It folds LoRA via
  `peft.merge_and_unload`, converts HF → F16 GGUF, then re-quantizes
  to `Q4_K_M` / `Q5_K_M` / `Q8_0` via the `gguf` package — all
  in-process.

### PyInstaller single-binary bundle

* `mesh_silos.spec` now bundles the GGUF model (`models/*.gguf`) when
  present, plus the `llama_cpp` Python bindings.
* The reasoner resolves the model from `sys._MEIPASS/models/` first,
  so the PyInstaller-built binary runs offline out-of-the-box.

---

## Files

```
mesh_silos/slm/
  reasoner.py        # in-process llama-cpp-python wrapper
  train/
    hf2gguf.py       # NEW: pure-Python HF → F16 GGUF
    merge.py         # rewritten: pure-Python merge + quantize
    qlora.py         # unchanged
    dataset.py       # unchanged
tools/download_model.py  # NEW: pulls EuroLLM-1.7B Q4_K_M via HF SDK
mesh_silos.spec           # updated: bundles llama_cpp + GGUF
pyproject.toml       # adds [reasoner] and [train] extras
mesh_silos/cli.py         # new ``mesh_silos model download`` / ``mesh_silos model info``
```

---

## Tests

```
242 → 242 tests passing in 22.5 s · 88 % coverage
  + 6 new reasoner tests (in-process wrapper)
  + 2 new factory tests (make_default_reasoner)
tools/audit.py → 4/4 OK
```

---

## What the user now sees

```console
$ mesh_silos model info
model_path = ./models/EuroLLM-1.7B-Instruct.Q4_K_M.gguf
exists     = True
health     = True

$ mesh_silos weave --out out/weave.json
[orchestrator] loaded 6 silos, 7 workers, semantic reasoner…
[reasoner] GGUF loaded: 1.7B params, Q4_K_M
[weave] wrote out/weave.json (29 MATCH pairs, 134 CANDIDATE_LIKELY)
```

One process, no server, no shell-outs, ~1 GB on disk for the model.

---

## Upgrade notes

* **No action required** if you were on 0.3.0 and didn't use the
  reasoner (the orchestrator falls back to `DisabledReasoner`).
* If you want the semantic reasoner, run `mesh_silos model download`
  once. Requires `$MESH_ALLOW_NETWORK=1`. After that, everything
  is offline.
* `pyproject.toml` adds two new optional groups:
  `pip install silos[reasoner]` for the inference stack,
  `pip install silos[train]` for the QLoRA + slim pipeline.
* `silos[embeddings]` now requires `llama-cpp-python>=0.3`.

## Roadmap (post-0.4.0)

* 0.5.0 — built binary release via `tools/build_installer.*`.
* 0.6.0 — actual QLoRA fine-tune run on a real dataset + bake into
  the binary as the default `silos-slm.Q4_K_M.gguf`.
* 0.7.0 — multi-tenant backend (gRPC + Redis).

— The MESH_SILOS team
