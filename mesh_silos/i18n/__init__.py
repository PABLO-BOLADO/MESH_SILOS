"""MESH_SILOS i18n — translation catalogues live in subfolders."""

import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parent


def t(key: str, *, lang: str = "en") -> str:
    """Resolve ``key`` in the catalogue for ``lang``.

    Sprint 1 has no actual translated strings yet; we return ``key``
    when no entry exists, so callers never crash.
    """
    path = _ROOT / lang / "messages.json"
    if not path.exists():
        return key
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return key
    cur = data
    for part in key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return key
    return str(cur)
