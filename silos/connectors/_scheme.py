from __future__ import annotations

import os

from pathlib import Path

#: scheme -> the prefixes that may precede a path for it. Each is
#: checked longest-first so ``file+csv:`` is never mistaken for ``csv:``.
PREFIXES: dict[str, tuple[str, ...]] = {
    "csv": ("file+csv:", "file+tsv:", "tsv:", "csv:"),
    "json": ("file+json:", "ndjson:", "jsonl:", "json:"),
    "parquet": ("file+parquet:", "pq:", "parquet:"),
}


def strip_scheme(uri: str, *, format: str) -> str:
    """Return the filesystem path for ``uri`` under ``format``.

    Accepts a bare path, a ``file://`` URI, or any registered alias
    for the format. Anything unrecognised is returned unchanged, which
    is the right failure mode: the connector then reports the path it
    actually tried, so the caller can see the typo.
    """
    for prefix in PREFIXES.get(format, ()):
        if uri.startswith(prefix):
            return uri[len(prefix):]

    if "://" in uri:
        head, _, rest = uri.partition("://")
        if head.lower() == "file":
            # ``file:///C:/x`` -> ``C:/x`` on Windows.
            if os.name == "nt" and rest.startswith("/"):
                rest = rest[1:]
            return rest
        return rest

    return uri