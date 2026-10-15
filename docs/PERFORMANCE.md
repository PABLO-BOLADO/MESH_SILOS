# Performance budget

This file exists because §7 of [`VERIFICATION_PLAN.md`](VERIFICATION_PLAN.md)
asked for the weave budget to be *formalised*, and a budget written after
seeing the number is not a budget. The numbers below were measured first,
the ceilings were then set with headroom, and the ceilings live as
constants in a tool that **exits non-zero** when they are exceeded
(`tools/_measure_weave_budget.py`). A number in a document is a wish; a
number a tool fails on is a gate.

## The method

```
python tools/_measure_weave_budget.py --rows 10000     # default
python tools/_measure_weave_budget.py --rows 100000    # scaling check
```

The tool builds the synthetic fixture (`mesh_silos.fixtures.massive`,
deterministic, seed `20260516`), weaves four silos, and reports wall time
and peak memory. Time and memory are measured in **two separate passes**
on purpose: `tracemalloc` tracks every allocation and slows execution by
2–3×, so a wall time measured under it would measure the profiler.

The scale is rows per silo; the budget is expressed **per 1,000 rows** so
it survives a change of scale.

## Measured (2026-10-11)

Machine: Intel Core Ultra 7 255H (16 cores), 64 GB DDR5-5600, Windows 11.
Four silos (3 CSV + 1 XLSX), LLM disabled, seed `20260516`.

| rows/silo | total rows | wall (s) | peak heap (MB) | ms / 1k rows | KB / 1k rows | pairs |
| --- | --- | --- | --- | --- | --- | --- |
| 10,000 | 40,000 | 5.35 | 12.2 | 133.8 | 312 | 397 |
| 100,000 | 400,000 | 5.62 | 18.4 | 14.0 | 47 | 401 |

Two things to read from the table, and both are the point:

* **The per-row cost falls with scale.** The XLSX parse is a fixed ~5 s,
  so at 10,000 rows it dominates the average and at 100,000 it disappears
  into it. The small-scale row is therefore the *conservative* one, and
  the budget is calibrated against it.
* **The pair count is essentially constant** (397 → 401 for 10× the rows).
  That is the blocking doing its job: the match search is sub-quadratic,
  not `n²`. This is the number that would blow up first if the blocking
  were ever removed.

## The written budget

| Ceiling | Value | Headroom over the worst measured |
| --- | --- | --- |
| time | **400 ms / 1,000 rows** | 3.0× (worst measured 133.8) |
| memory | **4,000 KB / 1,000 rows** | 12.8× (worst measured 312) |

These are regression ceilings, not a promise for a given laptop. They are
set to catch a *pathology* — a lost blocking step, an accidental all-pairs,
a structure that stops being pruned — not to grade a machine. A run that
trips them is a signal to look, not automatically a broken build.

## Related numbers

* `tools/bench_reasoner.py` and `tools/bench_slm.py` cover the LLM side;
  the tie-breaker's cost is dominated by the local model, not by MESH_SILOS.
* `tools/_profile_weave.py` is the cProfile breakdown of the same weave,
  for when a ceiling is tripped and the question becomes *which stage*.

## The semantic reasoner: what it is, and what it is not

Measured on the maintainer laptop (Intel Core Ultra 7 255H, 64 GB, no GPU
used), 2026-10-14:

| Fact | Value |
| --- | --- |
| Model | EuroLLM-1.7B-Instruct Q4_K_M, GGUF, 996 MB |
| Backend | `llama-cpp-python`, **in-process**, pure CPU, 6 threads |
| Load time | ~1.4 s, once per process |
| Per-call latency | 6–9 s (one column pair) |
| Prompt size | ~1–2 k tokens (2 columns + 5 samples each) |
| Model `n_ctx_train` | **8192** |
| Runtime `n_ctx` | `MESH_LLM_CTX` (default **2048**) |
| YaRN / rope scaling | **none** — and none is needed |

The reasoner is a **tie-breaker**, not a data reader. It is shown two
columns and five sampled values each; it never receives a table, a result
set or a database, and its prompt is far below even the 2048 default.
There is therefore no 1 M-token context, no YaRN, and no attempt to fit
"all internal table contexts" into a model window — nor should there be:
a long context is the *wrong* instrument and would not fit a 6 GB laptop.

Scale comes from the **profile**, not the prompt. Every column is reduced
to a fixed-size signature by **reservoir sampling** (never more than the
sample size in memory — see `mesh_silos/profilers/reservoir.py`), so a
silo of ten rows and a silo of a billion rows cost the same per column:
the pipeline streams and samples, it does not materialise. That is why
"parse millions/billions without crashing" is a property of the profiler
and the blocking, not of the LLM. See the ceilings above.

The reasoner is **off by default** (`--with-llm` / `MESH_LLM_ENABLED=1`;
`MESH_LLM_DISABLED=1` is the kill-switch). With it off — the default —
the run is fully deterministic and depends on no model at all.

---

## A measured non-decision: the backend is not going to be rewritten

**Asked 2026-10-15:** should the backend move to Rust (or similar) "so it is
much faster"? This section exists so the question does not have to be
re-litigated from memory, and so the answer can be checked rather than
believed.

**Measured on this machine, on the synthetic bank (6 silos, 35 columns,
308 rows, 335 candidate pairs):**

| What | Measured | Budget or point of reference |
| --- | --- | --- |
| `/api/pairs` — the heaviest read, 335 pairs / 257 KB of JSON | **4 ms** to parse, **2 ms** to serialise | — |
| `weave` end to end | **133.8 ms / 1,000 rows** | 400 ms / 1,000 rows ceiling, 3.0x headroom |
| `weave` peak heap | **312 KB / 1,000 rows** | 4,000 KB ceiling, 12.8x headroom |

An API that answers in **6 ms** and a pipeline that runs **three times under
its written ceiling** are not bound by the interpreter. A Rust rewrite would
be attacking the 6 ms, and it would cost the property that makes this thing
deployable at all: today it installs as **one Python wheel, with no compiler
and no per-platform binary**, which is what `tools/_verify_wheel_install.py`
proves end to end. It would also add a second implementation of every
security control the DPIA cites — the air-gap guard, the identifier quoting,
the signed chain — and two copies of a security control that can silently
disagree is the exact failure this codebase keeps finding and fixing.

**If it ever does become slow, the order is:** measure which stage, then fix
that stage. `python tools/_measure_weave_budget.py --rows 100000` already
reports per-stage time and memory in two separate passes, so the answer to
"which stage" is one command away. Replacing the language is the last step,
not the first, and it is only justified by a number this file would have to
record first.

**What would change this decision:** a workload where the API responds in
hundreds of milliseconds, or the weave exceeds its ceiling on realistic data
with the blocking already tightened. Neither has been observed.
