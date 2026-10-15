"""Declared ground truth for the synthetic fixtures.

## Why this exists

``tools/golden_set.py`` scores the matcher against truth **derived from the
matcher's own evidence** — a pair is "truly a match" because ``VALUE_OVERLAP``
said so. That is circular, and the file documents the measured consequence at
length: suppress ``ValueOverlapWorker`` and the reference collapses with the
prediction (``public_data`` 148 labelled pairs → 147, F1 → ``None``;
``synthetic_bank`` 46 → 23, F1 → ``None``). An F1 that disappears when the
matcher breaks is not a measurement.

The way out is to declare the truth **next to the generator that produces the
data**, from the generator's own knowledge of which strings it wrote where. That
is this module. It is deliberately:

* **A module, not a ``golden.json`` in the silo directory.** A ``.json`` file
  beside the fixtures is itself a silo: every directory scan in the repo
  (``tools/golden_bench.py::discover``, the CLI, the tests) would weave it as an
  extra table. Truth that changes what it measures is not truth.
* **Declared in terms of value identity, which is a fact about the data.** For
  each group the builder knows it copied one list of strings into N columns, so
  those columns hold the same values. No matcher was consulted.
* **Validated at construction.** Two blatant self-contradictions raise rather
  than mislabel quietly: a column cannot be in two groups, and a column cannot
  be in a group while also being declared disjoint from another member of it.

## What it is not

It is not a claim that the matcher *should* find every group. A group is a fact
("these columns hold the same 60 strings"); whether the shipped workers detect
it is exactly the question the benchmark exists to answer. A low recall here is
information, not a defect in this file.

## The correction this file carries

``mesh_silos/fixtures/synthetic_bank/build_fixture.py`` used to say "dni / nif —
4 silos overlap on national IDs (NIF_ES ↔ NIF_PT)". That is false. ``_dni_es``
emits 8 digits plus a letter and ``_nif_pt`` emits 9 digits, so the two value
sets are disjoint by construction — measured, ``customers_es.dni`` and
``customers_pt.nif`` share nothing. The Portuguese NIF column is therefore
declared in :data:`DISJOINT_PT_NIF` below, and a manifest that labelled that pair
``match`` would have been wrong in precisely the way a hand-written truth tends
to be wrong.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

__all__ = [
    "ColumnKey",
    "DisjointPair",
    "GroundTruth",
    "GroundTruthError",
    "load_ground_truth",
]


#: ``(silo, asset, column)`` — the same triple the orchestrator refs a column
#: by, so a weave pair resolves to one of these without translation. ``silo`` is
#: the name the connector was opened under, which for a directory scan is the
#: file path without its suffix (``tools/golden_bench.py::discover``).
ColumnKey = tuple[str, str, str]


class GroundTruthError(ValueError):
    """The declared truth contradicts itself."""


@dataclass(frozen=True)
class DisjointPair:
    """Two columns positively known to hold different values.

    Declared as explicit pairs rather than as sets of mutually-different
    columns, because "every pair within this set differs" is a much stronger
    claim than it looks. The Spanish NIF is written to four columns, so those
    four are identical to each other *and* different from the Portuguese NIF;
    a set-based declaration would have asserted that two of them differ from
    each other, which is false. The earlier draft of this module did exactly
    that, and construction refused it — which is the guard working.
    """

    left: ColumnKey
    right: ColumnKey
    reason: str

    def key(self) -> frozenset[ColumnKey]:
        return frozenset({self.left, self.right})


@dataclass(frozen=True)
class GroundTruth:
    """Groups of columns that provably hold the same values, plus pairs
    positively known to differ.

    ``groups`` maps a group name to the columns holding one shared set of
    values. ``disjoint`` lists pairs that cannot share a value. Both are
    declarations about the *data*, made by whoever generated it, and neither
    consults a matcher.
    """

    fixture: str
    groups: Mapping[str, frozenset[ColumnKey]]
    disjoint: tuple[DisjointPair, ...]
    note: str = ""

    def __post_init__(self) -> None:
        owner: dict[ColumnKey, str] = {}
        for name, members in self.groups.items():
            if len(members) < 2:
                raise GroundTruthError(
                    f"group {name!r} has {len(members)} column(s); a group of one "
                    f"declares no relationship and cannot produce a match."
                )
            for key in members:
                if key in owner:
                    raise GroundTruthError(
                        f"{key} is declared in both group {owner[key]!r} and "
                        f"group {name!r}. A column holds one set of values, so "
                        f"only one of those groups can be true."
                    )
                owner[key] = name

        for pair in self.disjoint:
            if pair.left == pair.right:
                raise GroundTruthError(
                    f"disjoint pair {pair.left} lists one column twice."
                )
            lg = owner.get(pair.left)
            rg = owner.get(pair.right)
            if lg is not None and lg == rg:
                raise GroundTruthError(
                    f"group {lg!r} declares {pair.left} and {pair.right} hold the "
                    f"same values, while a disjoint pair declares they differ. "
                    f"Contradictory truth cannot be scored."
                )

        # ``label`` falls back to ``(asset, column)`` when the silo name does not
        # match, because the silo name is chosen by whoever opens the fixture — a
        # directory scan uses the file stem, an explicit run may use anything. The
        # asset name is not the caller's choice (it is the SQLite table name or
        # the file name), so it identifies the column on its own *provided* it is
        # unique across the fixture. If it is not, the fallback is refused here
        # rather than resolved arbitrarily at scoring time.
        by_asset_column: dict[tuple[str, str], list[ColumnKey]] = {}
        for key in self.columns:
            by_asset_column.setdefault((key[1], key[2]), []).append(key)
        ambiguous = {k: v for k, v in by_asset_column.items() if len(v) > 1}
        if ambiguous:
            detail = "; ".join(f"{k} -> {sorted(v)}" for k, v in sorted(ambiguous.items()))
            raise GroundTruthError(
                f"the {self.fixture} fixture declares the same (asset, column) twice: "
                f"{detail}. The silo-name fallback in label() would have to guess, "
                f"so rename one of the declarations instead."
            )

    # ------------------------------------------------------------------
    # Queries.
    # ------------------------------------------------------------------

    @property
    def columns(self) -> frozenset[ColumnKey]:
        """Every column this truth has an opinion about."""
        out: set[ColumnKey] = set()
        for members in self.groups.values():
            out |= members
        for pair in self.disjoint:
            out.add(pair.left)
            out.add(pair.right)
        return frozenset(out)

    def resolve(self, key: ColumnKey) -> ColumnKey | None:
        """Map a weave key onto a declared one, ignoring the silo name if needed.

        Exact match wins. Otherwise, if the ``(asset, column)`` pair identifies
        exactly one declared column, that is used — which is what makes the
        truth usable when the same files are opened under different silo names.
        ``None`` means this truth has no opinion about the column.
        """
        if key in self.columns:
            return key
        candidates = [k for k in self.columns if k[1] == key[1] and k[2] == key[2]]
        return candidates[0] if len(candidates) == 1 else None

    def group_of(self, key: ColumnKey) -> str | None:
        resolved = self.resolve(key)
        if resolved is None:
            return None
        for name, members in self.groups.items():
            if resolved in members:
                return name
        return None

    def is_declared_column(self, key: ColumnKey) -> bool:
        return self.resolve(key) is not None

    def label(self, left: ColumnKey, right: ColumnKey) -> tuple[str, str] | None:
        """``("match" | "non_match", basis)``, or ``None`` when undetermined.

        ``None`` is the common case and is the honest answer: two columns the
        generator never related are not evidence for either class, and labelling
        them anyway is how a golden set becomes an opinion — or, if they were
        labelled ``non_match``, how precision gets inflated by pairs nobody
        disputes.

        A declared disjoint pair is checked before the group comparison, because
        it is the more specific statement; the two cannot be in conflict, since
        construction refuses a pair whose members share a group.
        """
        resolved_left = self.resolve(left)
        resolved_right = self.resolve(right)
        if resolved_left is None or resolved_right is None:
            return None
        if resolved_left == resolved_right:
            # Two spellings of one column. The weave does not pair a column with
            # itself, so this is a mis-built pair, not a match.
            return None

        pair_key = frozenset({resolved_left, resolved_right})
        for pair in self.disjoint:
            if pair.key() == pair_key:
                return (
                    "non_match",
                    f"declared disjoint in the {self.fixture} fixture: {pair.reason}",
                )

        lg = self.group_of(resolved_left)
        rg = self.group_of(resolved_right)
        if lg is not None and lg == rg:
            return (
                "match",
                f"both columns are declared members of group {lg!r} in the "
                f"{self.fixture} fixture: the generator wrote one shared set of "
                f"values into each.",
            )
        if lg is not None and rg is not None:
            return (
                "non_match",
                f"declared groups differ ({lg!r} vs {rg!r}) in the {self.fixture} "
                f"fixture: the generator wrote independent value sets into them.",
            )
        return None

    # ------------------------------------------------------------------
    # Serialisation.
    # ------------------------------------------------------------------

    def to_mapping(self) -> dict:
        return {
            "fixture": self.fixture,
            "note": self.note,
            "groups": {
                name: [list(k) for k in sorted(members)]
                for name, members in sorted(self.groups.items())
            },
            "disjoint": [
                {
                    "left": list(pair.left),
                    "right": list(pair.right),
                    "reason": pair.reason,
                }
                for pair in sorted(self.disjoint, key=lambda p: (p.left, p.right))
            ],
        }

    @classmethod
    def from_mapping(cls, payload: Mapping) -> "GroundTruth":
        def _members(node) -> frozenset[ColumnKey]:
            return frozenset((str(k[0]), str(k[1]), str(k[2])) for k in node)

        return cls(
            fixture=str(payload["fixture"]),
            groups={
                str(name): _members(members)
                for name, members in (payload.get("groups") or {}).items()
            },
            disjoint=tuple(
                DisjointPair(
                    left=(str(p["left"][0]), str(p["left"][1]), str(p["left"][2])),
                    right=(str(p["right"][0]), str(p["right"][1]), str(p["right"][2])),
                    reason=str(p.get("reason", "")),
                )
                for p in (payload.get("disjoint") or [])
            ),
            note=str(payload.get("note", "")),
        )


def load_ground_truth(path: Path | str) -> GroundTruth:
    """Read a truth manifest from JSON.

    Shipped fixtures declare theirs in code (:mod:`mesh_silos.fixtures.
    synthetic_bank.build_fixture`) precisely so no file lands in a silo
    directory. This loader is for a deployment that has its own labelled data
    — a real warehouse with a known key relationship — and wants to score
    against it instead of against the matcher's own output.
    """
    return GroundTruth.from_mapping(json.loads(Path(path).read_text(encoding="utf-8")))


def resolve(pairs: Iterable[tuple], truth: GroundTruth) -> dict:
    """Diagnostics for a run: did the truth meet the weave at all?

    The failure this guards against is silent: name the silos differently and
    every declared column is unknown, so every pair is unlabelled, so the score
    is computed over an empty reference. A benchmark that reports "0 labelled
    pairs" instead of crashing is how a golden set stops working without anyone
    noticing. ``unknown`` is returned so the caller can refuse to print a
    number when it is everything.
    """
    seen: set[ColumnKey] = set()
    known = unknown = 0
    for left, right in pairs:
        for key in (left, right):
            resolved = truth.resolve(key)
            if resolved is None:
                unknown += 1
                continue
            seen.add(resolved)
    known = len(seen)
    return {
        "fixture": truth.fixture,
        "columns_seen": known + unknown,
        "columns_declared": known,
        "columns_undeclared": unknown,
        "declared_total": len(truth.columns),
        "declared_matched": len(seen),
    }
