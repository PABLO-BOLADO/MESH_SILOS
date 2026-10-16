"""``_validate_uri`` must return a pair that rebuilds into a usable URI.

The contract is a pair, not a URI: ``register_silo`` does

    scheme, remainder = _validate_uri(uri)
    final_uri = f"{scheme}:{remainder}"

so the remainder has to be **the text that follows the colon of the scheme it
was paired with**. Anything else silently produces a string that is not a URL.

It did. The ``dsn`` branch rewrote the *inner* DSN — the one with the
``sqlalchemy+`` wrapper stripped, because that is what SQLAlchemy parses — and
returned that as the remainder, while the caller re-prefixed the full scheme. So

    sqlalchemy+sqlite:///C:/data/x.db

round-tripped to

    sqlalchemy+sqlite:sqlite:///C:/data/x.db

and ``POST /api/silos`` answered ``MESH_E001: Connector URI invalid: Could not
parse SQLAlchemy URL from given URL string``. Registering a SQLAlchemy silo whose
database is a **local file** — ``sqlalchemy+sqlite``, ``sqlalchemy+duckdb``, any
dialect where the database component is a path — was impossible through the API,
while working fine from the CLI, which never calls this function. And the fix
that *checks* the path (U-04's data-root boundary) is what introduced it: before
that the branch returned the untouched remainder, which happened to rebuild.

Nothing caught it because every API test used a scheme whose remainder happened
to reconstruct correctly — ``sqlite:`` (a ``path`` scheme, different branch) and
``csv:``, and for the remote dialects only the query string, never the database.

So the property is asserted directly and generically: **rebuild the pair and
require that it parses and opens**. That is what the caller does with it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from mesh_silos.backend import app as app_mod
from mesh_silos.connectors import open_silo

pytest.importorskip("sqlalchemy", reason="sqlalchemy not installed")


@pytest.fixture(scope="module", autouse=True)
def _roots(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("uri-round-trip")
    (root / "shop.db").parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / "shop.db")
    conn.execute("CREATE TABLE t (a TEXT)")
    conn.commit()
    conn.close()
    (root / "t.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    return root


def _rebuild(uri: str, root: Path) -> str:
    """Exactly what ``register_silo`` does with the pair."""
    scheme, remainder = app_mod._validate_uri(uri, root=root)
    return f"{scheme}:{remainder}"


class TestThePairRebuilds:
    @pytest.mark.parametrize(
        "template",
        [
            "sqlalchemy+sqlite:///{db}",
            # The dialect+driver form the connector's docstring documents.
            "sqlite:{db}",
            "csv:{csv}",
        ],
    )
    def test_a_local_database_round_trips_and_opens(self, template: str, _roots: Path):
        target = _roots / ("shop.db" if "sqlalchemy" in template or template.startswith("sqlite") else "t.csv")
        final = _rebuild(template.format(db=target, csv=target), _roots)
        connector = open_silo(final, name="round-trip")
        connector.close()

    def test_the_doubled_scheme_cannot_come_back(self, _roots: Path):
        """The exact string the bug produced, asserted absent.

        A generic "it parses" would also catch it, but naming the symptom is
        what makes a future failure legible: a doubled scheme is a *specific*
        mistake and it should read as one.
        """
        final = _rebuild(f"sqlalchemy+sqlite:///{_roots / 'shop.db'}", _roots)
        assert final.startswith("sqlalchemy+sqlite:"), final
        assert ":sqlite:" not in final, f"the scheme was doubled: {final}"

    def test_the_dialect_survives_the_round_trip(self, _roots: Path):
        """The rebuild must not flatten the dialect away.

        ``sqlalchemy`` alone would still work — the connector strips the wrapper
        and reads the dialect from the remainder — but dropping it would lose
        the operator's explicit choice of driver, which is the whole point of
        the ``sqlalchemy+<dialect>[+<driver>]`` form.

        Asserted on ``drivername`` and not ``get_backend_name()``: the latter
        splits on ``+`` and returns just ``sqlalchemy``, so it cannot tell the
        two forms apart — which is exactly the distinction this test is about.
        """
        from sqlalchemy.engine import make_url

        final = _rebuild(f"sqlalchemy+sqlite:///{_roots / 'shop.db'}", _roots)
        assert make_url(final).drivername == "sqlalchemy+sqlite"

    def test_the_database_still_points_at_the_file_that_was_checked(self, _roots: Path):
        """The property the rewrite exists for: checked file == opened file."""
        from sqlalchemy.engine import make_url

        final = _rebuild(f"sqlalchemy+sqlite:///{_roots / 'shop.db'}", _roots)
        opened = Path(make_url(final).database or "")
        assert opened.resolve() == (_roots / "shop.db").resolve()

    def test_a_relative_database_is_made_absolute(self, _roots: Path, monkeypatch):
        """A relative path is joined to the root for the check, so it must be
        the one that is opened — otherwise the boundary cleared a file nobody
        opened."""
        from sqlalchemy.engine import make_url

        monkeypatch.chdir(_roots)
        final = _rebuild("sqlalchemy+sqlite:///shop.db", _roots)
        opened = Path(make_url(final).database or "")
        assert opened.is_absolute(), f"relative database passed through: {final}"

    def test_a_remote_dialect_with_a_query_string_round_trips(self, _roots: Path):
        """The branch that hid the bug: no local database, so no rewrite.

        The remote DSN test only ever checked the query string, which is why the
        database branch could be wrong for as long as it was.
        """
        final = _rebuild(
            "sqlalchemy+postgresql+psycopg://svc@w.invalid/app?sslmode=disable", _roots
        )
        assert final == "sqlalchemy+postgresql+psycopg://svc@w.invalid/app?sslmode=disable"
