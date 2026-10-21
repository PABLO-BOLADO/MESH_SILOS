"""Connector registry — opens a silo based on its URI."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urlparse

from .base import Connector

_REGISTRY: dict[str, Callable[[str, str], Connector]] = {}


def register(scheme: str, factory: Callable[[str, str], Connector]) -> None:
    """Register a connector factory for a URI scheme or file extension.

    ``scheme`` may be ``"sqlite"``, ``"file+csv"``, ``"file+json"``,
    ``"file+parquet"`` — anything. The matcher is exact.
    """
    _REGISTRY[scheme] = factory


def open_silo(uri: str, name: str | None = None) -> Connector:
    """Open a connector for ``uri``.

    ``name`` is the silo label shown to users. If not given, we derive
    it from the URI's filename stem.

    Schemes:

      * ``sqlite:...``            → :class:`SQLiteConnector`
      * ``csv:...``, ``file+csv:...``
      * ``json:...``, ``file+json:...``
      * ``parquet:...``, ``file+parquet:...``
      * Windows absolute paths (``C:\\...``) and POSIX absolute paths
        (``/...``) are treated as files; the scheme is inferred from
        the extension.
    """
    if _looks_like_windows_path(uri) or uri.startswith("/"):
        # Local path — skip urlparse (which would mistake "C:\\..." for
        # scheme ``c``).
        scheme = _guess_scheme(uri)
    else:
        parsed = urlparse(uri)
        scheme = parsed.scheme or _guess_scheme(uri)

    if scheme not in _REGISTRY:
        # v0.8.46: ``sqlalchemy+<dialect>+<driver>`` is the form the
        # connector docstring documents (``sqlalchemy+mysql+pymysql://``,
        # ``sqlalchemy+postgresql+psycopg://``), and it was *not*
        # registered — the exact matcher only knew ``sqlalchemy+<dialect>``
        # — so following the docstring raised this ValueError. The
        # connector already strips just the ``sqlalchemy+`` prefix and
        # hands ``<dialect>+<driver>`` to ``create_engine``, which is
        # exactly how SQLAlchemy selects a DBAPI, so routing any
        # ``sqlalchemy+…`` scheme to the generic factory is all that was
        # missing. Without it, an operator with ``pymysql`` installed but
        # not ``mysqlclient`` could not reach MySQL at all.
        base = scheme.split("+", 1)[0]
        if base == "sqlalchemy" and base in _REGISTRY:
            return _REGISTRY[base](uri, name or _default_name(uri))
        raise ValueError(
            f"No connector registered for scheme={scheme!r}. "
            f"Known: {sorted(_REGISTRY)}. Did you forget to import "
            "mesh_silos.connectors? Connectors register on import."
        )

    silo_name = name or _default_name(uri)
    return _REGISTRY[scheme](uri, silo_name)


def _looks_like_windows_path(uri: str) -> bool:
    return len(uri) >= 3 and uri[1] == ":" and uri[2] in ("/", "\\") and uri[0].isalpha()


#: Extension -> scheme, for a bare path with no explicit prefix.
#:
#: v0.8.19: this was a chain of ``if``s covering six extensions while the
#: module docstring promised inference from the extension. `.jsonl`,
#: `.ndjson`, `.xlsx`, `.xlsm`, `.sqlite3` and `.db` all raised "Cannot
#: infer connector" -- so the docstring described a capability that did
#: not exist for exactly the formats where guessing matters most.
#:
#: Kept as a table rather than more ``if``s: the thing that goes wrong
#: here is an extension added to a connector but not to its inference,
#: and a table is where that is visible. Every value must be a registered
#: scheme; `tests/unit/test_scheme_resolution.py` asserts that.
_SUFFIX_SCHEMES: dict[str, str] = {
    "csv": "file+csv",
    "tsv": "file+csv",
    "json": "file+json",
    "jsonl": "file+json",
    "ndjson": "file+json",
    "parquet": "file+parquet",
    "pq": "file+parquet",
    "xlsx": "file+xlsx",
    "xlsm": "file+xlsx",
    "sqlite": "sqlite",
    "sqlite3": "sqlite",
    "db": "sqlite",
    # v0.8.68: a DuckDB file is an ordinary silo and the CLI accepts a bare
    # path, so `silo add data/x.duckdb` must route where `duckdb:x.duckdb` does.
    # The connector is registered for the scheme, and this table is the only
    # thing that has to know the extension.
    "duckdb": "duckdb",
}


def _guess_scheme(uri: str) -> str:
    p = Path(uri)
    suffix = p.suffix.lower().lstrip(".")
    scheme = _SUFFIX_SCHEMES.get(suffix)
    if scheme is not None:
        return scheme
    known = ", ".join(f".{s}" for s in sorted(_SUFFIX_SCHEMES))
    raise ValueError(
        f"Cannot infer connector for {uri!r}; pass an explicit URI scheme. "
        f"Inferred from these extensions: {known}."
    )


def _default_name(uri: str) -> str:
    p = Path(uri)
    return p.stem


def known_schemes() -> Iterable[str]:
    return tuple(sorted(_REGISTRY))


def inferred_schemes() -> dict[str, str]:
    """``{'.csv': 'file+csv', ...}`` -- the bare-path inference table.

    Exposed so a test can assert that every scheme it names is actually
    registered. The failure this guards against is a connector gaining a
    format without the inference table learning the extension, which
    presents to a user as "Cannot infer connector" on a file that looks
    perfectly ordinary.
    """
    return {f".{suffix}": scheme for suffix, scheme in _SUFFIX_SCHEMES.items()}


#: Alias kept for callers that prefer a list-returning accessor.
def registered_schemes() -> list[str]:
    """Schemes that currently have a registered factory.

    Public so callers can report what this install can actually open,
    instead of discovering the gaps through runtime errors.
    """
    return sorted(_REGISTRY)
