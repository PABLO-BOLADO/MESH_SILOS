"""Build a standalone MESH_SILOS: one folder, no Python, no pip, no Docker, no network.

KISS, in the military sense: the operator unzips one folder, double-clicks
one file, and the product works. No interpreter to install, no packages to
resolve, no service to start, no container engine to run. Everything the
program needs to do its job is inside the folder, and nothing else is.

What "everything it needs" means, deliberately

The product's whole job is local: read silos (CSV/TSV/JSON/Parquet/SQLite/
XLSX/Excel, and SQL databases through SQLAlchemy), weave them, write the
artefacts and the audit trail, serve the UI. The dependencies that do that
are the ones in ``pyproject.toml [project.dependencies]`` — pyarrow, PyYAML,
SQLAlchemy, argon2-cffi, cryptography, openpyxl, fastapi, starlette,
pydantic, uvicorn — plus ``pypdf`` for PDF intake (pure Python, small).

Deliberately NOT bundled, because KISS is also about what you leave out:

  * ``cloud`` (snowflake/bigquery/databricks) - multi-hundred-MB SDK trees
    for warehouses a local operator does not have. The connector degrades to
    a clear message naming the extra if one is ever needed.
  * ``llm`` (llama-cpp-python) - **and the reason used to be wrong here.** This
    docstring said it "publishes no wheels, so it cannot be bundled from a build
    machine without a C/C++ toolchain". It does publish wheels: ``0.3.36`` is
    installed in this project's own venv on a machine with **no MSVC and no
    C/C++ toolchain at all** `[M]`, which is the same fact ``pyproject.toml``
    records next to the ``llm`` extra. The real reason to leave it out is the
    one that survives measurement: it is a native library (**11.7 MB**, 49
    files) plus a GGUF model that is not in the wheel, and a folder bundle that
    carried a model would be a different product with a different update story.
    ``mesh_silos reasoner`` names the extra when it is absent.
  * ``train`` (torch/bitsandbytes) - GPU-only authoring path, multi-GB.
  * ``ocr`` (pytesseract) - needs the Tesseract *binary* on the machine,
    which a folder cannot carry. OCR is the one capability a folder bundle
    cannot promise, so it is not claimed.
  * ``mssql`` (pyodbc) - same class as ``ocr``: the wheel installs, but reaching
    SQL Server needs a **system ODBC driver** that neither pip nor a zip file can
    put on the host. ``oracle`` and ``trino`` are *not* excluded for this reason
    and are pure-Python/self-contained; they are simply not prerequisites of the
    local job a bundle exists to serve.

This script asserts that exclusion (see ``FORBIDDEN``) rather than trusting
it, and prints the size and the heaviest packages, because "minimal
resources" should be a number you can read, not an adjective.

How it builds

``uv`` fetches a relocatable CPython into a scratch dir; the tree is copied
to ``<out>/runtime`` and the wheel plus extras are installed *into* it
(``--break-system-packages``, correct for a dedicated runtime image). The
result is self-contained: the runtime's ``sys.prefix`` is its own folder,
so the whole thing can be moved or zipped and still runs.

Run:  python tools/build_standalone.py
      python tools/build_standalone.py --zip
Env:  MESH_STANDALONE_PYTHON   override the runtime version (default 3.12)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: The extra packages bundled beyond the wheel's own dependencies. pypdf is
#: pure Python and small; it is the only extra whose cost is justified for
#: the core job. Everything else degrades with a message naming the extra.
DEFAULT_EXTRAS = ("pypdf>=5.0",)

#: Import names that must NOT be present. If one shows up, the bundle is not
#: minimal and the build fails rather than shipping a fat, over-claiming folder.
#: Top-level names only: ``find_spec`` on a dotted name imports its parent, so
#: probing ``google.cloud`` would raise when ``google`` is simply absent.
FORBIDDEN = ("torch", "snowflake", "google", "databricks", "llama_cpp",
             "bitsandbytes", "transformers")

#: stdlib globals that must be present and importable in the shipped runtime.
PROBE_IMPORTS = ("fastapi", "uvicorn", "pyarrow", "openpyxl", "sqlalchemy",
                 "cryptography", "argon2", "yaml", "pydantic", "starlette",
                 "pypdf", "mesh_silos", "mesh_silos.backend")


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict | None = None,
         timeout: int = 3600) -> tuple[int, str]:
    r = subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None,
                       env=env, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _fail(msg: str) -> int:
    print(f"[standalone] FAIL: {msg}", file=sys.stderr)
    return 1


def _version() -> str:
    text = (REPO / "mesh_silos" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("cannot read __version__ from mesh_silos/__init__.py")
    return m.group(1)


def _dir_size_mb(path: Path) -> float:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) / 1024 / 1024


def _site_packages(runtime: Path) -> Path:
    """site-packages for an assembled runtime (Windows: Lib, POSIX: lib)."""
    sp = runtime / "Lib" / "site-packages"
    if sp.exists():
        return sp
    picked = sorted(runtime.glob("lib/python*/site-packages"))
    return picked[0] if picked else sp


def _ui_staged() -> bool:
    out = REPO / "mesh_silos" / "frontend" / "out"
    return all((out / r).exists() for r in
               ("index.html", "login/index.html", "map/index.html", "_next/static"))


def _find_runtime_python(runtime: Path) -> Path | None:
    # Two layouts reach here: the provisioned tree (pyroot/cpython-*/
    # python.exe) and the assembled runtime, where that directory's
    # *contents* were copied so python.exe sits at the root (Windows) or
    # bin/ (POSIX). Check the direct children first, then the nested glob.
    for direct in (runtime / "python.exe", runtime / "bin" / "python3",
                   runtime / "bin" / "python"):
        if direct.exists():
            return direct
    for pat in ("*/python.exe", "*/bin/python3", "*/bin/python"):
        found = sorted(runtime.glob(pat))
        if found:
            return found[0]
    return None


def _http_get(url: str, timeout: float = 5.0) -> tuple[int | None, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except Exception:
        return None, b""


def _wait_ready(py: Path, port: int, env: dict, deadline: float = 60.0) -> bool:
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        status, _ = _http_get(f"http://127.0.0.1:{port}/healthz", timeout=2.0)
        if status == 200:
            return True
        time.sleep(0.3)
    return False


def _write_launchers(out: Path, version: str, *, with_slm: bool = False) -> None:
    if with_slm:
        slm_line = (
            "  Incluye: el motor SLM (razonador local) integrado, listo sin\n"
            "  instalar nada mas."
        )
    else:
        slm_line = (
            "  NO incluye: el motor SLM ni modelos de lenguaje locales. Se\n"
            "  anaden compilando la carpeta con  --with-slm ."
        )
    bat = f"""@echo off
