# The GGUF engine: how the local reasoner is carried inside MESH_SILOS

MESH_SILOS runs its semantic reasoner **in-process**, via llama.cpp, with no server,
no sidecar and no network. This document explains how that engine reaches the
process, how to **bake it into a build**, and why it works the same on Windows,
Linux and macOS.

## Two ways the engine arrives

| Mode | What it is | Needs |
| --- | --- | --- |
| **Installed** | the `llama-cpp-python` wheel from the `[llm]` extra | nothing else — it is a `py3-none-<platform>` ctypes wheel, **no compiler** |
| **Baked** | the engine vendored *inside* the package under `mesh_silos/slm/engine/vendor/` | nothing at all — the program carries it |

`mesh_silos/slm/engine/__init__.py` is the seam. `load_llama_class()` returns a
`Llama` class, preferring the **baked** copy and falling back to the installed
dependency. It imports nothing at module scope, so the rest of MESH_SILOS —
connectors, weave, compliance — runs on a host with no engine at all, and the
reasoner degrades to `ReasonerUnavailable`.

## Why baking is cheap (the engine is ~6 MB, not a gigabyte)

`llama-cpp-python` 0.3.x is **not** a compiled CPython extension. It is a
pure-Python ctypes binding over a handful of shared libraries. Measured on the
maintainer host:

| Piece | Windows | Equivalent elsewhere |
| --- | --- | --- |
| core | `llama.dll` 3.2 MB | `libllama.so` / `libllama.dylib` |
| multimodal | `mtmd.dll` 1.4 MB | `libmtmd.*` |
| CPU back-end | `ggml-cpu.dll` 1.0 MB | `libggml-cpu.*` |
| base | `ggml-base.dll` 0.6 MB | `libggml-base.*` |
| dispatch | `ggml.dll` 0.06 MB | `libggml.*` |
| **unpacked package** | **~11–12 MB** | similar |

The heavy part was never the engine — it is the **model**: a 1.7 B Q4 GGUF is
~1 GB. So "bake the engine in" is genuinely ultralight; baking the *weights* is
a separate, opt-in choice.

## Bake it

```bash
python tools/vendor_llm_engine.py                       # engine only (~12 MB)
python tools/vendor_llm_engine.py --model m.gguf        # engine + weights
python tools/vendor_llm_engine.py --clean               # remove what it baked
```

It copies the installed `llama_cpp` package into
`mesh_silos/slm/engine/vendor/llama_cpp/` (and a GGUF into `.../engine/model/`).
Both are gitignored and declared as package data, so a wheel or standalone
folder built afterwards ships a program whose reasoner works with nothing else
installed.

For the standalone folder, the builder does it for you:

```bash
python tools/build_standalone.py --with-slm --slm-model path/to/model.gguf
```

## Cross-platform: one bake per OS/arch

The vendored tree is **platform-specific** — Windows `*.dll`, Linux `*.so`,
macOS `*.dylib` — and the upstream wheel is tagged `py3-none-<platform>`. So:

* bake **on the platform you are shipping to**;
* one baked artefact per OS/arch (the engine is Python-version *agnostic*:
  `py3-none-…`);
* the loader itself is platform-neutral: it puts `vendor/` at the front of
  `sys.path`, and llama.cpp finds its own libraries relative to the package it
  was imported from — the vendored one.

There is no hosted CI. Bake and verify on the platform you are shipping to: run
`python tools/vendor_llm_engine.py` and then `python tools/_verify_baked_engine.py`
on **ubuntu, macos and windows** to prove the vendored copy is the one that
loads and its shared libraries resolve (importing `llama_cpp` is what opens
them). No model is downloaded; `--model` runs a real inference when a fixture is
present.

## The trap: the vendored package must keep the name `llama_cpp`

The package's own modules import each other **absolutely**
(`from llama_cpp._ctypes_extensions import …`). A copy placed under any other
name therefore only *appears* self-contained while the real package is also
installed — its internals silently resolve to `site-packages`.

Measured 2026-10-15: with the dependency blocked and the copy renamed, the
vendored `__init__` still ran `import llama_cpp` and failed. That is why the
loader **prepends `vendor/` to `sys.path` and imports `llama_cpp`**, and drops
any already-imported `llama_cpp.*` submodules first, so every absolute import
reaches the baked copy. The test `tests/unit/test_slm_engine.py::TestLoadLlamaClass`
pins this without needing a real engine.

## What the reasoner actually is (and is not)

The engine runs a **1.7 B EuroLLM on CPU**, in the same process. It is a
**tie-breaker over two columns** with ≤5 sampled values each — it never sees a
table or a database, so its prompt is ~1–2 k tokens. It is **off by default**
(`--with-llm` / `MESH_LLM_ENABLED=1`; `MESH_LLM_DISABLED=1` is the
kill-switch). The engine is one thing; the model is another; and the reasoner
being deterministic-by-default is a third. See `docs/PERFORMANCE.md` for the
measured load/inference times and the context facts.
