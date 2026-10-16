"""MESH_SILOS backend package — FastAPI REST surface for the Next.js UI.

## `__all__` lists submodules, and PEP 562 makes that true

The package's public surface *is* its sibling modules — `app` is the FastAPI
application, `auth` the role matrix, `state` the job store — so `__all__` names
them. Before v0.8.66 it named them while importing only `errors`, so
`from mesh_silos.backend import *` raised `AttributeError` on `app`, `auth`,
`state` and `jobs`: the module advertised four names it did not have. Plain
`from mesh_silos.backend import app` still worked, because the import system
falls back to loading a submodule, which is why nothing caught it.

They are not imported at module load, and that is deliberate: importing `.app`
builds the FastAPI application, which registers stores and reads
`csp_hashes.json`. Doing that on `import mesh_silos.backend` would make merely
touching the package execute the server's startup path — and would turn any
future `mesh_silos.backend` import inside `app.py` into a cycle.

:func:`__getattr__` (PEP 562) resolves each name on first access instead. So
`__all__` is accurate, `import *` works, and the cost is paid only by a caller
who actually asks for the module.
"""

import importlib

from .errors import (  # noqa: F401
    E001_INVALID_URI,
    E002_FILE_NOT_FOUND,
    E003_PAYLOAD_TOO_LARGE,
    E004_UNAUTHORIZED,
    E005_FORBIDDEN,
    E006_INVALID_YAML,
    E007_PROJECT_NOT_FOUND,
    E008_ALREADY_RUNNING,
    E101_CONNECTOR_TIMEOUT,
    E102_PROFILE_FAILED,
    E103_WORKER_CRASHED,
    E104_NO_MESH_SILOS,
    E201_PAYROLL_DETECTED,
    E202_AUDIT_TAMPERED,
    E203_AIRGAP_VIOLATION,
    MeshSilosError,
    http_status_for,
    make_error,
)

__all__ = ["app", "auth", "errors", "jobs", "observability", "state"]

#: The submodules `__getattr__` will resolve. Kept separate from `__all__` so the
#: two can be compared by a test: a name in one and not the other is the defect
#: this module was fixed for.
_SUBMODULES = frozenset({"app", "auth", "errors", "jobs", "observability", "state"})


def __getattr__(name: str):
    """Resolve a sibling submodule on first attribute access (PEP 562).

    Raises ``AttributeError`` for anything else, with the standard message, so
    ``hasattr`` and ``dir()`` behave the way callers expect.
    """
    if name in _SUBMODULES:
        return importlib.import_module(f"{__name__}.{name}")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(__all__) | _SUBMODULES | set(globals()))
