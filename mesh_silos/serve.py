"""ASGI entry point that mounts the bundled UI — for containers and servers.

Running the API alone (``uvicorn mesh_silos.backend.app:app``) serves **no interface**:
the frontend is mounted by :mod:`mesh_silos.launcher`, which is a *desktop*
entry point (it binds ``127.0.0.1``, picks a free port and opens a browser).
That is the right shape for ``python -m mesh_silos`` on a laptop and the
wrong shape for a container, which needs a fixed host/port and the UI
served at ``/``.

This module is the missing middle. Importing it resolves and mounts the
staged export exactly as the launcher does, then exposes the same
``mesh_silos.backend.app.app`` object, so a container can run::

    uvicorn mesh_silos.serve:app --host 0.0.0.0 --port 8000

and get the product the wheel actually contains — API **and** UI at one
origin, no Node in the image, no desktop assumptions. Before this existed,
``docker build`` shipped a wheel with 112 UI files, checked them in the
build, and then served ``404`` on ``/`` because the ``CMD`` pointed at
``mesh_silos.backend.app:app``. The API was fine; the interface simply was not there,
which is the one failure mode the whole staging effort exists to prevent.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("silos.serve")

# Importing the app is what registers every route and middleware.
import mesh_silos.backend.app as _backend_app  # noqa: E402

from .launcher import _csp_coverage_warning, _mount_static, _resolve_static_dir  # noqa: E402

_static = _resolve_static_dir()
if _static is not None:
    _mount_static(_static)
    logger.info("MESH_SILOS UI mounted from %s", _static)
    # Mounted is not working. A stale `mesh_silos/backend/csp_hashes.json` blocks Next's
    # hydration bootstrap, and the page then sits on the session splash forever
    # with nothing in the server log — this is the line that says so. See
    # `_CSP_DRIFT` in launcher.py for the measurement behind it.
    _drift = _csp_coverage_warning(_static)
    if _drift:
        logger.error("%s", _drift)
else:
    # Never silent: an API-only process must say so, with the reason.
    logger.warning(
        "No MESH_SILOS UI found; starting API only. The UI is served from a "
        "prebuilt Next.js export staged into mesh_silos/frontend/out — run "
        "`python scripts/build_ui.py` before building the image/wheel."
    )

#: The ASGI application `uvicorn` should import.
app = _backend_app.app
