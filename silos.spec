# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the SILOS single-binary installer.

Produces ``dist/silos`` (POSIX) / ``dist/silos.exe`` (Windows) — a
single file that, when double-clicked, boots the FastAPI backend
on 127.0.0.1 and opens the UI in the default browser.

Usage::

  pyinstaller silos.spec --clean --noconfirm

The spec bundles:

  * The ``silos`` Python package.
  * The ``backend`` FastAPI app.
  * Every Python dependency in ``pyproject.toml [all]``.
  * The Next.js static export at ``frontend/out/`` (built with
    ``npm run build && npm run export``).
  * The default ``fixture.json`` so ``silos verify`` works out of
    the box on first run.
  * ``llama_cpp`` Python bindings (the GGUF inference engine).
  * The bundled EuroLLM GGUF model at ``models/`` if present.
    (Run ``silos model download`` once before building if you want
    the model baked into the binary. Otherwise the operator runs
    ``silos model download`` on first launch.)
"""

from pathlib import Path
import os
import sys

block_cipher = None
REPO = Path(os.path.abspath(SPECPATH)).parent
frontend_out = REPO / "frontend" / "out"

# Collect every runtime dep so PyInstaller knows to bundle them.
hiddenimports = [
    "silos",
    "backend",
    "silos.cli",
    "silos.launcher",
    "silos.compliance.generators",
    "silos.slm.reasoner",
    "silos.slm.train.dataset",
    "silos.matching.workers.semantic_worker",
    "backend.auth",
    "backend.errors",
    "backend.jobs",
    "backend.state",
    # Connectors
    "silos.connectors.csv_connector",
    "silos.connectors.json_connector",
    "silos.connectors.parquet_connector",
    "silos.connectors.sqlite_connector",
    "silos.connectors.xlsx_connector",
    "silos.connectors.sqlalchemy_connector",
    "silos.connectors.cloud",
    # Workers
    "silos.matching.workers.identifier_worker",
    "silos.matching.workers.distribution_worker",
    "silos.matching.workers.temporal_worker",
    "silos.matching.workers.lateral_worker",
    "silos.matching.workers.structural_worker",
    "silos.matching.workers.embedding_worker",
    "silos.matching.workers.semantic_worker",
    # Profilers + security
    "silos.profilers.streaming",
    "silos.profilers.reservoir",
    "silos.profilers.cache",
    "silos.security.air_gap",
    "silos.compliance.signed_audit_log",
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
# Bundle the GGUF model if present so the binary runs offline out-of-the-box.
models_dir = REPO / "models"
for gguf in models_dir.glob("*.gguf"):
    datas.append((str(gguf), "models"))

a = Analysis(
    ["silos/__main__.py"],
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
    name="silos",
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
