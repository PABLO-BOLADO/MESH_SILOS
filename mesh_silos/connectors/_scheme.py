from __future__ import annotations

import os
import re

#: scheme -> the prefixes that may precede a path for it. Each is
#: checked longest-first so ``file+csv:`` is never mistaken for ``csv:``.
#:
#: v0.8.19 — this table is a CONTRACT, not documentation. Every prefix
#: listed here must have a connector registered under the same name in
#: :mod:`mesh_silos.connectors.registry`, or ``open_silo`` raises for a prefix
#: it advertises. ``file+tsv:`` shipped in this table while only
#: ``csv`` / ``file+csv`` / ``tsv`` were registered, so it resolved for
#: two of the three file formats it named and not the third.
#: ``tests/unit/test_scheme_resolution.py`` asserts every prefix opens a
#: real file, so a new alias cannot be added here without a connector.
PREFIXES: dict[str, tuple[str, ...]] = {
    "csv": ("file+csv:", "file+tsv:", "tsv:", "csv:"),
    "json": ("file+json:", "ndjson:", "jsonl:", "json:"),
    "parquet": ("file+parquet:", "pq:", "parquet:"),
    # v0.8.19: `xlsx+file:` was registered but absent from this row, so a
    # prefix the registry advertised could not open the file. The data-root
    # boundary test caught it: the scheme was correctly gated and then
    # failed on a legitimate in-root path. Registered schemes must appear
    # here, which is what `tests/unit/test_scheme_resolution.py` checks.
    "xlsx": ("file+xlsx:", "xlsx+file:", "xlsx:", "excel:"),
}

#: ``///C:/data/x.csv`` — a URI's authority slashes are not a path root
#: on Windows, but ``C:/data/x.csv`` is. Anchored so POSIX absolute
#: paths (``/tmp/x.csv``) are left alone.
_WINDOWS_DRIVE_URI = re.compile(r"^/+([A-Za-z]:[\\/].*)$", re.DOTALL)


def _fix_windows_leading_slashes(rest: str) -> str:
    """Collapse the slashes a URI puts in front of a Windows drive.

    ``file:///C:/x`` and ``file+csv:///C:/x`` both reach here as
    ``///C:/x``, which :class:`pathlib.Path` reads as a UNC share and
    which never exists. Stripping exactly one slash (the old behaviour,
    applied only to the ``file://`` branch) fixed neither the
    ``file+csv:///`` form nor the two-slash variant.
    """
    if os.name != "nt":
        return rest
    m = _WINDOWS_DRIVE_URI.match(rest)
    if m:
        return m.group(1)
    if rest.startswith("/"):
        # POSIX-style absolute path — preserve the pre-existing
        # single-slash behaviour rather than change it silently.
        return rest[1:]
    return rest


def strip_scheme(uri: str, *, format: str) -> str:
    """Return the filesystem path for ``uri`` under ``format``.

    Accepts a bare path, a ``file://`` URI, or any registered alias
    for the format, in one-, two- or three-slash form. Anything
    unrecognised is returned unchanged, which is the right failure
    mode: the connector then reports the path it actually tried, so
    the caller can see the typo.
    """
    for prefix in PREFIXES.get(format, ()):
        if uri.startswith(prefix):
            return _fix_windows_leading_slashes(uri[len(prefix) :])

    if "://" in uri:
        head, _, rest = uri.partition("://")
        if head.lower() == "file":
            # ``file:///C:/x`` -> ``C:/x`` on Windows.
            return _fix_windows_leading_slashes(rest)
        return rest

    return uri