REM MESH_SILOS {version} -- standalone launcher. Double-click this file.
REM Boots the API on 127.0.0.1, opens the UI in your browser. Ctrl+C to stop.
setlocal
cd /d "%~dp0"
set "MESH_OUT_DIR=%~dp0out"
if not exist "%MESH_OUT_DIR%" mkdir "%MESH_OUT_DIR%"
"%~dp0runtime\\python.exe" -m mesh_silos %*
endlocal
"""
    (out / "Start.bat").write_text(bat, encoding="ascii")

    sh = f"""#!/bin/sh
# MESH_SILOS {version} -- standalone launcher.
# Boots the API on 127.0.0.1, opens the UI in your browser. Ctrl+C to stop.
cd "$(dirname "$0")" || exit 1
export MESH_OUT_DIR="$PWD/out"
mkdir -p "$MESH_OUT_DIR"
exec "$(dirname "$0")/runtime/bin/python3" -m mesh_silos "$@"
"""
    p = out / "start.sh"
    p.write_text(sh, encoding="ascii")
    try:
        p.chmod(0o755)
    except OSError:
        pass

    (out / "VERIFY.bat").write_text(
        '@echo off\r\ncd /d "%~dp0"\r\n'
        '"%~dp0runtime\\python.exe" -m mesh_silos verify --out-dir "%~dp0out"\r\n'
        "pause\r\n", encoding="ascii")

    (out / "VERSION").write_text(version + "\n", encoding="ascii")

    (out / "README.txt").write_text(
        f"""MESH_SILOS {version} -- standalone
