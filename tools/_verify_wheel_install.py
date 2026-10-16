"""Build the distribution and prove the installed product works end to end.

The acceptance question is not "does it run in the checkout" — it is
"does it work once installed, and does it leave nothing behind when it is
removed". This script drives the whole lifecycle a release has to survive:

    build (wheel + sdist)  ->  isolated install  ->  acceptance  ->  uninstall

It is deliberately a *manual release gate*, not part of ``tools/ci.py``:
it builds a distribution and creates a virtualenv, which is far too slow
to run on every push.

What it exercises, and why each one is here:

* **The wheel ships the UI.** A ``pip install`` used to produce an
  API-only product when ``scripts/build_ui.py`` had not been run, and no
  listing in the wheel could tell you that. The check resolves the
  launcher's static directory from *inside site-packages* and counts the
  files there.
* **Currency, by content, not by count.** A count passes just as happily
  when it is made of the wrong files: the wheel once carried four
  Next.js build-id directories where the export had one. So the wheel's
  UI payload is compared to ``mesh_silos/frontend/out`` **byte for byte**.
* **The air-gap claim survives packaging.** ``check-air-gap`` must refuse
  the network from the installed console script, not only from the tree.
* **``uninstall`` leaves nothing.** ``--dry-run`` must delete nothing and
  ``--yes`` must leave an empty directory. ``pip uninstall`` then has to
  remove both the package and the console script.
* **The installed wheel serves the product over HTTP.** The container
  check this replaces was the only thing that booted the ASGI app and
  asked for `/`; the README's delivery path is a ``pip install``, so
  booting the wheel and asking for `/` proves the same property on any
  host with Python and **no container runtime**. Docker is an optional
  convenience, not a requirement of the product.
* **The sdist is usable.** Building from source is a different code path
  from installing a wheel; both are shipped, so both are proven.

Fix history (do not re-introduce): the import check used to run
``print(silos.__file__)`` after the package was renamed to
``mesh_silos`` — the name was never imported, so the check raised
``NameError`` and could only ever be red. A release gate that cannot go
green is a gate people stop running, which is the same failure as one that
cannot go red.

Run:  python tools/_verify_wheel_install.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import venv
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: UI files the wheel must carry, and the staged export it must match.
UI_PREFIX = "mesh_silos/frontend/out/"
STAGED_UI = REPO / "mesh_silos" / "frontend" / "out"


def run(cmd, cwd=None, env=None, timeout=1200):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True,
                       text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def build_dist(outdir: Path) -> tuple[int, str]:
    """Build wheel + sdist into ``outdir``; return (rc, log).

    Prefers ``uv build`` (needs no ``build`` package, and keeps the working
    venv clean), then ``python -m build``, then ``pip wheel`` for the wheel
    alone. ``uv`` runs with ``UV_LINK_MODE=copy`` because its default
    hardlinking fails on a directory that carries cloud attributes
    (observed here as WinError 396 on the OneDrive-backed repo).
    """
    uv = shutil.which("uv")
    if uv:
        env = {**os.environ, "UV_LINK_MODE": "copy"}
        rc, out, err = run([uv, "build", "--out-dir", str(outdir)],
                           cwd=str(REPO), env=env)
        if rc == 0:
            return 0, out + err
    rc, out, err = run([sys.executable, "-m", "build", "--outdir", str(outdir)],
                       cwd=str(REPO), env={**os.environ, "PYTHONPATH": str(REPO)})
    if rc == 0:
        return 0, out + err
    rc, out, err = run([sys.executable, "-m", "pip", "wheel", "--no-deps",
                        "-w", str(outdir), "."], cwd=str(REPO))
    return rc, out + err


def wheel_ui_payload(whl: Path) -> dict[str, str]:
    """``relative path -> sha256`` for every UI file inside the wheel."""
    with zipfile.ZipFile(whl) as z:
        return {
            n[len(UI_PREFIX):]: hashlib.sha256(z.read(n)).hexdigest()
            for n in z.namelist()
            if n.startswith(UI_PREFIX) and not n.endswith("/")
        }


def staged_ui_payload() -> dict[str, str]:
    return {
        p.relative_to(STAGED_UI).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in STAGED_UI.rglob("*")
        if p.is_file()
    }


def _site_packages(venv_dir: Path) -> Path:
    win = venv_dir / "Lib" / "site-packages"
    if win.exists():
        return win
    for cand in sorted((venv_dir / "lib").glob("python*/site-packages")):
        return cand
    return win


def _find_console(venv_dir: Path) -> Path:
    """Locate the ``mesh_silos`` console script in a venv.

    Must be called *after* the wheel is installed: before that the script
    does not exist yet. Resolving it earlier made the Windows path check
    fall through to the POSIX name ``bin/mesh_silos``, which then failed
    with FileNotFoundError on a script that was in fact installed.
    """
    for d in (venv_dir / "Scripts", venv_dir / "bin"):
        for cand in (d / "mesh_silos.exe", d / "mesh_silos"):
            if cand.exists():
                return cand
    return venv_dir / "Scripts" / "mesh_silos"


def _free_port() -> int:
    """An ephemeral localhost port. Released on return, so bind it fast."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_get(url: str, timeout: float = 5.0) -> tuple[int | None, bytes]:
    """GET ``url``; return (status, body), or (None, b"") if unreachable."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:  # a real status, not a crash
        return exc.code, exc.read()
    except Exception:
        return None, b""


def _wait_ready(port: int, deadline: float = 60.0) -> bool:
    """Poll ``/healthz`` until the server answers or the deadline passes."""
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        status, _ = _http_get(f"http://127.0.0.1:{port}/healthz", timeout=2.0)
        if status == 200:
            return True
        time.sleep(0.3)
    return False


def main() -> int:
    failures: list[str] = []

    def check(label, cond, detail=""):
        print(f"  [{'OK ' if cond else 'FAIL'}] {label}")
        if not cond:
            if detail:
                print(f"         {detail.strip()[:400]}")
            failures.append(label)
        return cond

    # Work in a directory the operator can pin. Windows' Storage Sense (and
    # some endpoint agents) delete %TEMP% contents mid-run; when it removes
    # the venv, `pip` fails with "failed to locate pyvenv.cfg" and the gate
    # looks like a product failure rather than a cleaned-up scratch dir. On
    # such a host, set MESH_VERIFY_WORKDIR to a stable path.
    _workroot = os.environ.get("MESH_VERIFY_WORKDIR") or None
    td = Path(tempfile.mkdtemp(prefix="mesh_silos-wheel-", dir=_workroot))
    print(f"  workdir: {td}")
    dist = td / "dist"
    vdir = td / "venv"

    print("=== build (wheel + sdist) ===\n")
    rc, log = build_dist(dist)
    wheels = sorted(dist.glob("*.whl"))
    sdists = sorted(dist.glob("*.tar.gz"))
    check("wheel built", rc == 0 and bool(wheels), log[-500:])
    check("sdist built", bool(sdists), "uv / python -m build both emit a .tar.gz")
    if not wheels:
        return 1
    whl = wheels[0]
    print(f"  wheel: {whl.name} ({whl.stat().st_size // 1024} KB)")

    # --- currency: the wheel's UI must match the staged export, by content.
    if STAGED_UI.is_dir():
        whl_ui = wheel_ui_payload(whl)
        stg_ui = staged_ui_payload()
        only_w = sorted(set(whl_ui) - set(stg_ui))
        only_s = sorted(set(stg_ui) - set(whl_ui))
        differ = sorted(k for k in set(whl_ui) & set(stg_ui) if whl_ui[k] != stg_ui[k])
        check(f"wheel UI matches the staged export ({len(whl_ui)} files)",
              not (only_w or only_s or differ),
              f"only in wheel={only_w[:3]} only in staged={only_s[:3]} differ={differ[:3]}")
    else:
        check("staged UI exists for the currency check", False,
              f"{STAGED_UI} missing - run scripts/build_ui.py --stage-only")

    # --- isolated install of the WHEEL.
    print("\n=== isolated install (wheel) ===\n")
    print("  creating venv...")
    venv.EnvBuilder(with_pip=True, clear=True).create(str(vdir))
    py = vdir / "Scripts" / "python.exe"
    if not py.exists():
        py = vdir / "bin" / "python"

    rc, out, err = run([str(py), "-m", "pip", "install", "-q", str(whl)])
    check("wheel installed", rc == 0, err[-600:])

    # Resolve the console script AFTER the install; before it, the script
    # does not exist yet and the path check would fall through to a POSIX
    # name that never appears on Windows.
    console = _find_console(vdir)

    # Run from a NEUTRAL cwd so the repo cannot shadow the install.
    neutral = td / "neutral"
    neutral.mkdir()
    clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}

    declared = re.search(r'__version__\s*=\s*"([^"]+)"',
                         (REPO / "mesh_silos" / "__init__.py").read_text(encoding="utf-8"))

    rc, out, err = run([str(py), "-m", "mesh_silos", "--version"],
                       cwd=str(neutral), env=clean_env)
    check("python -m mesh_silos --version reports the declared version",
          rc == 0 and declared is not None and declared.group(1) in out, out + err)

    rc, out, err = run([str(console), "--version"], cwd=str(neutral), env=clean_env)
    check("the console script runs and reports the version",
          rc == 0 and declared is not None and declared.group(1) in out, out + err)

    # FIXED: import mesh_silos (the name that exists), not the pre-rename
    # `silos`. This is the check that could not go green before.
    rc, out, err = run([str(py), "-c",
                        "import mesh_silos, mesh_silos.cli; print(mesh_silos.__file__)"],
                       cwd=str(neutral), env=clean_env)
    installed_from = out.strip()
    check("imports from site-packages, not the repo",
          rc == 0 and "site-packages" in installed_from, installed_from + err)

    # --- the UI must be present IN the install, not only in the tree.
    rc, out, err = run([str(py), "-c",
                        "from mesh_silos.launcher import _resolve_static_dir as r;"
                        "import os; d=r();"
                        "print(d); print(sum(len(f) for _,_,f in os.walk(d)) if d else 0)"],
                       cwd=str(neutral), env=clean_env)
    lines = [ln for ln in out.splitlines() if ln.strip()]
    ui_count = int(lines[-1]) if lines and lines[-1].strip().isdigit() else 0
    check("the installed package serves the UI (static dir + files)",
          rc == 0 and "site-packages" in out and ui_count > 0, out + err)

    # --- the ASGI app must serve the product from the INSTALLED wheel.
    #     This is the container check without a container runtime: the
    #     README's delivery path is `pip install`, so booting the wheel and
    #     asking for `/` proves what `docker build` used to be the only
    #     thing that proved.
    print("\n=== HTTP: the installed wheel serves the product ===\n")
    port = _free_port()
    server = subprocess.Popen(
        [str(py), "-m", "uvicorn", "mesh_silos.serve:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(neutral), env=clean_env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        if check("the ASGI app boots from the installed wheel (uvicorn)",
                 _wait_ready(port),
                 "uvicorn never answered /healthz within 60s"):
            status, body = _http_get(f"http://127.0.0.1:{port}/healthz")
            check("/healthz -> 200 'ok'", status == 200 and body.strip() == b"ok",
                  f"status={status} body={body[:80]!r}")

            status, body = _http_get(f"http://127.0.0.1:{port}/version")
            payload: dict = {}
            try:
                parsed = json.loads(body.decode("utf-8", "replace"))
                if isinstance(parsed, dict):
                    payload = parsed
            except Exception:
                pass
            check("/version -> 200 and names the declared version",
                  status == 200 and declared is not None
                  and payload.get("version") == declared.group(1),
                  f"status={status} body={body[:160]!r}")
            check("/version reports the air-gap is enforced",
                  payload.get("outbound_network_blocked") is True,
                  f"body={body[:160]!r}")

            status, body = _http_get(f"http://127.0.0.1:{port}/")
            check("/ serves the UI (200 HTML, not 404)",
                  status == 200 and b"<" in body and len(body) > 1000,
                  f"status={status} bytes={len(body)}")
    finally:
        server.terminate()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)

    # --- air-gap must hold from the installed console script.
    rc, out, err = run([str(console), "check-air-gap"], cwd=str(neutral), env=clean_env)
    check("check-air-gap refuses the network from the installed CLI",
          rc == 0 and "refused" in (out + err).lower(), (out + err)[-400:])

    # --- THE acceptance command. The out-dir is INSIDE neutral so the
    #     uninstall check below has a real residue to remove.
    rc, out, err = run([str(console), "verify", "--out-dir", "out"],
                       cwd=str(neutral), env=clean_env)
    check("mesh_silos verify from the wheel", rc == 0, (out + err)[-700:])
    out_dir = neutral / "out"
    for art in ("weave.json", "id_crosswalk.csv", "map.html",
                "audit.jsonl", "compliance_readiness.html"):
        check(f"artefact {art}", (out_dir / art).exists())

    # --- uninstall: dry-run deletes nothing; --yes leaves an empty dir.
    print("\n=== uninstall ===\n")
    rc, out, err = run([str(console), "uninstall", "--dry-run"],
                       cwd=str(neutral), env=clean_env)
    check("uninstall --dry-run exits 0", rc == 0, (out + err)[-400:])
    check("uninstall --dry-run deletes nothing", out_dir.exists(),
          "out/ did not survive the dry run, which means the dry run deleted something")

    rc, out, err = run([str(console), "uninstall", "--yes", "--include-models"],
                       cwd=str(neutral), env=clean_env)
    check("uninstall --yes exits 0", rc == 0, (out + err)[-400:])
    residue = sorted(p.name for p in neutral.iterdir())
    check("uninstall --yes leaves residue == 0", residue == [],
          f"survivors: {residue}")

    # --- pip uninstall must remove the package and the console script.
    rc, out, err = run([str(py), "-m", "pip", "uninstall", "-y", "mesh-silos"],
                       cwd=str(neutral), env=clean_env)
    sp = _site_packages(vdir)
    leftovers = [n for n in ("mesh_silos",) if (sp / n).exists()]
    leftovers += [p.name for p in sp.glob("mesh_silos-*.dist-info")]
    check("pip uninstall removes the package", not leftovers, f"left: {leftovers}")
    check("pip uninstall removes the console script", not console.exists())
    # v0.8.65: the REST surface moved from a top-level `backend` package to
    # `mesh_silos.backend`, because a generic name at the top of site-packages
    # collides with any other distribution that has one. Assert the old name is
    # gone, so a stale `packages` entry cannot silently reinstate the collision.
    check(
        "no top-level `backend` package is installed",
        not (sp / "backend").exists(),
        f"found {sp / 'backend'}",
    )

    # --- the sdist is a different code path; prove it too.
    if sdists:
        print("\n=== isolated install (sdist) ===\n")
        rc, out, err = run([str(py), "-m", "pip", "install", "-q", str(sdists[0])])
        check("sdist installs from source", rc == 0, err[-600:])
        rc, out, err = run([str(console), "verify", "--out-dir", "out2"],
                           cwd=str(neutral), env=clean_env)
        check("mesh_silos verify from the sdist", rc == 0, (out + err)[-700:])

    print()
    print("=" * 64)
    if failures:
        print(f"FAILURES ({len(failures)}): " + "; ".join(failures))
        return 1
    print("THE INSTALLED PACKAGE WORKS, SHIPS THE UI, AND REMOVES CLEANLY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
