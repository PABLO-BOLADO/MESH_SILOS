"""The `/api/artifacts` consumer, pinned against the shape the API returns.

## What this module was, and what it became

It started as a **temporary bridge** with `xfail` on its two assertions: BACK-B2
changed the body from a bare array to
`{items, produced_groups, missing_groups}`, the client still declared
`Promise<ArtifactEntry[]>` and called `raw.map(...)`, and every gate stayed green
because every gate tests code this band owns. Documenting a breaking change is not
verifying it, so the bridge existed to go red.

**The front band fixed the consumer while this goal was running**, so the bridge
never got to be red on delivery: `frontend/lib/verified-api.ts` now declares
`ArtifactListing` (`items`, `produced_groups`, `missing_groups`) and
`frontend/app/artifacts/page.tsx` maps over `raw.items` `[M]`.

It is no longer a bridge: it is the guard that the fix **stays**. Both directions
are asserted — the server still sends the envelope, and the client still reads it —
because a one-directional check cannot tell a correct pair from a pair that drifted
back together. The failure message names the file and the contract, so whoever
reverts the client is told where to look rather than left with a red they cannot
place.

## What it deliberately does not do

* It **reads the front band's files as text and compiles nothing.** They are not
  this band's to build, and a test that needed a TypeScript toolchain could not run
  on the appliance.
* It cannot tell whether the client reads the fields *correctly*, only that it
  reads the right ones. The page render is
  `tools/_browser_journeys.py::journey_artifacts_envelope`, which asserts that the
  number of rendered rows equals `len(items)` from the endpoint — the check this
  project has used against six earlier defects.
* It does not duplicate `PRODUCED_BY_EVERY_PATH` on the client: it asserts the
  client reads the **server's** two lists, not that it knows what may be in them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

#: The two files whose disagreement with the API was the defect.
_CLIENT = REPO / "frontend" / "lib" / "verified-api.ts"
_PAGE = REPO / "frontend" / "app" / "artifacts" / "page.tsx"


def _text(path: Path) -> str:
    """The file, or a skip that names what is missing.

    A missing front file is not this band's failure: the front band may rename or
    restructure it, and a red here would be a false alarm about *their* tree.
    """
    if not path.is_file():
        pytest.skip(f"{path.relative_to(REPO).as_posix()} is not in this tree")
    return path.read_text(encoding="utf-8", errors="replace")


def _declares_array(text: str) -> str | None:
    """The offending declaration, if `getArtifactsVerified` still promises an array."""
    match = re.search(
        r"getArtifactsVerified\s*\(\s*\)\s*:\s*Promise<\s*ArtifactEntry\s*\[\s*\]\s*>",
        text,
    )
    return match.group(0) if match else None


def _maps_over_the_body(text: str) -> str | None:
    """The offending call, if the page maps over the body instead of `items`."""
    match = re.search(
        r"getArtifactsVerified\s*\(\s*\)\s*\.then\s*\(\s*\(\s*(\w+)\s*\)\s*=>\s*\1\.map\(",
        text,
    )
    return match.group(0) if match else None


def _reads_items(text: str) -> str | None:
    """The `X.items.map(...)` call, when the page consumes the envelope.

    Deliberately loose about what comes before it: the real page builds an object
    literal (`(raw) => ({ items: raw.items.map(...) })`), which a stricter pattern
    for `=> raw.items.map(` rejected — the positive half of a contract that refuses
    the correct implementation is worse than no positive half `[M]`.
    """
    match = re.search(r"\b\w+\.items\.map\(", text)
    return match.group(0) if match else None


class TestTheProducerSpeaksTheEnvelope:
    def test_the_endpoint_returns_the_three_keys(self):
        """The premise. If this stops being true, the rest is meaningless."""
        import mesh_silos.backend.app as app

        payload = app._artifact_payload(None)
        assert isinstance(payload, dict), payload
        assert set(payload) >= {"items", "produced_groups", "missing_groups"}, sorted(payload)


class TestTheConsumerReadsIt:
    def test_the_client_declares_the_envelope_and_not_an_array(self):
        client = _text(_CLIENT)
        offending = _declares_array(client)
        assert offending is None, (
            "frontend/lib/verified-api.ts declares "
            f"`{offending}` for `getArtifactsVerified`, while GET /api/artifacts "
            "returns `{\"items\", \"produced_groups\", \"missing_groups\"}` "
            "(docs/CLOSURE_BACK.md § CONTRATO PARA LA BANDA DEL FRONT). "
            "This is the shape that produced `TypeError: raw.map is not a function`."
        )
        # And positively: the interface it declares is the one the server sends.
        assert "items" in client, "the client's type does not name `items`"
        assert "produced_groups" in client, (
            "the client's type does not name `produced_groups`; a client that reads "
            "only `items` silently drops the distinction this field exists for"
        )
        assert "missing_groups" in client, "the client's type does not name `missing_groups`"

    def test_the_page_maps_over_items(self):
        page = _text(_PAGE)
        offending = _maps_over_the_body(page)
        assert offending is None, (
            "frontend/app/artifacts/page.tsx calls "
            f"`{offending}` — the body is the envelope object, not an array, so the "
            "page throws during hydration. It must map over `raw.items`."
        )
        assert _reads_items(page), (
            "the page does not map over `items`. Either it reads the body as an "
            "array again (the original defect) or it renders something other than "
            "the endpoint's entries."
        )


class TestThePatternsAreNotVacuous:
    """A regex that stopped matching would make every assertion above pass on anything."""

    def test_the_array_declaration_pattern_matches_what_it_is_meant_to_catch(self):
        synthetic = "export async function getArtifactsVerified(): Promise<ArtifactEntry[]> {"
        assert _declares_array(synthetic), (
            "the regex no longer recognises `Promise<ArtifactEntry[]>`, so "
            "test_the_client_declares_the_envelope_and_not_an_array could pass on "
            "any file"
        )

    def test_the_map_pattern_matches_what_it_is_meant_to_catch(self):
        synthetic = "() => getArtifactsVerified().then((raw) => raw.map(toArtifact)),"
        assert _maps_over_the_body(synthetic), (
            "the regex no longer recognises the `.map` call, so "
            "test_the_page_maps_over_items could pass on any file"
        )

    def test_the_items_pattern_matches_the_fixed_shape(self):
        for synthetic in (
            "getArtifactsVerified().then((raw) => raw.items.map(toArtifact))",
            "getArtifactsVerified().then((raw) => ({ items: raw.items.map(toArtifact) }))",
        ):
            assert _reads_items(synthetic), (
                "the regex does not recognise `X.items.map(`, so the positive half "
                f"of the contract would fail on a correct client: {synthetic!r}"
            )

    def test_the_fixed_shapes_are_not_flagged(self):
        fixed_client = (
            "export async function getArtifactsVerified(): Promise<ArtifactListing> {\n"
            "  return fetchVerified<ArtifactListing>('/artifacts');\n"
            "}"
        )
        fixed_page = "() => getArtifactsVerified().then((raw) => raw.items.map(toArtifact)),"
        assert _declares_array(fixed_client) is None
        assert _maps_over_the_body(fixed_page) is None