================================

QUE ES
  Una carpeta con TODO lo necesario. No hace falta instalar Python, ni
  pip, ni Docker, ni ninguna base de datos. No usa la red: por defecto
  bloquea cualquier conexion saliente.

COMO ARRANCAR
  Windows : doble clic en  Start.bat
  Linux/Mac: ./start.sh
  Se abre el navegador en 127.0.0.1. Ctrl+C en la ventana negra para salir.

PROBAR QUE FUNCIONA (recomendado la primera vez)
  Windows : doble clic en  VERIFY.bat
  Consola : runtime\\python.exe -m mesh_silos verify --out-dir out
  Deja los artefactos (mapa, cruces, auditoria) en la carpeta  out\\ .

LINEA DE COMANDOS
  runtime\\python.exe -m mesh_silos --help
  runtime\\python.exe -m mesh_silos verify --help

QUE INCLUYE / QUE NO
  Incluye: lectura de CSV/TSV/JSON/Parquet/SQLite/XLSX/Excel y bases SQL,
  el tejido (weave), los informes, la auditoria firmada y la interfaz web.
{slm_line}
  NO incluye: OCR (necesita el binario Tesseract aparte) ni conectores de
  almacen de datos en la nube. Cada uno falta a proposito y el programa
  dice como anadirlo si lo pides.
