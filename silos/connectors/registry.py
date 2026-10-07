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
        raise ValueError(
            f"No connector registered for scheme={scheme!r}. "
            f"Known: {sorted(_REGISTRY)}. Did you forget to import "
            "silos.connectors? Connectors register on import."
        )

    silo_name = name or _default_name(uri)
    return _REGISTRY[scheme](uri, silo_name)


def _looks_like_windows_path(uri: str) -> bool:
    return len(uri) >= 3 and uri[1] == ":" and uri[2] in ("/", "\\") and uri[0].isalpha()


def _guess_scheme(uri: str) -> str:
    p = Path(uri)
    suffix = p.suffix.lower().lstrip(".")
    if suffix == "sqlite":
        return "sqlite"
    if suffix in ("csv", "tsv"):
        return "file+csv"
    if suffix == "json":
        return "file+json"
    if suffix in ("parquet", "pq"):
        return "file+parquet"
    raise ValueError(f"Cannot infer connector for {uri!r}; pass an explicit URI scheme.")


def _default_name(uri: str) -> str:
    p = Path(uri)
    return p.stem


def known_schemes() -> Iterable[str]:
    return tuple(sorted(_REGISTRY))


#: Alias kept for callers that prefer a list-returning accessor.
def registered_schemes() -> list[str]:
    """Schemes that currently have a registered factory.

    Public so callers can report what this install can actually open,
    instead of discovering the gaps through runtime errors.
    """
    return sorted(_REGISTRY)
