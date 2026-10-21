"""One pager for every list route.

The list routes grew their own pagers one at a time and two of them then
disagreed about what ``total`` meant, which is how a client ends up unable to
tell "there is nothing more" from "I filtered too hard". One definition:

* ``total`` is after **every** filter, so a client's pager is real;
* ``count`` is the size of the window actually returned, so "showing 50 of
  3 000" needs no arithmetic on the client;
* ``limit`` comes back clamped, so a caller that asked for more than
  :data:`_MAX_PAGE` can see what it got rather than assume.

It also carries :func:`silo_summary`, because the shape of a *silo* is a paging
decision too: ``/api/silos`` returns these rather than the catalogue, and that
choice is what stops the response scaling with the warehouse. Measured at 600
tables, before: 211.6 KB and linear in the table count. After: 0.4 KB.
"""

from __future__ import annotations

from typing import Any, Callable

#: Largest page any list route will serve, whatever ``limit`` asks for.
#:
#: The point of a paged endpoint is that a response has a bound. A caller that
#: asks for 10 000 gets 1 000 and a ``limit`` in the response saying so.
_MAX_PAGE = 1000

#: Page size when the caller does not choose one.
_DEFAULT_PAGE = 200


def silo_summary(silo: dict[str, Any]) -> dict[str, Any]:
    """A registered silo without its asset catalogue.

    Counting rather than listing is not a nicety: one silo in the warehouse
    fixture holds 300 tables and 2 400 columns, so the catalogue is the entire
    payload and the counts are what a dashboard actually shows. The four fields
    are the ones every consumer needed.

    ``unreadable_count`` is the fifth, and it is not a count of tables: it is
    how many things the catalogue was asked for and could not return. A silo
    with 12 tables and ``unreadable_count: 3`` is a different object from a silo
    with 12 tables and zero, and the whole point of this field is that the
    dashboard can say so without the two rendering identically.
    """
    assets = silo.get("assets") or []
    return {
        "name": silo.get("name"),
        "uri": silo.get("uri"),
        "assets": len(assets),
        "columns": sum(len(a.get("columns") or []) for a in assets),
        "rows": sum(max(0, a.get("row_count") or 0) for a in assets),
        "unreadable_count": int(silo.get("unreadable_count") or 0),
    }


def paginate(
    items: list[dict[str, Any]],
    *,
    q: str | None,
    offset: int,
    limit: int,
    searchable: Callable[[dict[str, Any]], str],
    sort_key: Callable[[dict[str, Any]], Any],
) -> dict[str, Any]:
    """Filter, sort and page a list of dicts, and report the totals.

    See the module docstring for what the four reported numbers mean and why
    they are four rather than one.
    """
    matched = items
    if q and q.strip():
        needle = q.strip().lower()
        matched = [i for i in matched if needle in searchable(i).lower()]
    ordered = sorted(matched, key=sort_key)
    total = len(ordered)
    offset = max(0, int(offset or 0))
    limit = max(1, min(_MAX_PAGE, int(_DEFAULT_PAGE if limit is None else limit)))
    window = ordered[offset : offset + limit]
    return {
        "items": window,
        "total": total,
        "count": len(window),
        "offset": offset,
        "limit": limit,
    }
