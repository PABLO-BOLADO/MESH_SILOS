"""Naive parallel orchestrator — wires connectors + profilers + workers.

Sprint 2 upgrades:

* The orchestrator now reads from a :class:`SignatureCache` and skips
  columns whose content fingerprint hasn't changed.
* It registers all five Sprint-2 workers: IdentifierWorker,
  DistributionWorker, TemporalWorker, LateralWorker,
  StructuralWorker, SemanticWorker.
* It exposes ``OrchestratorConfig.workers`` so callers can swap them.
* It supports an opt-in bloom-filter pre-pass for StructuralWorker.
* The :class:`SemanticWorker` is wired in but **inert** unless the
  operator opts in via ``weave(..., with_llm=True)`` or
  ``$MESH_LLM_ENABLED=1``. A GGUF sitting in ``models/`` is not an
  opt-in; without one the graph is byte-identical run to run
  (MASTER_PROMPT §2.5).
"""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from ..connectors.base import Connector, SiloAsset
from ..core import PII, CandidatePair, ColumnRef, CType, DistSignature, Evidence, EvidenceType
from ..profilers.cache import FileFingerprints, SignatureCache
from ..profilers.pii import pii_for
from ..profilers.stats import signature_from_values
from .evidence_graph import EvidenceGraph
from .workers.base import ColumnMeta, Worker

# v0.7.3: the pipeline has a single definition, in
# ``mesh_silos.matching.workers.pipeline``. It used to be spelled out here
# (eight workers) and separately in ``mesh_silos.matching.workers`` (two), so
# the import path decided which product you got. Re-exported here
# because this is where callers have always imported it from.
from .workers.pipeline import DEFAULT_WORKERS, default_workers  # noqa: E402,F401

# ---------------------------------------------------------------------------
# Manifest.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SiloManifestEntry:
    silo: str
    assets: tuple[SiloAsset, ...]


#: Candidate pairs handed to the pool per submission.
#:
#: A module constant until it became a field, which is why the name is still
#: here: the value is what bounds the memory an all-pairs worker can
#: materialise before the coordinator sees anything. 20 000 pairs is ~1 MB of
#: tuples, so a worker that emits C(n, 2) is bounded at a megabyte rather than
#: at the whole pair space.
_DEFAULT_CANDIDATE_BATCH = 20_000

#: Ceiling on the pools' size when the host has more cores than this.
#:
#: Measured, not guessed — `tools/_measure_threads.py` sweeps the pool size on
#: both workload axes (reference machine, 16 CPUs available, LLM disabled):
#:
#:   threads   warehouse 300 tables   wide files 4 x 50k rows
#:   1         0.665 s                5.827 s
#:   2         0.714 s                5.369 s
#:   4         0.704 s                5.398 s
#:   8         0.835 s                5.748 s
#:   16        0.935 s                —
#:
#: Eight is worse than four on both axes, so the cap is 4. Below that the axes
#: disagree by ±8 %, which is inside run-to-run noise; 4 is the largest size
#: neither axis pays for. The old value was a flat literal 4 on every host —
#: including a two-core laptop, where it is not obviously right; this derives it
#: from the CPUs actually available instead, and `$MESH_THREADS` or
#: `OrchestratorConfig(threads=...)` overrides both.
_MAX_THREADS = 4


def _default_threads() -> int:
    """Threads for the profiling and scoring pools, when nobody chose.

    ``os.process_cpu_count()`` where available — the CPUs this process may
    actually *use*, honouring affinity and cgroup limits — falling back to
    ``os.cpu_count()``, capped at :data:`_MAX_THREADS` and never below 1.

    Both pools used to be the literal ``4`` regardless of the host, for no
    stated reason. The value survives (see :data:`_MAX_THREADS` for why), but it
    is now derived from the machine, overridable, and backed by a measurement
    rather than by a habit.

    Overridable with ``$MESH_THREADS`` or ``OrchestratorConfig(threads=...)``.
    """
    override = os.environ.get("MESH_THREADS")
    if override:
        try:
            return max(1, int(override))
        except ValueError:
            logging.getLogger(__name__).warning(
                "MESH_THREADS=%r is not an integer; falling back to the host count",
                override,
            )
    probe = getattr(os, "process_cpu_count", None)
    count = (probe() if callable(probe) else None) or os.cpu_count() or 1
    return max(1, min(_MAX_THREADS, count))


