"""Check the metadata that would be published, before it is published.

A repository whose whole argument is that its reports do not lie has a
particular exposure: ``CITATION.cff`` pointed at ``example.invalid`` and
``SECURITY.md`` asked reporters to mail ``security@silos.example.invalid``.
Both are visible from the landing page, in the first thirty seconds, and
both contradict the project's own premise. They were carried for releases
because no check ever looked at them.

**Why this inspects named fields instead of grepping for placeholders.**
A plain ``grep example.invalid`` over the tree returns hits in
``mesh_silos/cli.py`` and ``tests/unit/test_air_gap.py``, where the reserved
``.invalid`` TLD is used *deliberately*: the air-gap probe resolves and
connects to it to prove egress is blocked. Flagging those would be wrong,
and a check that cries wolf on correct code is a check that gets deleted.

So every assertion below names the file and the field it is about, and
the set of placeholder domains is checked only inside those fields.

Deliberately NOT in the CI gate. ``tools/ci.py`` runs on every push, and
this fails until the security contact is real -- which is a fact about
the release, not about the code. Run it when you mean to publish.

Run:  python tools/_verify_publication.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass

REPO = Path(__file__).resolve().parent.parent

#: Domains that mean "someone forgot to fill this in". `example.invalid`
#: and `example.com` are IANA-reserved and can never be a real contact.
PLACEHOLDER_HOSTS = ("example.invalid", "example.com", "example.org",
                     "your-domain", "changeme", "TODO", "FIXME")

#: Distribution name chosen for PyPI. Recorded here so the check fails if
#: pyproject drifts back to the taken name, which `pip install silos`
#: would silently resolve to a Selenium wrapper.
EXPECTED_DISTRIBUTION = "mesh-silos"

failures: list[str] = []
notes: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> bool:
    print(f"  [{'OK ' if ok else 'FAIL'}] {label}")
    if not ok:
        if detail:
            print(f"         {detail.strip()[:300]}")
        failures.append(label)
    return ok


def placeholder(value: str) -> str | None:
    """The placeholder token in `value`, or None if it looks real."""
    low = value.lower()
    for host in PLACEHOLDER_HOSTS:
        if host.lower() in low:
            return host
    return None


def main() -> int:
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    citation = (REPO / "CITATION.cff").read_text(encoding="utf-8")
    security = (REPO / "SECURITY.md").read_text(encoding="utf-8")

    def toml_field(key: str) -> str:
        m = re.search(rf'^{key}\s*=\s*"([^"]*)"', pyproject, re.M)
        return m.group(1) if m else ""

    def cff_field(key: str) -> str:
        m = re.search(rf'^{key}:\s*"?([^"\n]+)"?\s*$', citation, re.M)
        return m.group(1).strip().strip('"') if m else ""

    print("=== distribution identity ===")
    name = toml_field("name")
    check("pyproject name is the reserved PyPI name",
          name == EXPECTED_DISTRIBUTION,
          f"found {name!r}, expected {EXPECTED_DISTRIBUTION!r}. "
          f"`silos` on PyPI belongs to an unrelated Selenium wrapper, so "
          f"publishing under it would ship someone else's package.")

    init_version = re.search(r'__version__\s*=\s*"([^"]+)"',
                             (REPO / "mesh_silos" / "__init__.py").read_text(encoding="utf-8"))
    pv, iv, cv = toml_field("version"), (init_version.group(1) if init_version else ""), cff_field("version")
    check("version agrees across pyproject, mesh_silos.__version__ and CITATION.cff",
          pv == iv == cv and pv != "",
          f"pyproject={pv!r} __version__={iv!r} CITATION={cv!r}")

    print()
    print("=== CITATION.cff ===")
    url = cff_field("url")
    check("url is a real repository, not a placeholder",
          url.startswith("http") and placeholder(url) is None,
          f"url={url!r}")
    check("url points at the same repository the README installs from",
          "PABLO-BOLADO/MESH_SILOS" in url,
          f"url={url!r}; README and CONTRIBUTING install from "
          f"git+https://github.com/PABLO-BOLADO/MESH_SILOS")
    lic = cff_field("license")
    check("license is declared and matches pyproject", lic == "EUPL-1.2",
          f"CITATION license={lic!r}")

    print()
    print("=== SECURITY.md ===")
    # Every address in the file, so a placeholder cannot hide behind
    # being the second one.
    addresses = re.findall(r"[\w.+-]+@[\w.-]+\.\w+", security)
    check("SECURITY.md states a contact address", bool(addresses),
          "no email address found; a security policy nobody can use is "
          "not a security policy")
    bad = [a for a in addresses if placeholder(a)]
    check("every address in SECURITY.md is real",
          addresses and not bad,
          f"placeholder address(es): {bad}. This is on the landing page: "
          f"the first thing a reporter reads is an address that cannot "
          f"receive mail.")

    print()
    print("=== what this check does not do ===")
    print("  It does not verify that the repository is public, that the")
    print("  package is uploaded, or that any URL resolves. Those need")
    print("  network access and are the operator's to confirm.")

    print()
    print("=" * 66)
    if failures:
        print(f"NOT READY TO PUBLISH ({len(failures)}): " + ", ".join(failures))
        return 1
    print("THE PUBLISHED METADATA IS COMPLETE AND COHERENT")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())