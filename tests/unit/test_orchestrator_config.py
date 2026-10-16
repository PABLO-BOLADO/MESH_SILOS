"""The pool size and batch size are configuration, not literals.

Both orchestrator pools were `ThreadPoolExecutor(max_workers=4)`, and the
candidate batch was a module constant. That is three numbers that decide how the
pipeline behaves on a given machine, chosen once and never measured against one.
They are now `OrchestratorConfig.threads` (derived from the host when unset) and
`OrchestratorConfig.candidate_batch`.

This module pins the derivation and the wiring. The *value* of the cap is
justified by measurement in `tools/_measure_threads.py` and recorded on
`_MAX_THREADS`; asserting the number here as well would only duplicate it.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mesh_silos.matching import OrchestratorConfig, weave
from mesh_silos.matching.orchestrator import _MAX_THREADS, _default_threads


class TestDefaultThreads(unittest.TestCase):

    def test_an_explicit_env_var_wins(self):
        with mock.patch.dict(os.environ, {"MESH_THREADS": "3"}):
            self.assertEqual(_default_threads(), 3)

    def test_the_env_var_is_not_capped(self):
        """An operator asking for 32 threads gets 32.

        The cap exists to pick a *default* on a wide host, not to overrule
        someone who has measured their own machine.
        """
        with mock.patch.dict(os.environ, {"MESH_THREADS": "32"}):
            self.assertEqual(_default_threads(), 32)

    def test_the_env_var_is_clamped_to_at_least_one(self):
        with mock.patch.dict(os.environ, {"MESH_THREADS": "0"}):
            self.assertEqual(_default_threads(), 1)

    def test_a_non_integer_env_var_falls_back_instead_of_raising(self):
        with mock.patch.dict(os.environ, {"MESH_THREADS": "many"}):
            with self.assertLogs("mesh_silos.matching.orchestrator", level="WARNING"):
                value = _default_threads()
        self.assertGreaterEqual(value, 1)

    def test_the_host_count_is_capped(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MESH_THREADS", None)
            with mock.patch("os.process_cpu_count", return_value=64, create=True):
                self.assertEqual(_default_threads(), _MAX_THREADS)

    def test_a_small_host_gets_a_small_pool(self):
        """The point of deriving it: a two-core laptop must not get four."""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MESH_THREADS", None)
            with mock.patch("os.process_cpu_count", return_value=2, create=True):
                self.assertEqual(_default_threads(), 2)

    def test_a_host_that_reports_nothing_still_gives_one_thread(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MESH_THREADS", None)
            with mock.patch("os.process_cpu_count", return_value=None, create=True), \
                    mock.patch("os.cpu_count", return_value=None):
                self.assertEqual(_default_threads(), 1)


class TestOrchestratorConfig(unittest.TestCase):

    def test_the_new_knobs_have_documented_defaults(self):
        cfg = OrchestratorConfig()
        self.assertIsNone(
            cfg.threads,
            msg="threads must default to None so the host count is used; a "
                "number here would be a literal again, one layer down",
        )
        self.assertGreater(cfg.candidate_batch, 0)

    def test_the_config_is_importable_from_the_package(self):
        """It is how a caller configures `weave`, so it must be reachable."""
        import mesh_silos.matching as matching

        self.assertIn("OrchestratorConfig", matching.__all__)


_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"


def _dni(number: int) -> str:
    """A *valid* Spanish DNI: 8 digits plus its check letter.

    Valid matters: `signature_from_values` classifies the column as
    ``CType.NIF_ES`` from the values, and a wrong check letter means the
    fixture yields no identifier evidence and therefore no pairs to compare.
    """
    return f"{number:08d}{_LETTERS[number % 23]}"


class TestTheKnobsAreWired(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_orch_cfg_")
        self.root = Path(self._tmp.name)
        numbers = [11111111, 22222222, 33333333, 44444444, 55555555, 66666666]
        for name, labels in (
            ("a", ["uno", "dos", "tres", "cuatro", "cinco", "seis"]),
            ("b", ["one", "two", "three", "four", "five", "six"]),
        ):
            path = self.root / f"{name}.sqlite"
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE t (dni TEXT, label TEXT)")
            con.executemany(
                "INSERT INTO t VALUES (?, ?)",
                [(_dni(n), label) for n, label in zip(numbers, labels)],
            )
            con.commit()
            con.close()

    def tearDown(self):
        self._tmp.cleanup()

    def _open(self) -> list:
        from mesh_silos.connectors import open_silo

        return [
            open_silo(f"sqlite:{p}", name=p.stem)
            for p in sorted(self.root.glob("*.sqlite"))
        ]

    def test_threads_and_batch_change_nothing_about_the_result(self):
        """The knobs are performance levers, not behaviour levers.

        A one-thread pool with a one-pair batch must produce the identical
        graph — same pairs, same evidence — as the defaults. If it does not,
        the pipeline has an order dependency that the pool size can expose.
        """
        def run(cfg: OrchestratorConfig):
            conns = self._open()
            try:
                graph = weave(conns, config=cfg)
                return sorted(
                    (
                        p.left.silo, p.left.asset, p.left.column,
                        p.right.silo, p.right.asset, p.right.column,
                        p.promotion,
                    )
                    for p in graph.all_pairs()
                )
            finally:
                for c in conns:
                    c.close()

        serial = run(OrchestratorConfig(threads=1, candidate_batch=1))
        default = run(OrchestratorConfig())
        self.assertEqual(serial, default)
        self.assertGreater(len(default), 0, "the fixture produced no pairs to compare")


if __name__ == "__main__":
    unittest.main()
