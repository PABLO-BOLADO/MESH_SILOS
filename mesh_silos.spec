# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the MESH_SILOS single-binary installer.

Produces ``dist/silos`` (POSIX) / ``dist/silos.exe`` (Windows) — a
single file that, when double-clicked, boots the FastAPI backend
on 127.0.0.1 and opens the UI in the default browser.

Usage::

  pyinstaller mesh_silos.spec --clean --noconfirm

The spec bundles:

  * The ``silos`` Python package.
  * The ``backend`` FastAPI app.
  * Every Python dependency in ``pyproject.toml [all]``.
  * The Next.js static export at ``frontend/out/`` (built with
    ``npm run build && npm run export``).
  * The default ``fixture.json`` so ``mesh_silos verify`` works out of
    the box on first run.
  * ``llama_cpp`` Python bindings (the GGUF inference engine).
  * The bundled EuroLLM GGUF model at ``models/`` if present.
    (Run ``mesh_silos model download`` once before building if you want
    the model baked into the binary. Otherwise the operator runs
    ``mesh_silos model download`` on first launch.)
"""

from pathlib import Path
import os
import sys

block_cipher = None
# `SPECPATH` is the directory holding this file — the repository root. The
# `.parent` that used to be here pointed one level *above* the repository, so
# `frontend_out` did not exist, the `if frontend_out.exists()` guard below
# skipped the UI in silence, the `models/*.gguf` glob matched nothing, and
# `datas` then failed outright on `LICENSE` (measured: "Unable to find
# '...\Escritorio\LICENSE'"). A binary built from that spec would have served
# an API with no interface attached — and it was never noticed because the
# build had never been run.
REPO = Path(os.path.abspath(SPECPATH))
frontend_out = REPO / "frontend" / "out"

# Collect every runtime dep so PyInstaller knows to bundle them.
hiddenimports = [
    "mesh_silos",
    "mesh_silos.backend",
    "mesh_silos.cli",
    "mesh_silos.launcher",
    "mesh_silos.compliance.generators",
    "mesh_silos.slm.reasoner",
    "mesh_silos.slm.train.dataset",
    "mesh_silos.matching.workers.semantic_worker",
    "mesh_silos.backend.auth",
    "mesh_silos.backend.errors",
    "mesh_silos.backend.jobs",
    "mesh_silos.backend.state",
    # Connectors
    "mesh_silos.connectors.csv_connector",
    "mesh_silos.connectors.json_connector",
    "mesh_silos.connectors.parquet_connector",
    "mesh_silos.connectors.sqlite_connector",
    "mesh_silos.connectors.xlsx_connector",
    "mesh_silos.connectors.sqlalchemy_connector",
    "mesh_silos.connectors.cloud",
    # Workers
    "mesh_silos.matching.workers.identifier_worker",
    "mesh_silos.matching.workers.distribution_worker",
    "mesh_silos.matching.workers.temporal_worker",
    "mesh_silos.matching.workers.lateral_worker",
    "mesh_silos.matching.workers.structural_worker",
    "mesh_silos.matching.workers.embedding_worker",
    "mesh_silos.matching.workers.semantic_worker",
    # Profilers + security
    "mesh_silos.profilers.streaming",
    "mesh_silos.profilers.reservoir",
    "mesh_silos.profilers.cache",
    "mesh_silos.security.air_gap",
    "mesh_silos.compliance.signed_audit_log",
    # 3rd-party runtime
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "fastapi",
    "starlette",
    "starlette.staticfiles",
    "pydantic",
    "pydantic.main",
    "pydantic.fields",
    "pydantic._internal",
    "openpyxl",
    "pyarrow",
    "yaml",
    "sqlalchemy",
    "sqlalchemy.engine",
    "sqlalchemy.dialects.sqlite",
    "argon2",
    "argon2.exceptions",
    "cryptography",
    # GGUF inference engine (in-process model loading)
    "llama_cpp",
    "llama_cpp.llama",
    "llama_cpp.llama_cpp",
]

datas = []
if frontend_out.exists():
    datas.append((str(frontend_out), "frontend/out"))
datas.append((str(REPO / "LICENSE"), "."))

# The GGUF model is bundled only when $MESH_BUNDLE_MODEL is set, and that is a
# reversal recorded rather than a silent one. It used to be automatic, which
# made a ~1 GB model part of a binary that had never been built: measured, the
# single file in `models/` is 996.7 MB, so the executable would be ~1.1 GB, every
# build would copy a gigabyte, and every download of the installer would be
# dominated by a model that only does anything when the operator opts into the
# local LLM ([llm] extra AND `--with-llm`/`$MESH_LLM_ENABLED`). The offline story
# does not depend on embedding it: `mesh_silos model download` fetches it, and a
# GGUF dropped next to the binary is found by the same search path.
#
# Set MESH_BUNDLE_MODEL=1 for a genuinely self-contained, self-contained-by-
# construction build (an air-gapped site that cannot fetch it later).
if (os.environ.get("MESH_BUNDLE_MODEL") or "").strip() not in ("", "0", "false", "no"):
    models_dir = REPO / "models"
    for gguf in models_dir.glob("*.gguf"):
        datas.append((str(gguf), "models"))

a = Analysis(
    ["mesh_silos/__main__.py"],
    pathex=[str(REPO)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter", "test", "tests", "pytest", "_pytest",
        "unittest", "sphinx", "IPython",
        "matplotlib", "PIL", "notebook",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="mesh_silos",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    # console=False: this is the "it is a program, not a web page" half of the
    # packaging, and it is why `mesh_silos/launcher.py` tees stdout/stderr to a
    # log file whenever `sys.frozen` is true. Without that tee this line would
    # throw away the only evidence a failed start leaves.
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)

# The same product, with a console. Two executables from one specification,
# because one binary cannot be both:
#
# * `mesh_silos.exe` — windowed. Double-click opens an application window; there
#   is no terminal flashing up beside it, which is the whole point of shipping a
#   program rather than "a website you happen to be hosting". Its output goes to
#   %LOCALAPPDATA%\MESH_SILOS\logs\mesh_silos.log.
# * `mesh_silos-cli.exe` — console. For a terminal, a script, a scheduled task.
#   Measured: `mesh_silos.exe --version` printed **nothing** on a console build
#   with `console=False`, because the process is detached from the terminal. A
#   tool that silently produces no output is worse than one that errors.
#
# Both are the same `mesh_silos/__main__.py`, so neither can drift from the
# other's behaviour.
exe_cli = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="mesh_silos-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)
