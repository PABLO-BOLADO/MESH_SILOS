"""Identifier safety for the fabric exporters.

Every table name, column name and alias these exporters emit is derived
from a third-party payload: the silo label comes from ``silos.json``
(written by the operator) but the *asset* and *column* names come out
of the customer's .sqlite / .csv / .xlsx / .parquet file. Interpolating
those straight into SQL is a real injection vector — the SQLite
connector already refuses such names for exactly this reason (see
``SQLiteConnector._validate_identifier``).

The exporters cannot simply *drop* an asset whose name carries a space
or an accent the way the connector does: federating what the customer
actually has is the whole point of the artefact. So the exporters quote
instead of reject, which is the only safe option for an arbitrary name:

* the identifier is wrapped in the dialect's quote character;
* an embedded quote character is doubled — the SQL-standard escape, and
  what PostgreSQL, SQLite and DuckDB all implement;
* an empty identifier, a whitespace-only identifier, one carrying a
  NUL byte, or one longer than the dialect allows is refused outright,
  because no quoting scheme makes those legal. Silently truncating a
  70-character PostgreSQL identifier to 63 would collide two different
  customer columns into one, which is worse than an error.

``slugify`` is the other half. dbt model names, Cypher relationship
types and file names are *not* identifiers — they cannot be quoted —
so they are folded to ``[a-z0-9_]`` and the original name is kept in a
comment or a property next to the slug.
"""

from __future__ import annotations

from typing import Iterable, Sequence

__all__ = [
    "UnsafeIdentifierError",
    "check_identifier",
    "quote_identifier",
    "quote_qualified",
    "slugify",
    "unique_slug",
]


class UnsafeIdentifierError(ValueError):
    """A name that cannot be made safe by quoting.

    Raised only for identifiers no quoting scheme can express (empty,
    whitespace-only, NUL-bearing, over the dialect's length limit). A
    name containing quotes, spaces, semicolons or SQL keywords is *not*
    an error here — it is quoted and stays a single identifier.
    """


#: Letters that ASCII folding would otherwise eat. The repo already
#: carries Spanish and Portuguese vocabulary (``EXCLUDED_PATTERNS`` in
#: ``silos_mesh.core`` is half accented), and a crosswalk column really can be
#: called ``dni español``; folding that to ``dni_espaol`` would be a
#: silent, lossy renaming of a customer's identifier.
_FOLD: dict[str, str] = {
    "à": "a", "á": "a", "â": "a", "ä": "a", "ã": "a", "å": "a",
    "ç": "c", "ć": "c", "č": "c",
    "è": "e", "é": "e", "ê": "e", "ë": "e",
    "ì": "i", "í": "i", "î": "i", "ï": "i",
    "ñ": "n", "ń": "n",
    "ò": "o", "ó": "o", "ô": "o", "ö": "o", "õ": "o", "ø": "o",
    "ù": "u", "ú": "u", "û": "u", "ü": "u",
    "ý": "y", "ÿ": "y",
    "ž": "z", "ź": "z", "ż": "z",
    "ß": "ss",
    "æ": "ae", "œ": "oe",
}


def check_identifier(name: str, *, kind: str = "identifier", max_length: int = 255) -> str:
    """Validate an untrusted identifier, returning it unchanged.

    ``max_length`` is the dialect's limit (63 bytes for PostgreSQL). A
    name over the limit is refused rather than truncated: two distinct
    columns truncated to the same 63 characters would silently become
    one column in the generated view.
    """
    if not isinstance(name, str) or not name.strip():
        raise UnsafeIdentifierError(f"Refusing empty {kind} name.")
    if "\x00" in name:
        raise UnsafeIdentifierError(
            f"Refusing {kind} name {name!r}: contains a NUL byte."
        )
    if len(name) > max_length:
        raise UnsafeIdentifierError(
            f"Refusing {kind} name of {len(name)} characters: "
            f"the target dialect allows at most {max_length}."
        )
    return name


def quote_identifier(name: str, *, quote: str = '"', kind: str = "identifier",
                     max_length: int = 255) -> str:
    """Return ``name`` as a single quoted SQL identifier.

    ``quote_identifier('x"; DROP TABLE t; --')`` returns
    ``'"x""; DROP TABLE t; --"'`` — one identifier that happens to look
    like an injection attempt, which is exactly what it is. The doubled
    quote is the standard escape understood by PostgreSQL, SQLite and
    DuckDB alike.
    """
    check_identifier(name, kind=kind, max_length=max_length)
    return f"{quote}{name.replace(quote, quote * 2)}{quote}"


def quote_qualified(
    parts: str | Sequence[str],
    *,
    quote: str = '"',
    max_length: int = 255,
) -> str:
    """Quote a (possibly qualified) name given as *parts*, not as a string.

    Deliberately takes a sequence rather than splitting a dotted string:
    a crosswalk asset name for a file silo really is ``accounts.parquet``
    (see ``CSVConnector`` / ``ParquetConnector``), so splitting on ``.``
    would turn one identifier into two and point the generated SQL at a
    schema called ``accounts``. A caller that does want
    ``public.customers_es`` passes ``["public", "customers_es"]``.
    """
    if isinstance(parts, str):
        parts = [parts]
    if not parts:
        raise UnsafeIdentifierError("Refusing an empty qualified name.")
    return ".".join(
        quote_identifier(p, quote=quote, kind="object name", max_length=max_length)
        for p in parts
    )


def slugify(name: str, *, max_length: int = 60, fallback: str = "col") -> str:
    """Fold an arbitrary name into a safe ``[a-z0-9_]`` slug.

    Used for dbt model names, file names and Cypher keys — places where
    quoting is not available. Collapses every run of unallowed
    characters to a single ``_``, and prefixes ``_`` when the result
    would start with a digit (illegal as an unquoted identifier).
    """
    folded = "".join(_FOLD.get(ch, ch) for ch in name)
    folded = "".join(
        ch if (ch.isascii() and (ch.isalnum() or ch == "_")) else "_"
        for ch in folded.lower()
    )
    while "__" in folded:
        folded = folded.replace("__", "_")
    slug = folded.strip("_")[:max_length].strip("_")
    if not slug:
        return fallback
    if slug[0].isdigit():
        slug = f"_{slug}"
    return slug


def unique_slug(base: str, taken: Iterable[str], *, max_length: int = 60) -> str:
    """Return ``base``, or ``base_2`` / ``base_3`` … if already used."""
    taken = set(taken)
    if base not in taken:
        return base
    for n in range(2, 1000):
        candidate = f"{base[: max_length - 4]}_{n}"
        if candidate not in taken:
            return candidate
    raise ValueError(f"cannot allocate a unique slug for {base!r}")