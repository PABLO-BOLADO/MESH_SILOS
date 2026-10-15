"""MongoDB connector — read-only, document-store aware.

MongoDB is not SQL, so it cannot go through :class:`SQLAlchemyConnector`; it
needs its own connector, which is what this is.

The model
---------
A **collection** is the asset. Documents are schemaless, so the "columns" are
the union of the *field paths* sampled from a bounded number of documents.
Nested documents contribute dotted paths (``address.city``) and an array
contributes the path of the array itself (``tags``) rather than one column per
index — an index would be a different "column" per document, which is not a
schema.

The sample is bounded on purpose (``_SAMPLE_DOCS``): a collection with 50 000
distinct keys is a data-quality problem, not a schema, and turning it into a
50 000-column asset would bury the schema that is really there.

Read-only
---------
Every call this module makes is a read — ``list_collection_names``,
``list_database_names``, ``estimated_document_count`` and ``find``. There is no
insert, update, delete or command that could write, and the connector holds no
code path that composes one. That is the same guarantee the SQL connectors
enforce at the driver; here it is enforced by the surface being read-only.

The URI
-------
``mongodb://user:pass@host:27017/db?tls=true`` — the database is optional. With
none named, the first non-administrative database on the server is used, so a
URI that only points at a host still works. ``mongo://`` is accepted as an
alias.

Two query parameters name a *local file* (``tlsCertificateKeyFile``,
``tlsCAFile``), so they are declared in :data:`LOCAL_FILE_PARAMS` and checked
against the data root like every other connector's local files.
"""

from __future__ import annotations

import logging
import urllib.parse
from typing import Any, Iterator

from .base import SiloAsset
from .registry import register

logger = logging.getLogger(__name__)

#: Query parameters this connector reads as a *local file* on this host.
#: The API's data-root boundary reads this declaration; without it a Mongo URI
#: could name a certificate anywhere on the machine.
LOCAL_FILE_PARAMS: dict[str, tuple[str, ...]] = {
    "mongodb": ("tlsCertificateKeyFile", "tlsCAFile"),
    "mongo": ("tlsCertificateKeyFile", "tlsCAFile"),
}

#: Documents sampled per collection to work out the field paths. Bounded: the
#: point is the schema, not the data.
_SAMPLE_DOCS = 200

#: Hard ceiling on field paths per collection, so a pathological document
#: cannot turn one collection into an asset nobody can read.
_MAX_FIELDS = 2000

#: Databases that are the server's own bookkeeping, never a business silo.
_SYSTEM_DATABASES = frozenset({"admin", "local", "config"})


def _flatten(value: Any, prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Yield ``(dotted_path, value)`` for the scalar leaves of a document.

    A nested document recurses; an array is a leaf (its *elements* are values
    of one field, not separate fields) — and if its elements are documents,
    the first element is flattened too, so ``items.sku`` is a field when
    ``items`` is an array of line items.
    """
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(child, dict):
                yield from _flatten(child, path)
            elif isinstance(child, list):
                yield path, child
                if child and isinstance(child[0], dict):
                    yield from _flatten(child[0], path)
            else:
                yield path, child
    else:
        yield prefix, value


def _value_at(doc: Any, path: str) -> Any:
    """Follow a dotted ``path`` into a document, returning ``None`` if absent."""
    current = doc
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


class MongoConnector:
    """Read-only MongoDB connector. Requires the optional ``pymongo`` package."""

    def __init__(self, uri: str, silo_name: str) -> None:
        try:
            import pymongo
        except ImportError as exc:
            raise SystemExit(
                "pymongo is required for the MongoDB connector. "
                "Install with `uv pip install pymongo` (or `pip install "
                "'mesh-silos[mongo]'`)."
            ) from exc
        self._uri = uri
        self._silo = silo_name
        parsed = urllib.parse.urlparse(uri)
        self._db_name = (parsed.path or "").lstrip("/").split("/")[0]
        # ``connect=False`` defers the connection until the first operation,
        # so ``silo add`` does not block on an unreachable server; the first
        # read is where a failure should surface.
        self._client = pymongo.MongoClient(uri, connect=False)

    # ---- database selection --------------------------------------------

    def _db(self) -> Any:
        if self._db_name:
            return self._client[self._db_name]
        names = [
            n for n in self._client.list_database_names() if n not in _SYSTEM_DATABASES
        ]
        if not names:
            raise ValueError(
                f"mongo silo {self._silo!r}: the URI names no database and the "
                "server has none to fall back to"
            )
        return self._client[sorted(names)[0]]

    def _sample_fields(self, collection: Any) -> tuple[list[str], int]:
        seen: set[str] = set()
        sampled = 0
        for doc in collection.find({}, limit=_SAMPLE_DOCS):
            sampled += 1
            for path, _value in _flatten(doc):
                seen.add(path)
                if len(seen) >= _MAX_FIELDS:
                    return sorted(seen), sampled
        return sorted(seen), sampled

    # ---- the Connector surface -----------------------------------------

    def assets(self) -> list[SiloAsset]:
        db = self._db()
        out: list[SiloAsset] = []
        for name in sorted(db.list_collection_names()):
            if name.startswith("system."):
                continue
            collection = db[name]
            try:
                fields, sampled = self._sample_fields(collection)
            except Exception as exc:  # noqa: BLE001 - one bad collection must not sink the silo
                logger.warning(
                    "mongo silo %r: skipping collection %r — %s",
                    self._silo, name, exc,
                )
                continue
            try:
                count = int(collection.estimated_document_count())
            except Exception:  # noqa: BLE001 - an estimate that fails is -1, not a crash
                count = -1
            out.append(
                SiloAsset(
                    silo=self._silo,
                    name=name,
                    kind="collection",
                    columns=tuple(fields),
                    location=self._uri,
                    row_count=count,
                    extras={"sampled_documents": sampled},
                )
            )
        return out

    def iter_rows(
        self,
        asset: str,
        *,
        schema: str = "",
        catalog: str = "",
        chunk_size: int = 10_000,
    ) -> Iterator[dict[str, Any]]:
        for doc in self._db()[asset].find({}):
            yield {path: value for path, value in _flatten(doc)}

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        limit: int | None = None,
    ) -> Iterator[Any]:
        cursor = self._db()[asset].find({}, {column: 1})
        if limit is not None:
            cursor = cursor.limit(int(limit))
        for doc in cursor:
            yield _value_at(doc, column)

    def close(self) -> None:
        self._client.close()

    @property
    def silo_name(self) -> str:
        return self._silo


def _factory(uri: str, name: str) -> MongoConnector:
    return MongoConnector(uri, name)


register("mongodb", _factory)
register("mongo", _factory)
