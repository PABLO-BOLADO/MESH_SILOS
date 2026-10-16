"""``python -m mesh_silos`` entry point — dispatcher to the right command.

Default behaviour (no args, or ``launch``/``ui``/``desktop``): start the
one-click launcher that boots the API and opens the UI in an application
window.

**The imports below are absolute, and that is load-bearing.** They were
relative (``from .launcher import main``), which is correct for
``python -m mesh_silos`` — the interpreter sets ``__package__`` and the
relative import resolves — and *wrong for every bundled build*. PyInstaller
(and any other tool that treats this file as the entry script) executes it as
``__main__`` with no parent package, so the first import raised::

    ImportError: attempted relative import with no known parent package

Measured on this machine by running ``dist/mesh_silos.exe``, which is the only
way it could have been found: the binary built, started, and died before
opening a port. An absolute import works under both, and it also makes
``python mesh_silos/__main__.py`` work, which the relative form never did.
``tests/integration/test_entry_point_runs_as_a_script.py`` runs this file as a
script for exactly that reason.
"""

from __future__ import annotations

import sys

from mesh_silos import logboot


def main() -> int:
    # Before the dispatch, not inside one branch: the CLI path needs this at
    # least as much as the launcher does, and a windowed build discards both.
    if logboot.logging_requested():
        logboot.tee_stdio()
    if len(sys.argv) <= 1 or sys.argv[1] in ("launch", "ui", "desktop"):
        from mesh_silos.launcher import main as launcher_main

        return launcher_main()
    # Otherwise defer to the existing argparse CLI.
    from mesh_silos.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
