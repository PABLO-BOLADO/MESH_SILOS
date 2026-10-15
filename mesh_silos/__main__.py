"""``python -m mesh_silos`` entry point — dispatcher to the right command.

Default behaviour (no args, or ``launch``): start the one-click
launcher that boots the API and opens the UI in the browser.
"""

from __future__ import annotations

import sys


def main() -> int:
    if len(sys.argv) <= 1 or sys.argv[1] in ("launch", "ui", "desktop"):
        from .launcher import main as launcher_main

        return launcher_main()
    # Otherwise defer to the existing argparse CLI.
    from .cli import main as cli_main

    return cli_main()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
