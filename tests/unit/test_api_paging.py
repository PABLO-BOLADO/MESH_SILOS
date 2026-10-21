"""Paging and summaries: the two halves of the API payload fix.

`/api/silos` returned the whole catalogue — every column of every table of every
silo — which at 3 000 tables measured 1 044 KB and 17 ms. The milliseconds were
never the problem; the bytes were, because a dashboard that reads
`silos.length` and `total_columns` paid to parse a megabyte.

So there are two changes and both need pinning:

* ``silo_summary`` — a silo *counted*, not listed. The assertion that matters is
  the absence: no ``assets`` list may come back, or the payload regrows.
* ``paginate`` — one pager for the list routes, with a bounded window and a
  ``total`` that is after every filter.

The routes themselves are exercised in ``test_backend_e2e.py``, where a client
with registered silos already exists.
"""

from __future__ import annotations

import unittest

from mesh_silos.backend import paging as paging_mod


def _asset(name: str, columns: list[str], rows: int = 10, schema: str = "") -> dict:
    return {"name": name, "kind": "table", "columns": columns, "row_count": rows,
            "schema": schema}


class TestSiloSummaryDoesNotCarryTheCatalogue(unittest.TestCase):

    def test_it_counts_instead_of_listing(self):
        silo = {
            "name": "warehouse_a",
            "uri": "sqlite:/tmp/a.db",
            "assets": [_asset("t1", ["a", "b", "c"], rows=5), _asset("t2", ["x"], rows=7)],
        }
        summary = paging_mod.silo_summary(silo)
        self.assertEqual(summary["name"], "warehouse_a")
        self.assertEqual(summary["uri"], "sqlite:/tmp/a.db")
        self.assertEqual(summary["assets"], 2)
        self.assertEqual(summary["columns"], 4)
        self.assertEqual(summary["rows"], 12)

    def test_the_asset_list_is_absent(self):
        """The assertion that keeps the fix from being undone.

        Every field of the old response that made it megabytes was a list of
        assets. Counting them is the fix; carrying them and hoping a client
        ignores them is not.
        """
        summary = paging_mod.silo_summary({"name": "s", "uri": "u",
                                        "assets": [_asset("t", ["a"])]})
        self.assertNotIn("assets", [k for k in summary if isinstance(summary[k], list)])

    def test_a_silo_with_no_assets_is_not_an_error(self):
        self.assertEqual(
            paging_mod.silo_summary({"name": "empty", "uri": "u"}),
            {
                "name": "empty",
                "uri": "u",
                "assets": 0,
                "columns": 0,
                "rows": 0,
                # B1: a silo that could not be read in full must not render like
                # one that was. Zero here means "nothing failed", and the silent
                # default is what makes an old record readable.
                "unreadable_count": 0,
            },
        )

    def test_a_deferred_row_count_is_not_negative(self):
        """``-1`` means "not counted yet", and must not become ``-1`` in a total."""
        summary = paging_mod.silo_summary(
            {"name": "s", "uri": "u", "assets": [_asset("t", ["a"], rows=-1)]}
        )
        self.assertEqual(summary["rows"], 0)


class TestPaginate(unittest.TestCase):

    def _items(self, n: int) -> list[dict]:
        return [{"name": f"t{i:03d}", "columns": ["a"]} for i in range(n)]

    def _page(self, items, **kwargs):
        kwargs.setdefault("q", None)
        kwargs.setdefault("offset", 0)
        kwargs.setdefault("limit", 10)
        return paging_mod.paginate(
            items,
            searchable=lambda i: i["name"],
            sort_key=lambda i: i["name"],
            **kwargs,
        )

    def test_the_envelope_reports_a_real_total_and_the_window_size(self):
        page = self._page(self._items(25), limit=10, offset=5)
        self.assertEqual(page["total"], 25)
        self.assertEqual(page["count"], 10)
        self.assertEqual(page["offset"], 5)
        self.assertEqual(page["limit"], 10)
        self.assertEqual(page["items"][0]["name"], "t005")
        self.assertEqual(page["items"][-1]["name"], "t014")

    def test_total_is_after_every_filter(self):
        """A pager built on ``total`` must be real, not decorative."""
        page = self._page(self._items(25), q="t01", limit=100)
        self.assertEqual(page["total"], 10)  # t010..t019
        self.assertEqual(page["count"], 10)

    def test_a_limit_above_the_cap_is_clamped_and_reported(self):
        page = self._page(self._items(5000), limit=100_000)
        self.assertEqual(page["limit"], paging_mod._MAX_PAGE)
        self.assertEqual(page["count"], paging_mod._MAX_PAGE)

    def test_a_zero_or_negative_limit_still_returns_something(self):
        """A page of zero is a client bug, not a reason to return everything."""
        for bad in (0, -5):
            with self.subTest(limit=bad):
                self.assertGreaterEqual(self._page(self._items(10), limit=bad)["count"], 1)

    def test_a_negative_offset_is_clamped_to_zero(self):
        page = self._page(self._items(10), offset=-3)
        self.assertEqual(page["offset"], 0)
        self.assertEqual(page["items"][0]["name"], "t000")

    def test_an_offset_past_the_end_is_an_empty_page_not_an_error(self):
        page = self._page(self._items(10), offset=999)
        self.assertEqual(page["items"], [])
        self.assertEqual(page["total"], 10)

    def test_the_sort_is_deterministic(self):
        """Two calls must page consistently, or a client pages over nothing."""
        items = [{"name": n, "columns": ["a"]} for n in ("c", "a", "b")]
        first = self._page(items)["items"]
        second = self._page(list(reversed(items)))["items"]
        self.assertEqual([i["name"] for i in first], ["a", "b", "c"])
        self.assertEqual([i["name"] for i in second], ["a", "b", "c"])

    def test_a_blank_query_does_not_filter(self):
        self.assertEqual(self._page(self._items(5), q="   ")["total"], 5)

    def test_the_search_is_case_insensitive(self):
        items = [{"name": "Customers", "columns": ["a"]}]
        self.assertEqual(self._page(items, q="CUSTOM")["total"], 1)


class TestTheCapIsStated(unittest.TestCase):

    def test_the_page_cap_is_a_number_the_budget_can_rely_on(self):
        """`_MAX_PAGE` bounds a response, which is what makes a byte budget real."""
        self.assertIsInstance(paging_mod._MAX_PAGE, int)
        self.assertGreater(paging_mod._MAX_PAGE, 0)
        self.assertLessEqual(paging_mod._DEFAULT_PAGE, paging_mod._MAX_PAGE)


if __name__ == "__main__":
    unittest.main()
