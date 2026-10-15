# Baked engine + model

This directory is where a **release build** bakes the GGUF inference engine
(and, optionally, the model weights) **into the installed program**, so a
`pip install` or a copied folder runs the local reasoner with nothing else
installed.

At build time run:

```bash
python tools/vendor_llm_engine.py                 # engine only (~12 MB)
python tools/vendor_llm_engine.py --model path/to/model.gguf   # + weights
```

That copies:

* `vendor/llama_cpp/` — the `llama_cpp` runtime (pure-Python ctypes binding
  over `lib/*` shared libraries). No compiler is involved: upstream ships
  `py3-none-<platform>` wheels. Vendoring it makes the engine part of MESH_SILOS
  instead of a separate package. It **keeps the name `llama_cpp`** because its
  internal imports are absolute; the loader prepends `vendor/` to `sys.path`.
* `model/` — an optional GGUF. If present, the reasoner's default path
  resolver finds it without `mesh_silos model download`.

Both are gitignored (see `.gitignore`) — they are build artefacts, not source.

`load_llama_class()` in `__init__.py` prefers the baked engine so a
self-contained build never picks up a different `llama_cpp` from
`site-packages`. When neither is present, the reasoner degrades cleanly to
`ReasonerUnavailable` and MESH_SILOS runs rules-only.
