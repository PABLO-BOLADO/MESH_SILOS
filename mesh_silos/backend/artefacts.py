"""Where MESH_SILOS is allowed to read from, and where it writes.

The one part of the backend that depends on nothing else in it. That is the
reason it is a module rather than four functions at the top of ``app.py``: the
CLI, the API and the extraction tools must agree about these paths, and an
agreement that lives inside the largest file in the tree is an agreement that
drifts.

Two rules, both learned from a measured defect (v0.8.67):

* **A trust boundary must not move with the caller's working directory.** The
  fallback data root used to be ``Path("./data")``, so a service started from
  ``/`` — a unit file with no ``WorkingDirectory`` — accepted local silo paths
  from ``/data``. Which directories a silo may be registered from is a security
  decision; it is anchored to the installation now.
* **An artefact path must resolve where the writer put it.** ``$MESH_OUT_DIR``
  is honoured, and a relative value resolves against the first configured data
  root, so the API reads what the CLI wrote. Before, ``/api/compliance`` read
  ``Path("./out/compliance/DPIA.md")`` — the process CWD, and not even
  ``$MESH_OUT_DIR`` — and published a compliance score that depended on the
  directory the service had been launched from.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


def _install_root() -> Path:
    """The directory the package lives in — the repository root in a checkout.

    For the two values that belong to the *installation* rather than to the
    operator's data: the fallback data root and ``sbom.json``. Deliberately
    not ``os.getcwd()``; see :func:`_data_roots`.
    """
    return Path(__file__).resolve().parents[2]


def _explicit_data_roots() -> list[Path]:
    """Roots named by ``$MESH_DATA_ROOTS`` then ``$MESH_DATA_ROOT``, in order.

    Split out from :func:`_data_roots` because two callers need to know
    whether a root was *configured* rather than what the fallback is: the
    warning in :func:`_data_roots`, and the relative-``$MESH_OUT_DIR``
    resolution in :func:`_out_dir`.
    """
    roots: list[Path] = []
    multi = os.environ.get("MESH_DATA_ROOTS")
    if multi:
        for part in multi.split(os.pathsep):
            part = part.strip()
            if part:
                roots.append(Path(part).resolve())
    single = os.environ.get("MESH_DATA_ROOT")
    if single:
        p = Path(single).resolve()
        if p not in roots:
            roots.append(p)
    return roots


#: Warn once per process, not once per request: :func:`_data_roots` is on
#: the hot path of every silo registration.
_WARNED_UNCONFIGURED_ROOT = False


def _warn_unconfigured_root(fallback: Path) -> None:
    """Say once that no data root is configured, and where the boundary is.

    A service started from ``/`` (a unit file with no ``WorkingDirectory``)
    used to get a trust boundary of ``/data``, because the fallback was
    ``Path("./data")`` — the *process working directory*. Which directories
    a silo may be registered from therefore moved with the caller's CWD.
    The fallback is now anchored to the installation; this warning exists so
    that change is visible rather than silent.
    """
    global _WARNED_UNCONFIGURED_ROOT
    if _WARNED_UNCONFIGURED_ROOT:
        return
    _WARNED_UNCONFIGURED_ROOT = True
    logger.warning(
        "no $MESH_DATA_ROOT / $MESH_DATA_ROOTS configured: local silos are "
        "restricted to %s, anchored to the installation rather than to the "
        "working directory. Set $MESH_DATA_ROOT for a deployment.",
        fallback,
    )


def _data_roots() -> list[Path]:
    """Directories under which a local silo file may live.

    ``$MESH_DATA_ROOT`` is the historical single-root setting and keeps
    working. ``$MESH_DATA_ROOTS`` (os.pathsep-separated) adds more,
    which real deployments need: silos usually live on a network share
    or a mounted volume, not inside the application directory.

    v0.6.1: this also fixes a Windows bug. The previous implementation
    only stripped a leading ``/`` (POSIX absolute), so a Windows
    absolute path such as ``sqlite:C:\\data\\bank.sqlite`` was joined
    onto the root as ``Path("./data") / "C:\\data\\bank.sqlite"``;
    pathlib then discards the left operand entirely because the right
    one carries a drive letter, so the candidate escaped the root and
    *every* absolute Windows silo path was rejected with a bogus
    "path traversal" error.

    The fallback when nothing is configured is anchored to the
    installation, not to ``os.getcwd()`` — a trust boundary that moves
    with the caller's working directory is not a trust boundary. See
    :func:`_warn_unconfigured_root`.
    """
    roots = _explicit_data_roots()
    if not roots:
        fallback = (_install_root() / "data").resolve()
        _warn_unconfigured_root(fallback)
        roots.append(fallback)
    return roots


def _out_dir() -> Path:
    """Where MESH_SILOS writes and reads artefacts (``$MESH_OUT_DIR``).

    A *relative* setting is resolved against the first configured data root,
    so the API and the CLI agree whichever directory the process was started
    from; without a configured root the process working directory is kept,
    which is the documented development default.

    ``/api/compliance`` and the compliance document download used to read
    ``Path("./out/compliance/DPIA.md")`` — the process CWD, and not even
    ``$MESH_OUT_DIR`` — so a DPIA written under ``$MESH_DATA_ROOT/out`` was
    invisible to the endpoint that reports on it, and the published
    compliance score depended on the directory the service was launched
    from. Measured: with the DPIA present under the data root and the
    process started elsewhere, ``rgpd_score`` was 0.71 and the DPIA was
    simply not credited.
    """
    raw = Path(os.environ.get("MESH_OUT_DIR", "./out"))
    if raw.is_absolute():
        return raw
    explicit = _explicit_data_roots()
    if explicit:
        return (explicit[0] / raw).resolve()
    return raw.resolve()
