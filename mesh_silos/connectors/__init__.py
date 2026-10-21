"""MESH_SILOS connectors — read-only adapters for the supported silo formats.

All connectors implement :class:`mesh_silos.connectors.base.Connector`.
They MUST be read-only. The whole point of MESH_SILOS is that it never
writes back to user data — only to artefacts the user *chooses* to
deploy.

The protocol is intentionally small (three methods) so that adding a
new backend is a 30-line job.

Import side effects (v0.6.1 — this was a production bug)
--------------------------------------------------------
Connector implementations call :func:`~mesh_silos.connectors.registry.register`
at module import time. Until now this package only re-exported
``base`` and ``registry``, so **nothing** imported the implementations
and ``open_silo("sqlite:/path/to.db")`` failed with::

    No connector registered for scheme='sqlite'. Known: [].

That made the HTTP API completely unable to open a silo: ``POST /silos``
rejected every URI. It only worked in the CLI, because the CLI happened
to import each connector explicitly, and in the bench scripts, which
also imported them by hand.

Importing the implementations here makes ``from mesh_silos.connectors import
open_silo`` do what every caller already assumed it did. Each module is
imported defensively: an optional backend whose dependency is missing
(pyarrow, openpyxl, SQLAlchemy) must not break importing the package
for the formats that *are* available.
"""

from .base import Connector, ConnectorSourceError, ReadOnlyError, SiloAsset
from .registry import inferred_schemes, open_silo, register, registered_schemes

# Register every connector shipped with MESH_SILOS. Wrapped per-module so a
# missing optional dependency degrades to "that scheme is unavailable"
# instead of breaking the whole import.
_LOAD_ERRORS: dict[str, str] = {}

for _mod in (
    "csv_connector",
    "json_connector",
    "sqlite_connector",
    "duckdb_connector",
    "parquet_connector",
    "xlsx_connector",
    "sqlalchemy_connector",
    "mongo_connector",
    "cloud",
):
    try:
        __import__(f"{__name__}.{_mod}")
    except SystemExit as _exc:  # pyarrow-style hard exit
        _LOAD_ERRORS[_mod] = str(_exc)
    except ImportError as _exc:
        _LOAD_ERRORS[_mod] = f"{type(_exc).__name__}: {_exc}"
    except Exception as _exc:  # noqa: BLE001 - never break the package
        _LOAD_ERRORS[_mod] = f"{type(_exc).__name__}: {_exc}"

del _mod


def unavailable_schemes() -> dict[str, str]:
    """Optional connector modules that could not be imported.

    Keys are module names, values are the import error. The API
    surfaces this on ``/healthz/deep`` so an operator learns that
    ``parquet:`` is unavailable because pyarrow is missing, rather than
    discovering it as a runtime 400 on their first upload.
    """
    return dict(_LOAD_ERRORS)


__all__ = [
    "Connector",
    "SiloAsset",
    "ReadOnlyError",
    "ConnectorSourceError",
    "open_silo",
    "register",
    "registered_schemes",
    "inferred_schemes",
    "unavailable_schemes",
]
