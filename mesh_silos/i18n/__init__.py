"""MESH_SILOS i18n — translation catalogues live in subfolders.

A catalogue is ``<lang>/messages.json``: a nested object whose **leaf** keys are
the strings this product shows a person. Keys are dotted paths
(``errors.silo_not_registered``); a leaf may hold ``{placeholders}`` that
:func:`tp` fills.

What is *not* translated, deliberately: internal identifiers, JSON keys, error
**codes** (``MESH_E007``), promotion labels (``MATCH`` / ``CANDIDATE_LIKELY``),
column and silo names, and anything that is a wire contract between the backend
and the frontend. Translating those would break a caller, not help a reader.

The set of keys a catalogue must hold is not maintained by hand:
``tests/unit/test_i18n_catalogue.py`` walks this package for every ``t("…")`` /
``tp("…")`` call, and fails when a used key is missing from **any** catalogue, or
when two catalogues disagree about which keys exist.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent

#: Language used when ``$MESH_LANG`` is unset or names no catalogue.
DEFAULT_LANG = "en"


def available_langs() -> list[str]:
    """Every language that ships a ``messages.json``, sorted."""
    return sorted(p.parent.name for p in _ROOT.glob("*/messages.json"))


def current_lang() -> str:
    """The language this process renders in, from ``$MESH_LANG``.

    An unknown or absent value falls back to :data:`DEFAULT_LANG` rather than to
    the raw string, so ``MESH_LANG=fr`` on an install with no French catalogue
    renders English instead of every key.
    """
    raw = (os.environ.get("MESH_LANG") or DEFAULT_LANG).strip().lower()
    return raw if raw in available_langs() else DEFAULT_LANG


def catalogue(lang: str) -> dict[str, Any]:
    """The parsed catalogue for ``lang``; ``{}`` when it cannot be read."""
    path = _ROOT / lang / "messages.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _lookup(data: dict[str, Any], key: str) -> Any:
    cur: Any = data
    for part in key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def flat_keys(lang: str) -> set[str]:
    """Every leaf key of ``lang``'s catalogue, dotted.

    Used by the catalogue test to compare what is defined against what is used.
    """
    out: set[str] = set()

    def walk(node: Any, prefix: str) -> None:
        if isinstance(node, dict):
            for name, child in node.items():
                walk(child, f"{prefix}.{name}" if prefix else name)
        else:
            out.add(prefix)

    walk(catalogue(lang), "")
    return out


def t(key: str, *, lang: str | None = None) -> str:
    """Resolve ``key`` in ``lang``'s catalogue (default ``$MESH_LANG``).

    A missing key returns the **key itself**, so a caller never crashes. The
    sentinel is deliberate — it is visible in an output, where ``""`` would be —
    but a missing key is still a defect: ``tests/unit/test_i18n_catalogue.py``
    fails the moment a key used anywhere is absent from either catalogue, so the
    fallback can never quietly become the shipped behaviour.
    """
    value = _lookup(catalogue(lang or current_lang()), key)
    return key if value is None else str(value)


def tp(key: str, *, lang: str | None = None, **fmt: Any) -> str:
    """Like :func:`t`, then interpolate named ``{placeholders}`` with ``fmt``.

    Named fields only, so a catalogue entry cannot silently swallow a positional
    argument a caller did not pass. A placeholder with no matching keyword is a
    programming error and raises rather than shipping a half-rendered message.
    """
    return t(key, lang=lang).format(**fmt)

