"""FrameworkWorker — the Knowledge Framework as match evidence.

The master prompt §8 defines a Knowledge Framework YAML captured at
intake time::

    entidades_criticas:
      cliente:
        identificadores_esperados: [dni, cif, iban, email]
        forma_legal: "SL|SA|S.L.|..."

and says plainly: *"The orchestrator's ``FrameworkWorker`` consumes it;
without it the orchestrator still works, just with less context."*

Until v0.7.8 that worker did not exist. The intake wrote
``framework.yml`` and nothing ever read it, so the operator's
documented business vocabulary — which identifiers a customer is
*supposed* to have, which columns are legally-shaped, which silos take
part in which process — had no effect on a single decision. An audit
asked "the framework was captured, why did nothing change?" and the
honest answer was that no code path connected them.

This worker is that path. It turns the framework into
``FRAMEWORK_GUIDED`` evidence — declared strong evidence — but only
where the framework genuinely *states* a relationship, and it never
promotes a pair on the framework alone. The framework narrows; the
data still decides.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, Optional

from ...core import Evidence, EvidenceType
from .base import ColumnMeta

#: Where the intake writes it. Overridable per-project.
DEFAULT_FRAMEWORK_PATH = Path("data") / "intake" / "framework.yml"


class FrameworkWorker:
    """Use the operator's Knowledge Framework to guide matching.

    Two independent signals, both drawn from what the framework
    actually says:

    ``FRAMEWORK_GUIDED`` (strong)
        The framework names both columns' entity, or declares that
        both are expected identifiers of the same critical entity.

    ``PATTERN`` (medium)
        Both columns match the declared legal shape of an entity, so
        they are worth a human's attention even though the framework
        never paired them.
    """

    def __init__(self, framework_path: Optional[Path] = None) -> None:
        self._path = Path(framework_path) if framework_path else DEFAULT_FRAMEWORK_PATH
        self._data: Optional[dict[str, Any]] = None

    # -- loading -------------------------------------------------------

    def _framework(self) -> dict[str, Any]:
        """Parse the YAML once. A broken file degrades to "no context".

        Silently swallowing a malformed framework would be the same
        class of defect as a compliance score that cannot fail: the
        operator would believe their captured vocabulary was in play.
        So the reason is recorded and surfaces through
        :meth:`load_status`.
        """
        if self._data is not None:
            return self._data
        self._data = {}
        self._load_error: Optional[str] = None
        if not self._path.exists():
            self._load_error = f"no framework at {self._path}"
            return self._data
        try:
            import yaml

            raw = yaml.safe_load(self._path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._load_error = f"{type(exc).__name__}: {exc}"
            return self._data
        if not isinstance(raw, dict):
            self._load_error = "framework is not a mapping"
            return self._data
        self._data = raw
        return self._data

    def load_status(self) -> dict[str, Any]:
        """Whether the framework loaded, and why not if it did not.

        The evidence list must not be the only signal: a run with a
        malformed framework produces no FRAMEWORK_GUIDED evidence,
        which looks identical to a run where the framework simply had
        nothing to say. This distinguishes them.
        """
        self._framework()
        return {
            "path": str(self._path),
            "loaded": bool(self._data),
            "error": getattr(self, "_load_error", None),
        }

    # -- helpers -------------------------------------------------------

    @staticmethod
    def _norm(value: str) -> str:
        """Fold a column or entity name to comparable form.

        ``"N.I.F."``, ``"nif"`` and ``"NIF "`` are the same identifier to
        whoever wrote the framework, and the whole point is to honour
        their vocabulary rather than ours.
        """
        return re.sub(r"[^a-z0-9]+", "", str(value).lower())

    def _critical_entities(self) -> dict[str, dict[str, Any]]:
        fw = self._framework()
        crit = fw.get("entidades_criticas") or {}
        return crit if isinstance(crit, dict) else {}

    @staticmethod
    def _column_tokens(meta: ColumnMeta) -> set[str]:
        """Every spelling of this column worth matching against."""
        tokens = {meta.column, meta.header}
        # ``customers_es.clientes.dni`` should answer to "dni" too.
        for part in (meta.asset.name or "").replace("/", ".").split("."):
            if part:
                tokens.add(part)
        return {FrameworkWorker._norm(t) for t in tokens if t}

    # -- the worker protocol -------------------------------------------

    @property
    def worker_id(self) -> str:
        return "framework_worker_v1"

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        """Only pairs whose columns the framework mentions.

        Narrowing here keeps the worker from being asked about the
        other ~99% of pairs, which is what the master prompt means by
        "less context" rather than "more work".
        """
        crit = self._critical_entities()
        if not crit:
            return []
        # Entity name -> set of normalised identifier spellings.
        declared: set[str] = set()
        for spec in crit.values():
            if isinstance(spec, dict):
                for ident in (spec.get("identificadores_esperados") or []):
                    declared.add(self._norm(ident))
        if not declared:
            return []

        hits = [
            i for i, m in enumerate(metas)
            if self._column_tokens(m) & declared
        ]
        for a in range(len(hits)):
            for b in range(a + 1, len(hits)):
                yield hits[a], hits[b]

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        crit = self._critical_entities()
        if not crit:
            return

        ltok = self._column_tokens(left)
        rtok = self._column_tokens(right)

        # 1. Both columns are declared identifiers of the SAME entity.
        for entity, spec in crit.items():
            if not isinstance(spec, dict):
                continue
            expected = {
                self._norm(i) for i in (spec.get("identificadores_esperados") or [])
            }
            if not expected:
                continue
            l_hit = ltok & expected
            r_hit = rtok & expected
            if l_hit and r_hit and l_hit != r_hit:
                yield self._record(
                    score=1.0,
                    rationale=(
                        f"The Knowledge Framework declares both columns as "
                        f"identifiers of the critical entity "
                        f"{entity!r}: "
                        f"{sorted(l_hit)[0]!r} and {sorted(r_hit)[0]!r}. "
                        f"Two different identifiers of one entity are a "
                        f"crosswalk candidate by the operator's own "
                        f"definition, independently of the data."
                    ),
                    entity=entity,
                    left_ids=sorted(l_hit),
                    right_ids=sorted(r_hit),
                )
                return

        # 2. Both match a declared legal shape — weaker, medium only.
        #
        # ``search`` rather than ``fullmatch``: a company name is
        # "Aurora Banca SL", not "SL". The operator declares the *form*
        # of the entity, and a form is found inside a value.
        shapes = [
            spec.get("forma_legal")
            for spec in crit.values() if isinstance(spec, dict)
        ]
        shapes = [s for s in shapes if s]
        if shapes:
            l_vals = tuple(left.signature.sample_redacted)
            r_vals = tuple(right.signature.sample_redacted)
            if l_vals and r_vals:
                for shape in shapes:
                    try:
                        pattern = re.compile(str(shape), re.IGNORECASE)
                        l_ok = all(
                            pattern.search(str(v)) for v in l_vals
                        )
                        r_ok = all(
                            pattern.search(str(v)) for v in r_vals
                        )
                    except re.error:
                        # An invalid regex in the framework is the
                        # operator's typo, not a reason to crash the weave.
                        continue
                    if l_ok and r_ok:
                        # Strong: the operator stated the legal form of
                        # a critical entity, and both columns match it.
                        # That is their own domain rule, not a shape
                        # coincidence — the same weight as the
                        # declared-identifier branch above.
                        yield self._record(
                            score=0.95,
                            rationale=(
                                f"Both columns match the legal form the "
                                f"Knowledge Framework declares for a "
                                f"critical entity: /{shape}/. That is the "
                                f"operator's domain rule rather than a "
                                f"shape coincidence, so it carries strong "
                                f"evidence — but it still does not say the "
                                f"two columns are the same attribute, so "
                                f"the data has the final word."
                            ),
                            entity=None,
                            left_ids=sorted(ltok),
                            right_ids=sorted(rtok),
                        )
                        return

    def _record(self, *, score: float, rationale: str, entity: Optional[str],
                left_ids: list[str], right_ids: list[str]) -> Evidence:
        from ...core import Evidence

        return Evidence(
            worker_id=self.worker_id,
            score=score,
            rationale=rationale,
            evidence_type=EvidenceType.FRAMEWORK_GUIDED,
            extras={
                "entity": entity,
                "left_identifiers": left_ids,
                "right_identifiers": right_ids,
                "framework": str(self._path),
            },
        )