@dataclass(frozen=True)
class OrchestratorConfig:
    #: ``default_workers()`` (not a raw tuple comprehension) so the
    #: SemanticWorker opt-in is resolved once, here, from an explicit
    #: decision rather than from whatever ``SemanticWorker()`` decides
    #: to do on its own. Passing ``workers=`` still overrides everything.
    workers: tuple[Worker, ...] = field(default_factory=default_workers)
    sample_size: int = 256
    use_cache: bool = True
    cache_path: Path | None = None
    max_rows_per_column: int = 10_000
    #: Size of the profiling and scoring pools. ``None`` derives it from the
    #: host via :func:`_default_threads`.
    threads: int | None = None
    #: Pairs handed to the pool per submission. See
    #: :data:`_DEFAULT_CANDIDATE_BATCH`.
    candidate_batch: int = _DEFAULT_CANDIDATE_BATCH


# ---------------------------------------------------------------------------
# Public API.
# ---------------------------------------------------------------------------


def weave(
    connectors: Sequence[Connector],
    *,
    config: OrchestratorConfig | None = None,
    on_progress: "callable | None" = None,
    with_llm: bool | None = None,
    cache_stats: dict[str, object] | None = None,
) -> EvidenceGraph:
    """Run the orchestrator against ``connectors``.

    See MASTER_PROMPT §6 for the promotion rules.

    ``with_llm`` controls the :class:`SemanticWorker` opt-in (MASTER_PROMPT
    §2.5 — "deterministic orchestrator, SLM as arbiter"):

    * ``None`` (default) — defer to ``$MESH_LLM_ENABLED``. Without it
      the run is rules-only, whatever files happen to be on disk.
    * ``True``  — run the local SLM as tie-breaker.
    * ``False`` — force the rules-only path even if the env opted in.

    It is ignored when ``config`` is supplied, since ``config.workers``
    is then already built.

    ``cache_stats``, if given, is filled in place with what the profile cache
    did — ``profiles_reused``, ``profiles_profiled``, ``files_hashed``,
    ``fingerprints_reused`` — so a caller can *report* the incremental saving
    instead of asserting it. A run that reuses nothing and a run that reuses
    everything are otherwise indistinguishable from the outside, which is how
    the cache spent its whole life off without anyone noticing.
    """
    if config is None and with_llm is not None:
        config = OrchestratorConfig(workers=default_workers(with_llm=with_llm))
    cfg = config or OrchestratorConfig()
    graph = EvidenceGraph()
    cache = SignatureCache(cfg.cache_path) if (cfg.use_cache and cfg.cache_path) else None
    # v0.8.67: one memo per run. Without it, each column of a table re-read and
    # re-hashed the whole table file -- twice, once for the lookup and once for
    # the store -- so a 300-table silo with 8 columns each did 4 800 full reads
    # of 300 files. That redundancy, not the cache itself, is what made caching
    # measure slower than not caching. The per-column cost is now one ``stat``.
    fingerprints = FileFingerprints() if cache is not None else None

    manifests: list[SiloManifestEntry] = []
    for c in connectors:
        manifests.append(SiloManifestEntry(silo=c.silo_name, assets=tuple(c.assets())))

    metas: list[ColumnMeta] = []
    for entry in manifests:
        for asset in entry.assets:
            for col in asset.columns:
                metas.append(
                    ColumnMeta(
                        asset=asset,
                        column=col,
                        header=col,
                        signature=_empty_signature(),
                    )
                )
    if not metas:
        return graph

    # ---- 3. profiles (parallelised, with cache) ------------------------
    if on_progress:
        on_progress(f"profiling {len(metas)} columns")

    threads = cfg.threads or _default_threads()

    with ThreadPoolExecutor(max_workers=min(threads, max(1, len(metas)))) as pool:
        futures = {
            pool.submit(_profile_meta, c, m.asset, m.column, cache, cfg, fingerprints): i
            for i, (c, m) in enumerate(_connector_for_meta(connectors, metas))
        }
        # v0.8.22: ``as_completed`` is safe HERE and only here. Each result
        # is written into its own pre-assigned slot (``metas[i]``), so the
        # completion order cannot reach the output — ``metas`` comes out in
        # manifest order regardless. Step 4/5 was different: it appended to
        # the EvidenceGraph, where insertion order *is* the artefact order.
        for fut in as_completed(futures):
            i = futures[fut]
            metas[i] = fut.result()

    # ---- 3a. Bloom sketches for identifier columns ----------------------
    # v0.7.4: StructuralWorker documents that the orchestrator pre-computes
    # these; it did not, so FK_STRUCTURAL could never fire on a real run
    # despite being declared strong evidence. Only identifier-like columns
    # with real cardinality get one — a 1 MB sketch per column would be
    # absurd on a wide silo.
    sketch_targets = [
        m
        for m in metas
        if m.signature.ctype in _BLOOM_CTYPES
        and m.signature.n_uniq_estimate >= _BLOOM_MIN_DISTINCT
    ]
    if sketch_targets:
        if on_progress:
            on_progress(f"sketching {len(sketch_targets)} identifier columns")
        for m in sketch_targets:
            _attach_bloom_sketch(m)

    # ---- 3b. payroll / GDPR Art. 9 self-pairs --------------------------
    # This block only ever added a *self*-pair (ref, ref), so the guard it
    # installed was self-pair only. Step 6 below extends it to every
    # cross-pair. The self-pairs stay: they are how the auditor sees a
    # protected column flagged on its own, even if no worker ever paired it.
    for m in metas:
        if m.signature.pii == PII.PAYROLL:
            ref = _ref(m)
            graph.add(
                ref,
                ref,
                Evidence(
                    worker_id=PAYROLL_GUARD_WORKER,
                    score=1.0,
                    rationale=f"Column header {m.header!r} matches payroll exclusion patterns.",
                    evidence_type=EvidenceType.EXCLUSION,
                ),
            )
        elif m.signature.pii == PII.SPECIAL:
            ref = _ref(m)
            graph.add(
                ref,
                ref,
                Evidence(
                    worker_id=ART9_GUARD_WORKER,
                    score=1.0,
                    rationale=f"Column header {m.header!r} matches GDPR Art. 9 patterns.",
                    evidence_type=EvidenceType.SPECIAL,
                ),
            )

    # ---- 4 + 5. workers in parallel ------------------------------------
    for w in cfg.workers:
        if on_progress:
            on_progress(f"worker {w.worker_id} generating candidates")
        scored = 0
        with ThreadPoolExecutor(max_workers=threads) as pool:
            # Candidates are generated **lazily** and consumed in bounded
            # batches. ``list(w.candidates(metas))`` materialised every pair
            # before scoring any of them, which is O(columns²) in memory —
            # on a 50 000-column warehouse that is ~1.25e9 tuples and the
            # process never survives it, whatever the scoring does. The
            # batches preserve the emission order exactly (generation order
            # within a batch, batch order across batches), so the determinism
            # v0.8.22 pinned is unchanged.
            batch: list[tuple[int, int]] = []
            for ij in w.candidates(metas):
                batch.append(ij)
                if len(batch) >= cfg.candidate_batch:
                    scored += _score_batch(pool, w, metas, batch, graph)
                    batch = []
            if batch:
                scored += _score_batch(pool, w, metas, batch, graph)
        if on_progress:
            on_progress(f"worker {w.worker_id} scored {scored} candidate pair(s)")

    # ---- 6. column-level Art. 9 / payroll guard -----------------------
    # Runs after the workers, so it sees every pair any worker proposed.
    _guard_protected_columns(graph, metas)

    # ---- 7. match direction -------------------------------------------
    # The cardinality of each promoted relation (1:1 / 1:X / X:1 / X:X) is a
    # property of the two columns' profiled uniqueness, which only the
    # signatures carry — and the workers never see them. So it is attached
    # here, once, after every pair exists. A pair is never re-opened after
    # this point, so setting the field completes the pair's public shape.
    graph.annotate_direction({_ref(m): m.signature for m in metas})

    if cache_stats is not None:
        # Reported, not asserted: the point of the counters is that a caller can
        # check the cache did something on a real run.
        cache_stats.update(
            {
                "enabled": cache is not None,
                "profiles_reused": sum(1 for m in metas if getattr(m, "from_cache", False)),
                "profiles_profiled": len(metas) - sum(
                    1 for m in metas if getattr(m, "from_cache", False)
                ),
                "columns": len(metas),
            }
        )
        if fingerprints is not None:
            cache_stats.update(fingerprints.report())
        if cache is not None:
            cache_stats.update(cache.encryption())

    if cache is not None:
        cache.close()
    return graph


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _empty_signature() -> DistSignature:
    return DistSignature(
        n=0,
        n_null=0,
        n_uniq_estimate=0,
        lang=None,
        pii=PII.NONE,
        ctype=CType.UNKNOWN,
    )


