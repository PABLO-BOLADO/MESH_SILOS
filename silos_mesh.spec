# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the SILOS single-binary installer.

Produces ``dist/silos`` (POSIX) / ``dist/silos.exe`` (Windows) — a
single file that, when double-clicked, boots the FastAPI backend
on 127.0.0.1 and opens the UI in the default browser.

Usage::

  pyinstaller silos_mesh.spec --clean --noconfirm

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
    "silos_mesh",
    "backend",
    "silos_mesh.cli",
    "silos_mesh.launcher",
    "silos_mesh.compliance.generators",
    "silos_mesh.slm.reasoner",
    "silos_mesh.slm.train.dataset",
    "silos_mesh.matching.workers.semantic_worker",
    "backend.auth",
    "backend.errors",
    "backend.jobs",
    "backend.state",
    # Connectors
    "silos_mesh.connectors.csv_connector",
    "silos_mesh.connectors.json_connector",
    "silos_mesh.connectors.parquet_connector",
    "silos_mesh.connectors.sqlite_connector",
    "silos_mesh.connectors.xlsx_connector",
    "silos_mesh.connectors.sqlalchemy_connector",
    "silos_mesh.connectors.cloud",
    # Workers
    "silos_mesh.matching.workers.identifier_worker",
    "silos_mesh.matching.workers.distribution_worker",
    "silos_mesh.matching.workers.temporal_worker",
    "silos_mesh.matching.workers.lateral_worker",
    "silos_mesh.matching.workers.structural_worker",
    "silos_mesh.matching.workers.embedding_worker",
    "silos_mesh.matching.workers.semantic_worker",
    # Profilers + security
    "silos_mesh.profilers.streaming",
    "silos_mesh.profilers.reservoir",
    "silos_mesh.profilers.cache",
    "silos_mesh.security.air_gap",
    "silos_mesh.compliance.signed_audit_log",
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
    ["silos_mesh/__main__.py"],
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
    name="silos_mesh",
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
