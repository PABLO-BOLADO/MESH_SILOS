"""The route model — the crosswalk turned into joinable *routes*.

A :class:`CandidatePair` on its own says "these two columns might be
the same thing". That is not enough to generate a join: you need to
know *which columns form one identifier concept*, and in what order
they should be stitched together.

This module does that grouping once, and the three exporters (SQL, dbt,
Cypher) all consume the result, so the three artefacts can never
disagree about what the crosswalk says.

Two rules matter and both are deliberate:

**Only promoted pairs are used.** ``MATCH`` and ``CANDIDATE_LIKELY``
become routes. ``NO`` / ``EXCLUDED`` / ``REDUCED`` are counted and
reported (:attr:`RouteModel.skipped`) and never reach a join — a
rejected pair that appeared in generated SQL would be a data-integrity
incident, not a convenience.

**A soft edge cannot merge two strong concepts.** Union-find runs over
``MATCH`` pairs only. A ``CANDIDATE_LIKELY`` pair then either
(a) reinforces an existing concept, (b) links two columns that are in
no concept yet and therefore form a *candidate concept* of their own,
or (c) reaches across a concept boundary, in which case it is held
back in :attr:`RouteModel.held_back` and excluded from the joins.

Case (c) is real: in the shipped synthetic-bank fixture the pairs
``customers_es.nombre ~ customers_pt.nome`` (MATCH) and
``customers_es.nombre ~ branches.branch_name`` (CANDIDATE_LIKELY) exist
at the same time. Transitive closure would drag the branch directory
into the customer-name route and join customers to branches on a
person's name. The soft edge is reported instead, for a human to rule
on.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from ..core import CandidatePair, ColumnRef
from .identifiers import slugify, unique_slug

__all__ = [
    "PROMOTED",
    "RouteConcept",
    "RouteEdge",
    "RouteModel",
    "build_route_model",
]

#: Promotions that may be materialised into a join. Mirrors the filter
#: ``mesh_silos.cli.cmd_export`` already applies to the crosswalk CSV.
PROMOTED: tuple[str, ...] = ("MATCH", "CANDIDATE_LIKELY")

#: Sorting key for a column reference. Total, so every ordering in this
#: module is deterministic for a given input set. ``schema``/``catalog`` are
#: part of it: two ``orders`` tables in different schemas of one database are
#: different columns, and a key that dropped the namespace would fuse them.
def _ref_key(ref: ColumnRef) -> tuple[str, str, str, str, str]:
    return (ref.silo, ref.catalog, ref.schema, ref.asset, ref.column)


@dataclass(frozen=True)
class RouteEdge:
    """A promoted pair, flattened to the fields an exporter needs."""

    left: ColumnRef
    right: ColumnRef
    promotion: str
    score: float
    evidence: tuple[str, ...] = ()

    @classmethod
    def from_pair(cls, pair: CandidatePair) -> "RouteEdge":
        return cls(
            left=pair.left,
            right=pair.right,
            promotion=pair.promotion,
            score=round(pair.best_score, 6),
            evidence=tuple(sorted({e.evidence_type.value for e in pair.evidence})),
        )

    @property
    def evidence_summary(self) -> str:
        return "+".join(self.evidence) if self.evidence else "∅"

    def touches(self, ref: ColumnRef) -> bool:
        return self.left == ref or self.right == ref

    def other(self, ref: ColumnRef) -> ColumnRef:
        return self.right if ref == self.left else self.left


@dataclass(frozen=True)
class RouteConcept:
    """One identifier concept: several silo columns that are the same key."""

    key: str
    promotion: str
    columns: tuple[ColumnRef, ...]
    edges: tuple[RouteEdge, ...] = ()

    @property
    def anchor(self) -> ColumnRef:
        """The column the route is built on — the driver of the join."""
        return self.columns[0]

    @property
    def followers(self) -> tuple[ColumnRef, ...]:
        return self.columns[1:]

    @property
    def best_score(self) -> float:
        return max((e.score for e in self.edges), default=0.0)

    def degree(self, ref: ColumnRef) -> int:
        return sum(1 for e in self.edges if e.touches(ref))

    def label(self) -> str:
        """Human-readable concept name (used in SQL comments)."""
        return " ↔ ".join(
            f"{r.silo}.{r.asset}.{r.column}" for r in self.columns
        )

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "promotion": self.promotion,
            "best_score": round(self.best_score, 6),
            "columns": [dict(r.to_dict()) for r in self.columns],
            "edges": [
                {
                    "left": dict(e.left.to_dict()),
                    "right": dict(e.right.to_dict()),
                    "promotion": e.promotion,
                    "score": e.score,
                    "evidence": list(e.evidence),
                }
                for e in self.edges
            ],
        }


@dataclass(frozen=True)
class RouteModel:
    """Everything the exporters need, derived from the crosswalk."""

    concepts: tuple[RouteConcept, ...] = ()
    held_back: tuple[RouteEdge, ...] = ()
    skipped: int = 0
    skipped_by_promotion: dict[str, int] = field(default_factory=dict)

    @property
    def n_edges(self) -> int:
        return sum(len(c.edges) for c in self.concepts)

    @property
    def columns(self) -> tuple[ColumnRef, ...]:
        seen: dict[tuple[str, str, str, str, str], ColumnRef] = {}
        for c in self.concepts:
            for ref in c.columns:
                seen.setdefault(_ref_key(ref), ref)
        return tuple(seen[k] for k in sorted(seen))

    def summary(self) -> dict:
        """Counts for the CLI banner and for the tests."""
        return {
            "concepts": len(self.concepts),
            "strong_concepts": sum(1 for c in self.concepts if c.promotion == "MATCH"),
            "candidate_concepts": sum(
                1 for c in self.concepts if c.promotion != "MATCH"
            ),
            "columns": len(self.columns),
            "promoted_pairs": self.n_edges,
            "held_back_candidate_pairs": len(self.held_back),
            "skipped_pairs": self.skipped,
            "skipped_by_promotion": dict(sorted(self.skipped_by_promotion.items())),
        }


# ---------------------------------------------------------------------------
# Union-find over column references.
# ---------------------------------------------------------------------------


class _DisjointSet:
    def __init__(self) -> None:
        self._parent: dict[
            tuple[str, str, str, str, str], tuple[str, str, str, str, str]
        ] = {}

    def add(self, ref: ColumnRef) -> tuple[str, str, str, str, str]:
        key = _ref_key(ref)
        self._parent.setdefault(key, key)
        return key

    def find(self, ref: ColumnRef) -> tuple[str, str, str, str, str]:
        key = self.add(ref)
        root = key
        while self._parent[root] != root:
            root = self._parent[root]
        # Path compression keeps repeated lookups cheap; the model is
        # built once per export so this is belt-and-braces, not needed
        # for correctness.
        while self._parent[key] != root:
            self._parent[key], key = root, self._parent[key]
        return root

    def union(self, a: ColumnRef, b: ColumnRef) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # Deterministic: the lexicographically smaller root wins, so
            # two runs over the same input produce the same grouping.
            lo, hi = sorted((ra, rb))
            self._parent[hi] = lo


def _make_concept(
    key: str,
    members: Iterable[ColumnRef],
    edges: Sequence[RouteEdge],
) -> RouteConcept:
    """Order members so the best-connected column drives the join.

    Sorting by degree alone would make the join's driving table depend
    on tie-breaks; degree first, then the column's own name, keeps the
    artefact stable across runs.
    """
    edges = tuple(edges)
    ranked = sorted(
        members,
        key=lambda r: (
            -sum(1 for e in edges if e.touches(r)),
            *_ref_key(r),
        ),
    )
    promotion = "MATCH" if any(e.promotion == "MATCH" for e in edges) else "CANDIDATE_LIKELY"
    return RouteConcept(
        key=key,
        promotion=promotion,
        columns=tuple(ranked),
        edges=edges,
    )


def build_route_model(
    pairs: Sequence[CandidatePair],
    *,
    promoted: Sequence[str] = PROMOTED,
) -> RouteModel:
    """Group the promoted pairs of ``pairs`` into identifier concepts."""
    kept: list[RouteEdge] = []
    by_promotion: dict[str, int] = defaultdict(int)
    for pair in pairs:
        if pair.promotion in promoted and pair.left != pair.right:
            kept.append(RouteEdge.from_pair(pair))
        else:
            by_promotion[pair.promotion] += 1

    strong = [e for e in kept if e.promotion == "MATCH"]
    soft = [e for e in kept if e.promotion != "MATCH"]

    # 1. Strong concepts: union-find over MATCH pairs only.
    dsu = _DisjointSet()
    for e in strong:
        dsu.union(e.left, e.right)

    groups: dict[tuple[str, str, str, str, str], set[ColumnRef]] = defaultdict(set)
    for e in strong:
        for ref in (e.left, e.right):
            groups[dsu.find(ref)].add(ref)
    strong_edges: dict[tuple[str, str, str, str, str], list[RouteEdge]] = defaultdict(list)
    for e in strong:
        strong_edges[dsu.find(e.left)].append(e)

    strong_of: dict[tuple[str, str, str, str, str], tuple[str, str, str, str, str]] = {}
    for root, members in groups.items():
        for ref in members:
            strong_of[_ref_key(ref)] = root

    # 2. Soft edges inside one strong concept just reinforce it; soft
    #    edges that reach out of a concept are held back in step 3.
    reinforcing: dict[tuple[str, str, str, str, str], list[RouteEdge]] = defaultdict(list)
    for e in soft:
        left_root = strong_of.get(_ref_key(e.left))
        right_root = strong_of.get(_ref_key(e.right))
        if left_root is not None and left_root == right_root:
            reinforcing[left_root].append(e)

    # 3. What is left: edges whose endpoints no strong concept owns may
    #    form candidate concepts; the rest reach a concept boundary and
    #    are held back for a human to rule on. The split happens in one
    #    pass so the union below and the grouping below cannot disagree
    #    about the same edge.
    free_edges_list: list[RouteEdge] = []
    held_back: list[RouteEdge] = []
    for e in soft:
        left_root = strong_of.get(_ref_key(e.left))
        right_root = strong_of.get(_ref_key(e.right))
        if left_root is not None and left_root == right_root:
            continue  # already counted as reinforcing in step 2
        if left_root is not None or right_root is not None:
            # Reaches across a concept boundary: recorded, never joined.
            held_back.append(e)
            continue
        free_edges_list.append(e)

    # Union the free edges so a chain of candidate pairs (a~b, b~c) forms
    # ONE concept, not three two-column ones.
    free_dsu = _DisjointSet()
    for e in free_edges_list:
        free_dsu.union(e.left, e.right)

    free_edges: dict[tuple[str, str, str, str, str], list[RouteEdge]] = defaultdict(list)
    free_columns: dict[tuple[str, str, str, str, str], set[ColumnRef]] = defaultdict(set)
    for e in free_edges_list:
        root = free_dsu.find(e.left)
        free_edges[root].append(e)
        free_columns[root].update((e.left, e.right))

    # 4. Assemble, in a deterministic order, with collision-free keys.
    ordered: list[tuple[str, list[ColumnRef], list[RouteEdge]]] = []
    for root, members in groups.items():
        ordered.append(
            (
                "MATCH",
                sorted(members, key=_ref_key),
                strong_edges[root] + reinforcing[root],
            )
        )
    for root, edges in free_edges.items():
        ordered.append(
            ("CANDIDATE_LIKELY", sorted(free_columns[root], key=_ref_key), edges)
        )

    ordered.sort(
        key=lambda item: (
            0 if item[0] == "MATCH" else 1,
            *_ref_key(item[1][0]),
        )
    )

    taken_keys: set[str] = set()
    concepts: list[RouteConcept] = []
    for promotion, members, edges in ordered:
        concept = _make_concept("tmp", members, edges)
        base = slugify(concept.anchor.column, fallback="key")
        key = unique_slug(base, taken_keys)
        taken_keys.add(key)
        concepts.append(
            RouteConcept(
                key=key,
                promotion=promotion,
                columns=concept.columns,
                edges=tuple(edges),
            )
        )

    return RouteModel(
        concepts=tuple(concepts),
        held_back=tuple(held_back),
        skipped=sum(by_promotion.values()),
        skipped_by_promotion=dict(by_promotion),
    )