def _connector_for_meta(
    connectors: Sequence[Connector], metas: list[ColumnMeta]
) -> Iterable[tuple[Connector, ColumnMeta]]:
    by_silo = {c.silo_name: c for c in connectors}
    for m in metas:
        c = by_silo.get(m.asset.silo)
        if c is not None:
            yield c, m


def _profile_meta(
    c: Connector,
    asset: SiloAsset,
    column: str,
    cache: SignatureCache | None,
    cfg: OrchestratorConfig,
    fingerprints: FileFingerprints | None = None,
) -> ColumnMeta:
    """Profile a column. Uses the cache when available."""
    # The cache key is the *qualified* name, so a cached signature for
    # ``ventas.orders.id`` is never served for ``staging.orders.id``. For a
    # source with no namespace the qualified name equals the bare name, so
    # existing cache rows keep matching.
    cache_key = (c.silo_name, asset.qualified_name, column)
    # One fingerprint, computed at most once per file per run and reused by
    # both the lookup below and the store at the end. It used to be computed
    # twice, per column.
    fingerprint: tuple[int, str] | None = None
    if cache is not None and asset.location:
        try:
            p = Path(asset.location.replace("file://", ""))
            fingerprint = (
                fingerprints.for_path(p)
                if fingerprints is not None
                else SignatureCache.fingerprint_file(p)
            )
            if fingerprint is not None:
                cached = cache.lookup(*cache_key, *fingerprint)
                if cached is not None:
                    return ColumnMeta(
                        asset=asset,
                        column=column,
                        header=column,
                        signature=cached,
                        from_cache=True,
                    )
        except Exception as exc:
            # v0.8.18: was ``except Exception: pass``. That is how the
            # cache spent its whole life broken -- a cross-thread
            # ProgrammingError on every call, swallowed here, with the DPIA
            # listing the cache as a verified control and zero rows ever
            # written. A cache miss degrades to "profile it"; a cache that
            # cannot function at all says so.
            _note_cache_failure(cache, "lookup", exc)

    values: list[object] = []
    for v in c.values(
        asset.name,
        column,
        schema=asset.schema,
        catalog=asset.catalog,
        limit=cfg.max_rows_per_column,
    ):
        values.append(v)
        if len(values) >= cfg.max_rows_per_column:
            break

    sig = signature_from_values(values)
    sig_live = DistSignature(
        n=sig.n,
        n_null=sig.n_null,
        n_uniq_estimate=sig.n_uniq_estimate,
        lang=sig.lang,
        pii=pii_for(sig.ctype, column),
        ctype=sig.ctype,
        length_buckets=sig.length_buckets,
        prefix_hist=sig.prefix_hist,
        first_letter_hist=sig.first_letter_hist,
        min_len=sig.min_len,
        max_len=sig.max_len,
        min_lex=sig.min_lex,
        max_lex=sig.max_lex,
        digit_ratio=sig.digit_ratio,
        alpha_ratio=sig.alpha_ratio,
        space_ratio=sig.space_ratio,
        sample_values=sig.sample_values,
    )

    if cache is not None and fingerprint is not None:
        try:
            cache.store(*cache_key, *fingerprint, sig_live)
        except Exception as exc:
            # Same reasoning as the lookup path: a silent store failure is
            # how this looked healthy for its entire life.
            _note_cache_failure(cache, "store", exc)

    return ColumnMeta(asset=asset, column=column, header=column, signature=sig_live)


