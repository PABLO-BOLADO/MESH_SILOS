"""Every DSN shown in a docstring must actually open a connector.

Four schemes were documented and did not work:

* ``postgresql+psycopg://`` and ``mysql+pymysql://`` — the spelling is
  correct SQLAlchemy, but the registered scheme is ``sqlalchemy+``, so
  both raised ``ValueError: No connector registered``;
* ``mssql+pyodbc://?driver=...``, described as the air-gapped form;
* ``redshift://…``, in a copyable ``DSN format examples::`` block.

The first three read like documentation. The fourth was in a block a
reader pastes from. A connector reference is documentation that runs, so
it is tested like code: extract every scheme out of the connector
docstrings and probe the registry.

The list below is deliberately small and deliberate: these are the
spellings a reader is most likely to copy. It is not a claim that every
impossible URI is absent — that would be untestable. What it prevents is
the docstring advertising a form that raises.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from mesh_silos.connectors import registered_schemes

REPO = Path(__file__).resolve().parents[2]
CONNECTOR_DOCS = [
    REPO / "mesh_silos" / "connectors" / "sqlalchemy_connector.py",
    REPO / "mesh_silos" / "connectors" / "cloud.py",
]

#: Schemes a reader is plausibly going to copy out of these docstrings.
MUST_REGISTER = [
    "snowflake",
    "bigquery",
    "databricks",
    "sqlalchemy",
    "sqlalchemy+postgresql",
    "sqlalchemy+mysql",
    "sqlalchemy+mssql",
    "sqlalchemy+oracle",
]

#: Spellings documented in the past that raise. If one is ever supported,
#: this test fails and the fix is to delete the row -- deliberately, so the
#: support decision is made rather than discovered.
MUST_NOT_REGISTER = [
    "redshift",        # Redshift is Postgres-over-wire; use sqlalchemy+postgresql
    "postgresql+psycopg",   # missing the sqlalchemy+ prefix
    "mysql+pymysql",
    "mssql+pyodbc",
]


def schemes_in_docstrings() -> dict[str, list[str]]:
    """``{scheme: ['file.py:NN', ...]}`` for every *copyable* DSN.

    Only lines whose first token is a URI count. Prose that mentions a
    scheme mid-sentence is exactly how a docstring says "this does not
    work", and scanning that flagged the four fixes this file exists to
    make. A reader copies a line; a reader does not copy a paragraph.
    """
    found: dict[str, list[str]] = {}
    for path in CONNECTOR_DOCS:
        if not path.exists():
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            m = re.match(r"([a-z][a-z0-9]*(?:\+[a-z0-9]+){0,2})://\S", stripped)
            if not m:
                continue
            found.setdefault(m.group(1), []).append(f"{path.name}:{n}")
    return found


class TestDocumentedSchemesAreReal(unittest.TestCase):

    def test_the_spellings_we_advertise_are_registered(self):
        registered = set(registered_schemes())
        missing = [s for s in MUST_REGISTER if s not in registered]
        self.assertEqual(
            missing,
            [],
            msg="a scheme this module documents does not resolve; "
            "open_silo() would raise ValueError",
        )

    def test_the_spellings_that_do_not_work_stay_refused(self):
        registered = set(registered_schemes())
        wrongly = [s for s in MUST_NOT_REGISTER if s in registered]
        self.assertEqual(
            wrongly,
            [],
            msg=(
                "a previously-refused spelling now resolves. That may be good "
                "news, but the docs have to change deliberately: delete the row "
                "here and update every docstring that still says otherwise"
            ),
        )

    def test_no_docstring_shows_an_unregistered_scheme(self):
        """Catch the next one, whatever it is."""
        registered = set(registered_schemes())
        # Placeholders and prose that happen to contain "://".
        ignorable = {"http", "https", "example"}
        offenders = []
        for scheme, places in sorted(schemes_in_docstrings().items()):
            if scheme in ignorable or scheme in registered:
                continue
            offenders.append(f"{scheme} (in {', '.join(places)})")
        self.assertEqual(
            offenders,
            [],
            msg=(
                "these schemes appear in a connector docstring but are not "
                "registered; a reader copying one gets a ValueError:\n  "
                + "\n  ".join(offenders)
            ),
        )


if __name__ == "__main__":
    unittest.main()