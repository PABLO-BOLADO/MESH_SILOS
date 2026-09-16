"""Naive parallel orchestrator — wires connectors + profilers + workers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from ..connectors.base import Connector, SiloAsset
from ..core import CType, ColumnRef, DistSignature, Evidence, EvidenceType, PII
from ..profilers.pii import pii_for
from ..profilers.stats import signature_from_values
from .evidence_graph import EvidenceGraph
from .workers.base import ColumnMeta, Worker
from .workers.identifier_worker import IdentifierWorker


DEFAULT_WORKERS: tuple[type[Worker], ...] = (IdentifierWorker,)


# ---------------------------------------------------------------------------
# Manifest.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SiloManifestEntry:
    silo: str
    assets: tuple[SiloAsset, ...]


@dataclass(frozen=True)
class OrchestratorConfig:
    workers: tuple[Worker, ...] = field(default_factory=lambda: tuple(w() for w in DEFAULT_WORKERS))
    sample_size: int = 256


# ---------------------------------------------------------------------------
# Public API.
# ---------------------------------------------------------------------------


def weave(
    connectors: Sequence[Connector],
    *,
    config: OrchestratorConfig | None = None,
    on_progress: "callable[[str], None] | None" = None,
) -> EvidenceGraph:
    """Run the orchestrator against ``connectors``.

    Steps:

      1. Read assets from each connector.
      2. Build a :class:`ColumnMeta` per (asset, column).
      3. Compute the DistSignature for each column (parallelised).
      4. For each worker, ask for candidate pairs.
      5. Score each candidate and accumulate Evidence in the graph.
    """
    cfg = config or OrchestratorConfig()
    graph = EvidenceGraph()

    # ---- 1. inventory ---------------------------------------------------
    manifests: list[SiloManifestEntry] = []
    for c in connectors:
        manifests.append(SiloManifestEntry(silo=c.silo_name, assets=tuple(c.assets())))

    # ---- 2. column metadata --------------------------------------------
    metas: list[ColumnMeta] = []
    for entry in manifests:
        for asset in entry.assets:
            for col in asset.columns:
                metas.append(ColumnMeta(
                    asset=asset,
                    column=col,
                    header=col,
                    signature=_empty_signature(),
                ))

    if not metas:
        return graph

    # ---- 3. signatures (parallelised) ----------------------------------
    if on_progress:
        on_progress(f"profiling {len(metas)} columns")

    with ThreadPoolExecutor(max_workers=min(8, len(metas))) as pool:
        futures = {
            pool.submit(_profile_meta, c, m.asset, m.column): i
            for i, (c, m) in enumerate(_connector_for_meta(connectors, metas))
        }
        for fut in as_completed(futures):
            i = futures[fut]
            metas[i] = fut.result()

    # ---- 3b. payroll / GDPR special-category scan ----------------------
    for m in metas:
        if m.signature.pii == PII.PAYROLL:
            yield_evidence = Evidence(
                worker_id="payroll_guard",
                score=1.0,
                rationale=f"Column header {m.header!r} matches payroll exclusion patterns.",
                evidence_type=EvidenceType.EXCLUSION,
            )
            # We can't form a pair here; record in audit log via a
            # self-pair so the graph still surfaces it.
            ref = _ref(m)
            graph.add(ref, ref, yield_evidence)
        elif m.signature.pii == PII.SPECIAL:
            ref = _ref(m)
            graph.add(
                ref,
                ref,
                Evidence(
                    worker_id="gdpr_art9_guard",
                    score=1.0,
                    rationale=(
                        f"Column header {m.header!r} matches GDPR Art. 9 special-category "
                        "patterns. Reduce to pseudonymised statistics."
                    ),
                    evidence_type=EvidenceType.SPECIAL,
                ),
            )

    # ---- 4 & 5. candidate generation + scoring ------------------------
    for w in cfg.workers:
        if on_progress:
            on_progress(f"worker {w.worker_id} generating candidates")

        try:
            pairs = list(w.candidates(metas))
        except Exception:
            pairs = []

        if not pairs:
            continue

        if on_progress:
            on_progress(f"worker {w.worker_id} scoring {len(pairs)} pairs")

        with ThreadPoolExecutor(max_workers=min(8, max(1, len(pairs)))) as pool:
            futures = [
                pool.submit(_score_pair, w, metas[i], metas[j])
                for i, j in pairs
            ]
            for fut in as_completed(futures):
                left_ref, right_ref, ev = fut.result()
                if ev is not None:
                    graph.add(left_ref, right_ref, ev)

    return graph


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _empty_signature():
    # Lazy import to avoid cycles at module load.
    from ..core import DistSignature
    return DistSignature(
        n=0, n_null=0, n_uniq_estimate=0, lang=None,
        pii=PII.NONE, ctype=CType.UNKNOWN,
    )


def _connector_for_meta(
    connectors: Sequence[Connector], metas: list[ColumnMeta]
) -> Iterable[tuple[Connector, ColumnMeta]]:
    # Map silo name → connector once.
    by_silo = {c.silo_name: c for c in connectors}
    for m in metas:
        c = by_silo.get(m.asset.silo)
        if c is not None:
            yield c, m


def _profile_meta(c: Connector, asset: SiloAsset, column: str) -> ColumnMeta:
    # We pull values lazily; this is the hot loop.
    values: list[object] = []
    for v in c.values(asset.name, column):
        values.append(v)
        if len(values) >= 5000:
            break

    sig = signature_from_values(values)
    # Re-evaluate PII with header context.
    sig_live = DistSignature(
        n=sig.n, n_null=sig.n_null, n_uniq_estimate=sig.n_uniq_estimate,
        lang=sig.lang,
        pii=pii_for(sig.ctype, column),
        ctype=sig.ctype,
        length_buckets=sig.length_buckets,
        prefix_hist=sig.prefix_hist,
        first_letter_hist=sig.first_letter_hist,
        min_len=sig.min_len, max_len=sig.max_len,
        min_lex=sig.min_lex, max_lex=sig.max_lex,
        digit_ratio=sig.digit_ratio, alpha_ratio=sig.alpha_ratio,
        space_ratio=sig.space_ratio,
        sample_redacted=sig.sample_redacted,
    )
    return ColumnMeta(asset=asset, column=column, header=column, signature=sig_live)


def _ref(m: ColumnMeta):
    from ..core import ColumnRef
    return ColumnRef(silo=m.asset.silo, asset=m.asset.name, column=m.column)


def _score_pair(worker: Worker, left: ColumnMeta, right: ColumnMeta):
    lr = _ref(left)
    rr = _ref(right)
    for ev in worker.evidence(left, right):
        return lr, rr, ev
    return lr, rr, None