def _note_cache_failure(cache, op: str, exc: BaseException) -> None:
    """Route a cache failure to the cache's own counter, if it has one.

    Tolerates a cache stand-in without ``note_failure`` so a test double
    cannot crash the weave it is instrumenting.
    """
    record = getattr(cache, "note_failure", None)
    if callable(record):
        record(op, exc)
    else:
        logging.getLogger(__name__).warning(
            "profile cache %s failed (%s: %s); profiling continues without it.",
            op, type(exc).__name__, exc,
        )


#: Column types for which a Bloom sketch is worth computing.
#:
#: v0.7.4. ``StructuralWorker`` reads its sketches from
#: ``ColumnMeta.extras["bloom"]`` and documents that the orchestrator
#: pre-computes them — which it never did. So ``FK_STRUCTURAL`` could
#: not fire on a real run, and since it sits in ``STRONG_EVIDENCE`` a
#: declared strong signal was silently unreachable.
#:
#: Computing a 1 MB sketch for every column would cost 1 MB per column
#: on a wide silo, so it is limited to the types that can plausibly be
#: a foreign key: real identifiers with high cardinality. A phone
#: number repeated twice per customer is not an FK.
_BLOOM_CTYPES: frozenset = frozenset({
    CType.EMAIL, CType.PHONE_E164, CType.NIF_ES, CType.NIF_PT,
    CType.CIF_ES, CType.IBAN, CType.BIC, CType.EIN, CType.ID_STRONG,
})

