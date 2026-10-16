"""H3 — the catalogues cannot be silently incomplete.

``t()`` returns the key when an entry is missing, which keeps a caller from
crashing but also *hides* an incomplete catalogue: the screen shows
``errors.silo_not_registered`` in a corner and nothing complains. This test
closes that hole. It walks ``mesh_silos/`` for every ``t("…")`` / ``tp("…")``
call, collects the literal keys, and fails when a used key is missing from
**either** language, or when the two catalogues disagree about which keys exist.

Three further checks, because "not missing" is not the same as "correct":

* the scan must have found a plausible number of keys, so an empty scan (a
  rename of ``t``, a broken walk) cannot pass vacuously;
* a key that is defined but never used must be a **deliberate** entry in
  :data:`DEFINED_BUT_UNUSED`, so dead entries are a decision, not rot;
* a key's ``{placeholders}`` must be the same set in every language, so a
  translation cannot silently drop ``{name}`` and ship a half-rendered message.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from mesh_silos.i18n import available_langs, flat_keys, t

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "mesh_silos"

#: Call names that resolve a catalogue key: ``t``/``tp`` and the CLI's aliases.
CALL_NAMES = {"t", "tp", "_t", "_tp"}

#: A catalogue key: at least two dotted, lower-snake segments.
KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$")

#: Keys defined in the catalogue that no product code uses yet. Listed on
#: purpose: adding another dead key must be an edit here, not a silent drift.
DEFINED_BUT_UNUSED = frozenset({
    "app.tagline",
    "verify.ok",
    "verify.fail",
})

#: The floor on the number of used keys the scan must find. A scan that walks
#: nothing would otherwise pass every "used key is defined" assertion.
MIN_USED_KEYS = 20


def _call_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _used_keys() -> set[str]:
    """Every literal catalogue key passed to ``t``/``tp`` anywhere in the package."""
    keys: set[str] = set()
    for path in sorted(PKG.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            if _call_name(node.func) not in CALL_NAMES:
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                if KEY_RE.match(first.value):
                    keys.add(first.value)
    return keys


class TestCatalogueCoverage:
    def test_at_least_english_and_spanish_ship(self):
        assert {"en", "es"} <= set(available_langs())

    def test_the_scan_is_not_vacuous(self):
        used = _used_keys()
        assert len(used) >= MIN_USED_KEYS, (
            f"the AST scan found only {len(used)} catalogue keys; either the "
            f"product stopped calling t()/tp() or the scan is broken"
        )

    def test_every_used_key_is_defined_in_every_language(self):
        used = _used_keys()
        for lang in available_langs():
            missing = sorted(used - flat_keys(lang))
            assert not missing, (
                f"catalogue {lang!r} is missing {len(missing)} used key(s): {missing}. "
                f"t() would return the raw key to a person."
            )

    def test_languages_declare_exactly_the_same_keys(self):
        langs = available_langs()
        assert len(langs) >= 2, langs
        reference = flat_keys(langs[0])
        for lang in langs[1:]:
            other = flat_keys(lang)
            only_ref = sorted(reference - other)
            only_other = sorted(other - reference)
            assert not only_ref and not only_other, (
                f"{lang!r} and {langs[0]!r} disagree about which keys exist: "
                f"only in {langs[0]!r}: {only_ref}; only in {lang!r}: {only_other}"
            )

    def test_defined_but_unused_keys_are_deliberate(self):
        defined = flat_keys(available_langs()[0])
        unused = defined - _used_keys()
        assert unused == DEFINED_BUT_UNUSED, (
            f"the set of defined-but-unused keys changed. Newly unused: "
            f"{sorted(unused - DEFINED_BUT_UNUSED)}; no longer unused: "
            f"{sorted(DEFINED_BUT_UNUSED - unused)}. Update DEFINED_BUT_UNUSED "
            f"deliberately, or wire the key."
        )

    def test_placeholders_match_across_languages(self):
        used = _used_keys()
        fields = re.compile(r"{(\w+)}")
        for key in sorted(used):
            per_lang = {lang: fields.findall(t(key, lang=lang)) for lang in available_langs()}
            reference = set(per_lang[available_langs()[0]])
            for lang, found in per_lang.items():
                assert set(found) == reference, (
                    f"{key!r} placeholders differ in {lang!r}: "
                    f"{sorted(set(found))} != {sorted(reference)}"
                )
