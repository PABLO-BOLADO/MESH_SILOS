"""Generate the SBOM from ``pyproject.toml``, not from a hand-copied list.

The previous generator (``gen_sbom.sh``) carried its dependency list by
hand. It had drifted: it named **three** runtime dependencies
(pyarrow, PyYAML, SQLAlchemy) while ``[project.dependencies]`` declares
**eleven** — argon2-cffi, cryptography, openpyxl, fastapi, starlette,
pydantic and uvicorn were missing, even though the server stack is a hard
requirement because ``python -m silos_mesh`` boots FastAPI. An SBOM that
understates the closure is worse than none: it is a custody document that
is wrong.

This reads the real source of truth — ``[project.dependencies]`` and every
``[project.optional-dependencies]`` extra — so a new dependency appears in
the SBOM automatically and the two can no longer disagree. A dependency
that is declared but not importable in this environment is emitted with
``"present": false`` rather than dropped, so the SBOM describes the
package, not the machine it ran on.

It is Python, not ``.sh``: this host has no POSIX shell, which is why the
old script could not be run here at all.

Run:  python tools/gen_sbom.py > sbom.json
"""

from __future__ import annotations

import importlib.metadata
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: A PEP 508 requirement's leading distribution name, before any version
#: specifier, extra or marker.
_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _load_pyproject() -> dict:
    try:
        import tomllib  # Python 3.11+
        return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    except ModuleNotFoundError:  # pragma: no cover - 3.10 and below
        import tomli  # type: ignore[import-not-found]

        return tomli.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


def _distribution_name(requirement: str) -> str:
    m = _NAME.match(requirement)
    if not m:
        raise ValueError(f"cannot read a distribution name from {requirement!r}")
    return m.group(1)


def _component(name: str, *, optional: bool) -> dict:
    try:
        version = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        comp = {"type": "library", "name": name, "present": False}
        if optional:
            comp["optional"] = True
        return comp
    comp = {"type": "library", "name": name, "version": version}
    if optional:
        comp["optional"] = True
    return comp


def main() -> int:
    from silos_mesh import __version__

    data = _load_pyproject()
    project = data["project"]

    components = [_component(_distribution_name(r), optional=False)
                  for r in project.get("dependencies", [])]

    extras = project.get("optional-dependencies", {})
    seen = {_distribution_name(r).lower() for r in project.get("dependencies", [])}
    for extra_name, reqs in sorted(extras.items()):
        for r in reqs:
            dist = _distribution_name(r)
            if dist.lower() in seen:
                continue  # already reported as a runtime component or an earlier extra
            comp = _component(dist, optional=True)
            comp["extra"] = extra_name
            components.append(comp)
            seen.add(dist.lower())

    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tools": [{"name": "silos-gen-sbom", "version": __version__}],
            "component": {
                "type": "application",
                "name": "silos-mesh",
                "version": __version__,
                "licence": "EUPL-1.2",
            },
        },
        "components": components,
    }
    json.dump(sbom, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