#: Below this many distinct values a column is a lookup, not a key.
_BLOOM_MIN_DISTINCT = 5


def _attach_bloom_sketch(meta: ColumnMeta) -> None:
    """Populate ``meta.extras["bloom"]`` from the values already sampled.

    v0.7.4. The first version of this re-read the whole column through
    the connector, which cost 4x the weave time on the 3M-row fixture
    (6.0 s to 24.2 s) — it undid exactly the sampling the profiler
    exists to avoid. The signature already carries up to
    ``max_rows_per_column`` sampled values, and that is all a Bloom
    sketch needs: the point is to compare two columns' value sets
    cheaply, and a sample answers that question as well as a full scan
    for the purpose of naming an FK candidate.

    Best-effort: any failure leaves the meta untouched and the worker
    emits nothing, which is the pre-existing behaviour.
    """
    sig = meta.signature
    if sig.ctype not in _BLOOM_CTYPES:
        return
    if sig.n_uniq_estimate < _BLOOM_MIN_DISTINCT:
        return
    try:
        from .workers.structural_worker import _bloom_for

        values = [v for v in sig.sample_values
                  if isinstance(v, str) and v.strip()]
        if not values:
            return
        meta.extras["bloom"] = _bloom_for(values)
    except Exception:
        return


def _ref(m: ColumnMeta) -> ColumnRef:
    # ``schema``/``catalog`` are carried so two ``orders`` tables in different
    # schemas of the same database stay distinct nodes in the graph.
    return ColumnRef(
        silo=m.asset.silo,
        asset=m.asset.name,
        column=m.column,
        schema=m.asset.schema,
        catalog=m.asset.catalog,
    )


#: ``worker_id`` -> ``EvidenceType`` for the two column-level guards. Shared
#: with the tests so a pair cannot be demoted by an unattributable record.
ART9_GUARD_WORKER = "gdpr_art9_guard"
PAYROLL_GUARD_WORKER = "payroll_guard"

_GUARD_WORKERS: frozenset = frozenset({ART9_GUARD_WORKER, PAYROLL_GUARD_WORKER})