"""
        , encoding="utf-8")

    (out / "MANIFEST.txt").write_text("", encoding="utf-8")  # filled later


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build a standalone MESH_SILOS folder.")
    ap.add_argument("--out", type=Path, default=REPO / "dist" / "silos-standalone")
    ap.add_argument("--python", default=os.environ.get("MESH_STANDALONE_PYTHON", "3.12"))
    ap.add_argument("--zip", action="store_true", help="also write a distributable .zip")
    ap.add_argument("--no-verify", action="store_true", help="skip the self-test")
    ap.add_argument("--extra", action="append", default=list(DEFAULT_EXTRAS),
                    help="extra package to bundle (repeatable)")
    ap.add_argument("--with-slm", action="store_true",
                    help="bake the GGUF engine (and, with --slm-model, the "
                         "weights) INTO the folder, so the local reasoner "
                         "runs with nothing else installed")
    ap.add_argument("--slm-model", type=Path, default=None,
                    help="GGUF to bake in with --with-slm (default: engine only, "
                         "no weights; the reasoner then needs `mesh_silos model download`)")
    args = ap.parse_args(argv)

    uv = shutil.which("uv")
    if uv is None:
        return _fail("uv is required to build (it provisions the runtime). "
                     "Install: https://docs.astral.sh/uv/")
    if not _ui_staged():
        return _fail("the UI is not staged into the package; run "
                     "`python scripts/build_ui.py` first (needs Node), or "
                     "`--stage-only` if frontend/out exists.")

    version = _version()
    out: Path = args.out
    build = out.parent / f"{out.name}.build"
    print(f"[standalone] MESH_SILOS {version} -> {out}")
    print(f"[standalone] runtime python {args.python}, extras: {', '.join(args.extra)}")

    # Scratch lives next to the output, NOT in %TEMP% -- this host's cleaner
    # deletes %TEMP% mid-run and would take the runtime with it.
    if build.exists():
        shutil.rmtree(build, ignore_errors=True)
    (build / "dist").mkdir(parents=True, exist_ok=True)

    env = {**os.environ, "UV_LINK_MODE": "copy"}

    # 0. With --with-slm, vendor the engine (and optional model) into the
    #    package FIRST so the wheel carries it as package data. The engine is
    #    pure-Python ctypes over a few MB of shared libraries, so "baked in"
    #    is cheap; the model is the heavy part and is opt-in via --slm-model.
    #    Cleaned up in the finally block so the repo is left pristine.
    if args.with_slm:
        vendor_cmd = [sys.executable, str(REPO / "tools" / "vendor_llm_engine.py")]
        if args.slm_model is not None:
            vendor_cmd += ["--model", str(args.slm_model)]
        print("[standalone] baking the SLM engine into the package...")
        rc, log = _run(vendor_cmd, cwd=REPO, env=env)
        if rc != 0:
            return _fail(f"could not vendor the SLM engine:\n{log[-600:]}")
        print(log.strip())

    # 1. Build the wheel (ships the staged UI as package data).
    print("[standalone] building the wheel...")
    rc, log = _run([uv, "build", "--out-dir", str(build / "dist")], cwd=REPO, env=env)
    if rc != 0:
        return _fail(f"wheel build failed:\n{log[-800:]}")
    if args.with_slm:
        # The wheel now carries the engine; leave the source tree pristine.
        _run([sys.executable, str(REPO / "tools" / "vendor_llm_engine.py"),
              "--clean"], cwd=REPO, env=env)
    wheels = sorted((build / "dist").glob("*.whl"))
    if not wheels:
        return _fail("no wheel produced")
    wheel = wheels[0]

    # 2. Provision the relocatable CPython.
    print(f"[standalone] provisioning CPython {args.python}...")
    rc, log = _run([uv, "python", "install", args.python,
                    "--install-dir", str(build / "pyroot")], env=env)
    if rc != 0:
        return _fail(f"uv python install failed:\n{log[-800:]}")
    managed = _find_runtime_python(build / "pyroot")
    if managed is None or not managed.exists():
        return _fail("could not locate the provisioned interpreter")

    # 3. Assemble the folder.
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    (out).mkdir(parents=True)
    print("[standalone] copying the runtime...")
    shutil.copytree(managed.parent, out / "runtime")

    runtime_py = _find_runtime_python(out / "runtime")
    if runtime_py is None or not runtime_py.exists():
        return _fail("runtime/python is missing after the copy")

    # 4. Install the wheel + extras into the runtime image.
    print("[standalone] installing the product and its dependencies...")
    rc, log = _run([uv, "pip", "install", "--python", str(runtime_py),
                    "--break-system-packages", "--no-cache",
                    str(wheel), *args.extra], env=env)
    if rc != 0:
        return _fail(f"install into runtime failed:\n{log[-1200:]}")

    # 4b. Strip the installer. A standalone folder ships no pip: nothing at
    #     runtime imports it, it is an unnecessary supply-chain surface, and
    #     "minimal" should be true of the folder, not only of the claim.
    sp = _site_packages(out / "runtime")
    stripped = 0.0
    for name in ("pip",):
        d = sp / name
        if d.exists():
            stripped += _dir_size_mb(d)
            shutil.rmtree(d, ignore_errors=True)
        for info in sp.glob(f"{name}-*.dist-info"):
            shutil.rmtree(info, ignore_errors=True)
    if stripped:
        print(f"[standalone] stripped the installer: -{stripped:.1f} MB")

    # 5. Launchers, README, manifest.
    _write_launchers(out, version, with_slm=args.with_slm)
    print("[standalone] wrote Start.bat / start.sh / VERIFY.bat / README.txt")

    # --- minimality: assert the exclusions, by probing the real runtime.
    print("[standalone] checking the bundle is minimal...")
    probe = (
        "import importlib.util as u\n"
        "def s(m):\n"
        "    try: return u.find_spec(m) is not None\n"
        "    except Exception: return False\n"
        f"print(','.join(m for m in {FORBIDDEN!r} if s(m)))\n"
    )
    rc, log = _run([runtime_py, "-c", probe])
    present = [m for m in log.strip().split(",") if m]
    if rc != 0:
        return _fail(f"minimality probe failed:\n{log[-400:]}")
    if present:
        return _fail(f"bundle is not minimal: found {present}")

    # --- completeness: every probe import must resolve.
    rc, log = _run([runtime_py, "-c",
                    "import importlib;"
                    f"[importlib.import_module(m) for m in {PROBE_IMPORTS!r}];"
                    "print('ok')"])
    if rc != 0 or "ok" not in log:
        return _fail(f"the bundle is missing a required import:\n{log[-800:]}")

    total_mb = _dir_size_mb(out)
    runtime_mb = _dir_size_mb(out / "runtime")
    # Heaviest single packages, for the size report.
    heavies: list[tuple[str, float]] = []
    if sp.exists():
        for d in sp.iterdir():
            if d.is_dir() and not d.name.endswith(".dist-info"):
                heavies.append((d.name, _dir_size_mb(d)))
        heavies.sort(key=lambda t: t[1], reverse=True)

    (out / "MANIFEST.txt").write_text(
        f"MESH_SILOS {version} standalone\n"
        f"runtime: python {args.python}\n"
        f"total size: {total_mb:.1f} MB (runtime {runtime_mb:.1f} MB)\n"
        f"bundled extras: {', '.join(args.extra)}\n"
        f"SLM engine baked in: {'yes' if args.with_slm else 'no'}\n"
        f"SLM weights baked in: {'yes' if args.slm_model is not None else 'no'}\n"
        f"excluded on purpose: {', '.join(FORBIDDEN)}\n\n"
        "heaviest packages:\n"
        + "".join(f"  {n:<28} {mb:8.1f} MB\n" for n, mb in heavies[:12])
        , encoding="utf-8")

    print(f"[standalone] size: {total_mb:.1f} MB "
          f"(runtime {runtime_mb:.1f} MB); heaviest: "
          + ", ".join(f"{n} {mb:.0f}MB" for n, mb in heavies[:5]))

    # --- self-test on the finished artefact, from a neutral cwd.
    if not args.no_verify:
        print("[standalone] self-test...")
        neutral = build / "neutral"
        neutral.mkdir(parents=True, exist_ok=True)
        clean = {k: v for k, v in env.items() if k != "PYTHONPATH"}
        clean["MESH_OUT_DIR"] = str(neutral / "out")

        rc, log = _run([runtime_py, "-m", "mesh_silos", "--version"], cwd=neutral, env=clean)
        if rc != 0 or version not in log:
            return _fail(f"`--version` failed in the bundle:\n{log[-400:]}")

        rc, log = _run([runtime_py, "-m", "mesh_silos", "check-air-gap"], cwd=neutral, env=clean)
        if rc != 0 or "refused" not in log.lower():
            return _fail(f"the air-gap does not hold in the bundle:\n{log[-400:]}")

        rc, log = _run([runtime_py, "-m", "mesh_silos", "verify", "--out-dir", "out"],
                       cwd=neutral, env=clean, timeout=1800)
        if rc != 0 or not (neutral / "out" / "weave.json").exists():
            return _fail(f"`verify` failed in the bundle:\n{log[-800:]}")

        port = 8791
        server = subprocess.Popen(
            [str(runtime_py), "-m", "uvicorn", "mesh_silos.serve:app",
             "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
            cwd=str(neutral), env=clean,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            if not _wait_ready(runtime_py, port, clean):
                return _fail("the bundle's ASGI server never answered /healthz")
            status, body = _http_get(f"http://127.0.0.1:{port}/version")
            if status != 200 or json.loads(body).get("version") != version:
                return _fail(f"/version wrong in the bundle: {status} {body[:120]!r}")
            status, body = _http_get(f"http://127.0.0.1:{port}/")
            if status != 200 or len(body) < 1000:
                return _fail(f"/ did not serve the UI: {status} {len(body)} bytes")
        finally:
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
        print("[standalone] self-test OK: version, air-gap, verify, UI over HTTP")

    if args.zip:
        import platform
        tag = f"{version}-{platform.system().lower()}-{platform.machine().lower()}"
        archive = out.parent / f"silos-standalone-{tag}.zip"
        print(f"[standalone] zipping -> {archive.name}...")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for p in out.rglob("*"):
                if p.is_file():
                    z.write(p, p.relative_to(out.parent))
        print(f"[standalone] zip: {archive} ({archive.stat().st_size/1024/1024:.1f} MB)")

    shutil.rmtree(build, ignore_errors=True)
    print(f"\n[standalone] DONE. Ship the folder: {out}")
    print("[standalone] operator runs Start.bat (or ./start.sh). No install.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