def _guard_protected_columns(graph: EvidenceGraph, metas: Sequence[ColumnMeta]) -> None:
    """Demote every pair that touches a special-category or payroll column.

    Why this lives here and not in :mod:`mesh_silos.core`. A ``CandidatePair``
    carries a :class:`ColumnRef` — silo, asset, column name — and no content
    signature. Deciding "is this Art. 9?" needs ``pii_for(ctype, header)``,
    and the ``ctype`` half comes from profiling the column's values. The
    orchestrator is the only place holding both a pair and the signature it
    was built from, so re-deriving the class inside ``core`` would mean a
    second, divergent implementation of the classifier (header-only), which
    would flag columns the profiler deliberately did not — a ``diagnostico``
    integer column is not special-category to ``pii_for``. Reusing the
    profiler's own verdict is the only version that cannot drift.

    The two classes stay distinct controls, per the master prompt:

    * ``PII.PAYROLL`` -> ``EvidenceType.EXCLUSION`` -> promotion ``EXCLUDED``.
      Removed from the promoted set entirely.
    * ``PII.SPECIAL`` -> ``EvidenceType.SPECIAL`` -> promotion ``REDUCED``.
      Present in the evidence graph for the auditor, never promoted.

    Payroll wins when a pair has one side of each: the stricter control.

    This deliberately shadows, rather than replaces, ``CandidatePair``'s
    evidence. The worker evidence stays on the pair so the DPO can still see
    *why* the pair looked matchable before it was blocked.
    """
    pii_by_ref: dict[ColumnRef, PII] = {_ref(m): m.signature.pii for m in metas}

    for pair in list(graph.all_pairs()):
        left_pii = pii_by_ref.get(pair.left)
        right_pii = pii_by_ref.get(pair.right)
        already = {e.evidence_type for e in pair.evidence}
        present = {e.worker_id for e in pair.evidence}

        if left_pii is PII.PAYROLL or right_pii is PII.PAYROLL:
            if EvidenceType.EXCLUSION in already:
                continue
            graph.add(
                pair.left,
                pair.right,
                Evidence(
                    worker_id=PAYROLL_GUARD_WORKER,
                    score=1.0,
                    rationale=(
                        "Pair excluded: "
                        + _protected_names(pair, (left_pii, right_pii), PII.PAYROLL)
                        + " classified payroll (hard exclusion, master prompt 2.6)."
                    ),
                    evidence_type=EvidenceType.EXCLUSION,
                ),
            )
        elif left_pii is PII.SPECIAL or right_pii is PII.SPECIAL:
            if EvidenceType.SPECIAL in already:
                continue
            if PAYROLL_GUARD_WORKER in present:
                continue
            graph.add(
                pair.left,
                pair.right,
                Evidence(
                    worker_id=ART9_GUARD_WORKER,
                    score=1.0,
                    rationale=(
                        "Pair reduced: "
                        + _protected_names(pair, (left_pii, right_pii), PII.SPECIAL)
                        + " classified GDPR Art. 9 special category; neither "
                          "side may be promoted."
                    ),
                    evidence_type=EvidenceType.SPECIAL,
                ),
            )


def _protected_names(
    pair: CandidatePair, sides: tuple[PII | None, PII | None], want: PII
) -> str:
    """Name the columns that actually triggered the block.

    Both sides can be protected and they can differ, so naming only
    ``pair.left`` would attribute a right-side block to an innocent column.
    """
    hits = [
        ref.column
        for ref, pii in ((pair.left, sides[0]), (pair.right, sides[1]))
        if pii is want
    ]
    return ", ".join(repr(c) for c in hits)


def _score_all(worker: Worker, left: ColumnMeta, right: ColumnMeta):
    """Every evidence record a worker produces for one pair.

    v0.7.5. This replaced a ``_score_pair`` that returned on the *first*
    yielded evidence, so a worker emitting two records lost the second
    silently — the graph held one entry per (worker, pair) whatever the
    worker actually said. The tuple return keeps the thread pool shape
    unchanged.

    v0.8.65 deleted that old function. It survived the fix by four versions as
    dead code — defined, never called — and ARCHITECTURE.md §8.8 was still
    listed as open because of it. Reachability is the point: a helper that
    answers a question nobody asks reads like the implementation.
    """
    lr = _ref(left)
    rr = _ref(right)
    return lr, rr, list(worker.evidence(left, right))


def _score_batch(
    pool: ThreadPoolExecutor,
    worker: Worker,
    metas: Sequence[ColumnMeta],
    batch: Sequence[tuple[int, int]],
    graph: EvidenceGraph,
) -> int:
    """Score one batch of ``(i, j)`` index pairs and fold them into ``graph``.

    Results are consumed in **submission order**, not completion order.
    ``as_completed`` yields whichever pair happened to finish first, and
    ``EvidenceGraph`` preserves insertion order in ``_pairs`` — so the
    emission order, the ``_audit`` order, and therefore every downstream
    artefact (``weave.json``, ``audit.jsonl``, the compliance bundle) changed
    from run to run while holding exactly the same pairs (v0.8.22). Consuming
    a batch in order — and the batches themselves in generation order — keeps
    that fixed.

    It does not serialise the pool: every future in the batch is submitted
    before any is consumed, so the workers still overlap.
    """
    futures = [pool.submit(_score_all, worker, metas[i], metas[j]) for i, j in batch]
    for fut in futures:
        lr, rr, evs = fut.result()
        for ev in evs:
            graph.add(lr, rr, ev)
    return len(batch)
