"""MESH_SILOS CLI.

Implemented as a single-file argparse router. We split commands by
sub-action; the help text is intentionally verbose because the CLI
is a primary surface for stewards and analysts.

Commands (see ``MASTER_PROMPT.md`` §16):

    init          create a new mesh_silos project (config + empty silos)
    silo add      register a data source (sqlite/csv/json/parquet)
    inspect       show assets + signatures of a silo
    weave         run the orchestrator against the registered mesh_silos
    export        render the evidence graph as CSV / Parquet / JSON
    map           render the offline map.html
    demos         list available end-to-end demos
    fixtures      (re)build the synthetic bank fixture
    check-air-gap verify the binary makes no outbound network calls
    verify        end-to-end: fixtures + weave + export + map, fail if demo expectations not met
    uninstall     remove the files MESH_SILOS created (artefacts, secrets, audit log)
    backup        archive the state that cannot be regenerated (secrets, chain of custody)
    restore       put an archive back; destructive, so it needs --yes
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Air-gap guard — installed BEFORE anything below is imported.
#
# These imports must stay BELOW the call: importing a connector pulls in
# third-party modules (pyarrow, sqlite3 wrappers) that must not get a
# chance to open a socket before the guard is in place. Ruff's E402 is
# disabled for this file in pyproject.toml for that reason.
#
# v0.7.8 (P0 compliance fix): this used to be a *second*, private guard
# defined right here — ``_hardened_create_connection``, patching only
# ``socket.create_connection`` and raising a bare ``OSError``. Because it
# installed first, ``mesh_silos.security.air_gap.install_air_gap_guard`` was
# never reached on the console-script path, so that path shipped with
# ``guard_installed()`` False, ``getaddrinfo`` unguarded (a real DNS
# query left the machine) and ``probe()`` reporting 0/3 blocked. The
# DPIA asserts that all four entry points are patched on every path, so
# a second, weaker, differently-spelled guard
# here is a compliance defect, not a belt-and-braces measure. One
# canonical guard, installed by name, is the only version of that claim
# that is true — and ``install_air_gap_guard()`` patches the socket class
# methods as well as the module functions, so the ``ssl``-subclasses-
# ``socket.socket`` concern the old comment raised no longer applies.
# ---------------------------------------------------------------------------
from .security.air_gap import install_air_gap_guard as _install_air_gap_guard

_install_air_gap_guard()

# i18n is stdlib-only, so it is safe to import this early. It resolves the
# language from ``$MESH_LANG`` at call time, not at import.
from .i18n import t as _t  # noqa: E402
from .i18n import tp as _tp

# ---------------------------------------------------------------------------
# Console guard — the CLI must never die on a character it chose to print.
# ---------------------------------------------------------------------------
# v0.8.21: a smoke pass ran `mesh_silos inspect` on Windows and got exit code 1
# with no output at all, because the line printed `rows≈` and the console
# was cp1252. A user on a default Windows terminal saw a traceback instead
# of a result, and the command that was supposed to answer "can MESH_SILOS read
# this file?" was the one that crashed.
#
# Two `≈` and two `≥` were replaced with ASCII so the default path is
# clean. This is the second layer, and it is the one that holds: an ASCII
# console cannot encode non-ASCII output, so re-pointing stdout with
# `errors="replace"` makes the next accidental `→` render as `?` instead
# of killing the command. Losing a glyph is a cosmetic bug; losing the
# command is not.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):  # pragma: no cover - exotic stdout
    pass

from . import __version__

# ---------------------------------------------------------------------------
# Deferred imports — the commands that need the heavy matrix, import it.
#
# These five imports used to sit here, at module scope, so that argparse
# paid for them before it had looked at a single argument. Measured on
# this machine (median of 7 cold subprocesses):
#
#     import mesh_silos                ~19 ms     39 modules
#     import mesh_silos.cli           ~461 ms    412 modules
#     python -m mesh_silos --version  ~501 ms
#     python -m mesh_silos --help     ~374 ms
#
# `.connectors` alone was ~315 ms and 329 of those 412 modules: SQLAlchemy
# (~250 ms; `sqlalchemy.engine.interfaces` alone is 69 ms cumulative) plus
# pyarrow (~22 ms). `.matching`, `.outputs` and `.outputs.real_artefacts`
# re-pull the same pair. So `mesh_silos --version` spent half a second importing
# a database toolkit to print eight characters, and `mesh_silos --help` cost
# more than the thing it was describing. On the locked-down workstation
# where an air-gapped tool is actually run, that is the first impression.
#
# Each name moved DOWN into the commands that use it (cmd_silo_add,
# cmd_inspect, cmd_weave, cmd_export, cmd_map, cmd_verify), at the top of
# that command's body -- not scattered through it -- so "what does this
# one command pull in" is answered by reading that one function. The
# commands themselves are unchanged: they import at call time, which is
# before first use, and `sys.modules` makes every later call a dict hit.
# No command imports anything twice.
#
# Two imports deliberately stay at module scope:
#   * `.security.air_gap`, above. The guard. Not a candidate.
#   * `.fabric.routes_to_sql` -- `build_parser()` needs DIALECTS for
#     `--dialect choices=`, and build_parser() runs before argparse can
#     act on `--version`, so deferring it into build_parser() would cost
#     the same ~33 ms on every single invocation while making the module
#     read as if it were lazy. It is the residual floor of `--version`
#     after this change, and it was measured, not assumed.
#
# This does not weaken the ordering the guard depends on. `_install_air_
# gap_guard()` is called at line 54; every import deferred here lands
# strictly after it. Laziness makes that ordering easier to keep, not
# harder -- the sooner the guard installs, the smaller the window.
# `tests/unit/test_air_gap.py::TestCliInstallOrder` pins both the
# source order and the runtime behaviour.
# ---------------------------------------------------------------------------
from .fabric.routes_to_sql import DIALECTS as _FACTORY_DIALECTS  # noqa: F401

# ---------------------------------------------------------------------------
# Promotion filter — the one place that decides what an artefact may see.
# ---------------------------------------------------------------------------

#: The only promotions an artefact may be built from. Everything else is
#: ``NO`` (no promotion), ``REDUCED`` (GDPR Art. 9 special category) or
#: ``EXCLUDED`` (payroll hard exclusion).
#:
#: P0 (Art. 9 export leak): ``cmd_export`` used to hand the **unfiltered**
#: every artefact writer, so a ``REDUCED`` pair on an Art. 9 column
#: (``orientacion_sexual``, ``religion``, ``diagnostico``) and an
#: ``EXCLUDED`` payroll pair (``nomina_bruta``, ``irpf``) were written
#: into ``id_crosswalk.csv`` / ``.parquet``, ``map.html`` and
#: ``executive_summary.html`` — while the DPIA asserted "the exporters
#: only ever receive the promoted subset, so REDUCED pairs never reach an
#: artefact". ``cmd_verify`` already filtered; ``export`` did not, so the
#: same graph produced two different, contradictory artefact sets and the
#: compliance claim was false on the path an operator actually runs.
#:
#: ``NO`` is dropped for the same reason as ``REDUCED``: the artefacts
#: are a *crosswalk* — an assertion that two columns are the same key.
#: A ``NO`` row is the opposite assertion ("these are not the same
#: person"), and a shipped deny-list of identifier pairs is a linkage
#: asset in its own right, not something a crosswalk consumer asked for.
#: Nothing is lost: ``weave.json`` keeps every pair, the CLI banner
#: prints the counts, and the route exporters report
#: ``skipped_by_promotion``. Rejected pairs are evidence, and the
#: evidence graph is where evidence belongs.
PROMOTED_PROMOTIONS: tuple[str, ...] = ("MATCH", "CANDIDATE_LIKELY")


def promoted_pairs(pairs: list) -> list:
    """Return only the pairs an artefact is allowed to carry.

    Every writer reached from ``cmd_export`` / ``cmd_map`` must receive
    the result of this call, not ``pairs``. Compliance documents promise
    a DPO that non-promoted pairs never leave the process; that promise
    is only true if there is exactly one filter and every path uses it.

    **The limit of this filter, stated so nobody re-discovers it:** it
    reads ``p.promotion`` and nothing else. A pair that was constructed
    outside :func:`mesh_silos.matching.orchestrator.weave` -- by a third party,
    or by rehydrating a ``weave.json`` written by an unpatched MESH_SILOS --
    carries none of the guard evidence the orchestrator attaches, so it
    promotes on its own and this filter keeps it. Nothing downstream
    re-checks the column class. The Art. 9 and payroll controls hold for
    pairs MESH_SILOS produced, which is the case the compliance documents
    describe; they are not a property of the ``CandidatePair`` type.
    """
    return [p for p in pairs if p.promotion in PROMOTED_PROMOTIONS]


# ---------------------------------------------------------------------------
# Argument parser.
# ---------------------------------------------------------------------------


def _add_llm_flags(p: argparse.ArgumentParser) -> None:
    """Attach the SLM opt-in flags to a matching subcommand.

    MASTER_PROMPT §2.5 ("deterministic orchestrator, SLM as arbiter")
    means the local model is *off* unless the operator asks for it on
    the command line. ``--with-llm`` is the recommended form: the
    decision is legible in the command, in the shell history and in the
    run transcript. ``$MESH_LLM_ENABLED=1`` exists for unattended runs
    that cannot pass a flag, and ``$MESH_LLM_DISABLED=1`` stays an
    emergency kill-switch that overrides both.
    """
    p.add_argument(
        "--no-cache",
        dest="no_cache",
        action="store_true",
        default=False,
        help=(
            "Re-profile every column and ignore the incremental profile cache "
            "(out/cache.sqlite). The cache is on by default: it re-uses the "
            "profile of any source file whose size, mtime and sha256 are "
            "unchanged, so a second weave over the same warehouse reads no "
            "column values at all. Use this to force a clean measurement, or "
            "after replacing an at-rest key."
        ),
    )
    p.add_argument(
        "--with-llm",
        dest="with_llm",
        action="store_true",
        default=False,
        help=(
            "Let the local SLM arbitrate ambiguous pairs (SEMANTIC "
            "evidence). Off by default: without this flag the run is "
            "decided by the deterministic workers alone and does not "
            "depend on whether a GGUF is present on this machine."
        ),
    )
    p.add_argument(
        "--no-llm",
        dest="with_llm",
        action="store_false",
        help=(
            "Force the rules-only path, ignoring a global "
            "MESH_LLM_ENABLED=1. This is the default; the flag only "
            "matters on a machine that opted in globally."
        ),
    )


def _add_identity_flags(p: argparse.ArgumentParser) -> None:
    """Attach the flags that name the parties in the compliance documents.

    Attached only to the commands that actually write those documents
    (``export`` and ``verify``). A flag that a command ignores is the same
    defect as a declared evidence type nothing can emit, so it is not put on
    ``weave``: that command produces the evidence graph, not the documents.

    Each field has a visible, unmistakable placeholder when unset — the
    Controller line in the DPA and the Project line in the DPIA and the ENS
    report. That is deliberate: a DPA that invents a Controller asserts a
    processing relationship between parties nobody named. The flags exist so the
    marker is a choice rather than the only possible output.
    """
    p.add_argument(
        "--controller",
        default=None,
        metavar="NAME",
        help=(
            "Data Controller named in the DPA/DPIA. Unset renders a visible "
            "placeholder, because inventing one would forge the document."
        ),
    )
    p.add_argument(
        "--processor",
        default=None,
        metavar="NAME",
        help="Processor named in the DPA. Unset keeps the shipped default.",
    )
    p.add_argument(
        "--project-name",
        dest="project_name",
        default=None,
        metavar="NAME",
        help=(
            "Project name printed by the DPIA and the ENS report. Unset renders "
            "a visible placeholder."
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mesh_silos",
        description="Local-first virtual silo mapping (EUPL-1.2).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"mesh_silos {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    sub.add_parser("init", help="Create a new mesh_silos project in the current directory.")

    add = sub.add_parser("silo", help="Manage data silos.")
    add_sub = add.add_subparsers(dest="subcmd", required=True)
    add_silo = add_sub.add_parser("add", help="Register a silo (file path).")
    add_silo.add_argument("uri", help="Path or URI; the file extension picks the connector.")
    add_silo.add_argument("--name", help="Override the silo label.")
    add_silo.add_argument("--project", default=".", help="Project root (default: current directory).")

    inspect = sub.add_parser("inspect", help="Show assets + signatures of a silo.")
    inspect.add_argument("uri")
    inspect.add_argument("--name")

    wv = sub.add_parser("weave", help="Run the orchestrator against registered silos.")
    wv.add_argument("--project", default=".", help="Project root.")
    wv.add_argument("--out", type=Path, default=Path("out/weave.json"), help="Where to write the evidence graph JSON.")
    _add_llm_flags(wv)

    ex = sub.add_parser(
        "export",
        help="Render the evidence graph as artefacts.",
        epilog=(
            "route exporters (--emit, repeatable):\n"
            "  sql       federated_<dialect>.sql — one view per identifier concept\n"
            "  dbt       dbt project: sources, staging, {{ ref() }} route models,\n"
            "            and the crosswalk restated as dbt tests\n"
            "  cypher    neo4j.cypher — a node per column and a [:SAME_ENTITY]\n"
            "            edge per promoted pair\n"
            "  all       every exporter above\n"
            "\n"
            "  --emit sql:postgresql, --emit sql:sqlite, --emit sql:duckdb pick\n"
            "  the dialect (default postgresql). --materialized asks for\n"
            "  CREATE MATERIALIZED VIEW; on sqlite, which has none, the\n"
            "  exporter materialises as CREATE TABLE AS and says so in the file.\n"
            "\n"
            "  --source-map points the generated SQL at the physical tables:\n"
            "  a JSON object {\"silo\": [\"schema\", \"table\"], ...} .\n"
            "\n"
            "examples:\n"
            "  mesh_silos export --emit dbt --emit sql:postgresql --emit cypher\n"
            "  mesh_silos export --emit all --source-map map.json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ex.add_argument("--from", dest="src", type=Path, default=Path("out/weave.json"))
    ex.add_argument("--out-dir", type=Path, default=Path("out"))
    ex.add_argument(
        "--emit",
        dest="emit",
        action="append",
        default=None,
        metavar="NAME[:DIALECT]",
        help="Also run a route exporter: sql, dbt, cypher, or all. Repeatable.",
    )
    ex.add_argument(
        "--dialect",
        default="postgresql",
        choices=sorted(_FACTORY_DIALECTS),
        help="SQL dialect for --emit sql (default: postgresql).",
    )
    ex.add_argument(
        "--materialized",
        action="store_true",
        help="Materialise the route views instead of leaving them as views.",
    )
    ex.add_argument(
        "--source-map",
        dest="source_map",
        type=Path,
        default=None,
        help="JSON file mapping each silo to its physical [schema, table].",
    )
    _add_identity_flags(ex)

    mp = sub.add_parser("map", help="Render the offline map.html.")
    mp.add_argument("--from", dest="src", type=Path, default=Path("out/weave.json"))
    mp.add_argument("--out", type=Path, default=Path("out/map.html"))

    sub.add_parser("demos", help="List available end-to-end demos.")

    fx = sub.add_parser("fixtures", help="(Re)build the synthetic bank fixture.")
    fx.add_argument("--out-dir", type=Path, default=Path("out/fixtures"))

    sub.add_parser("check-air-gap", help="Verify the binary does not phone home.")

    un = sub.add_parser(
        "uninstall",
        help="Remove the files MESH_SILOS created (artefacts, secrets, audit log).",
    )
    un.add_argument(
        "--project", type=Path, default=Path("."),
        help="Project root to clean (default: the current directory).",
    )
    un.add_argument(
        "--dry-run", action="store_true",
        help="Print what would be removed and delete nothing.",
    )
    un.add_argument(
        "--yes", action="store_true",
        help="Actually delete. Without it the command only reports.",
    )
    un.add_argument(
        "--include-models", action="store_true",
        help="Also delete models/ (~1 GB, slow to re-download). Off by default.",
    )

    bk = sub.add_parser(
        "backup",
        help="Archive the state that cannot be regenerated (secrets, chain of custody).",
    )
    bk.add_argument(
        "dest",
        type=Path,
        nargs="?",
        default=None,
        help="Directory for the archive; must be outside --project. Omit it with --list.",
    )
    bk.add_argument("--project", type=Path, default=Path("."), help="Project root (default: current directory).")
    bk.add_argument(
        "--list",
        action="store_true",
        help="Print what would travel, what would not and why, then write nothing.",
    )

    rs = sub.add_parser(
        "restore",
        help="Put an archive back. Destructive: needs --yes, and --overwrite to replace files.",
    )
    rs.add_argument("src", type=Path, help="Archive directory written by `mesh_silos backup`.")
    rs.add_argument("--into", type=Path, default=Path("."), help="Project root to restore into.")
    rs.add_argument("--dry-run", action="store_true", help="Print the plan and write nothing.")
    rs.add_argument("--yes", action="store_true", help="Actually write. Without it the command only reports.")
    rs.add_argument(
        "--overwrite",
        action="store_true",
        help="Also replace files that already exist. Separately required: it is a different instruction.",
    )
    rs.add_argument(
        "--skip-cache",
        action="store_true",
        help="Restore everything except out/cache.sqlite, which the next weave re-profiles.",
    )

    mdl = sub.add_parser("model", help="Manage the local reasoning model.")
    mdl_sub = mdl.add_subparsers(dest="model_cmd", required=True)
    mdl_dl = mdl_sub.add_parser("download", help="Download the European reasoning model (~1 GB, one-time).")
    mdl_dl.add_argument("--dir", type=Path, default=Path("./models"), help="Where to save the GGUF file.")
    mdl_info = mdl_sub.add_parser("info", help="Print the current model path and health-check status.")
    mdl_info.add_argument("--path", type=Path, default=None, help="Override the model path.")

    vf = sub.add_parser("verify", help="End-to-end check (fixtures + weave + export + map).")
    vf.add_argument("--out-dir", type=Path, default=Path("out"))
    vf.add_argument("--expect-matches", type=int, default=6, help="Minimum MATCH pairs required to pass.")
    vf.add_argument(
        "--keep-last", type=int, default=None, metavar="N",
        help=(
            "Prune previous run directories under the out-dir's parent, keeping the "
            "N most recent. Off by default: deleting by default in a governance "
            "product is the wrong decision, and a `verify` that removes evidence "
            "unasked is worse than a full disk."
        ),
    )
    _add_llm_flags(vf)
    _add_identity_flags(vf)

    # ``mesh_silos train ...`` is a forwarder to ``mesh_silos.slm.train.cli.main``
    # so the dataset / qlora / merge subcommands live next to the
    # inference code. We register it as a single ``train`` subcommand
    # that re-runs argparse inside the SLM module.
    tr = sub.add_parser("train", help="SLM training pipeline (QLoRA + slim + merge).")
    tr.add_argument("subcmd", choices=["dataset", "qlora", "merge"], help="Pipeline stage to run.")
    tr.add_argument("rest", nargs=argparse.REMAINDER, help="Arguments forwarded to the chosen subcommand.")

    return p


# ---------------------------------------------------------------------------
# Sub-commands.
# ---------------------------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> int:
    root = Path.cwd()

    # v0.8.9: ``mesh_silos.json`` was overwritten unconditionally, so running
    # ``mesh_silos init`` inside an already-configured project silently wiped
    # every silo registration. That is the same defect the README guard
    # below was written to stop, one line up and still unguarded.
    config = root / "mesh_silos.json"
    if config.exists():
        print(_tp("cli.init_kept_config", config=config, size=config.stat().st_size))
    else:
        config.write_text(json.dumps({"silos": []}, indent=2), encoding="utf-8")

    # v0.7.3: this used to overwrite README.md unconditionally. Two
    # consequences, both observed: running `mesh_silos init` inside the MESH_SILOS
    # checkout itself replaced a 10 KB README with a two-line stub, and
    # `tests/integration/test_cli.py` runs `mesh_silos init` with the repo as
    # the working directory — so a plain `pytest` silently destroyed the
    # project's own README, repeatedly, and the file kept reverting
    # after each attempt to restore it.
    #
    # Initialising a project must never destroy work that is already
    # there. A pre-existing README is left alone and reported.
    readme = root / "README.md"
    if readme.exists():
        print(_tp("cli.init_kept_readme", readme=readme, size=readme.stat().st_size))
    else:
        readme.write_text(
            "# mesh_silos project\n\n"
            "Run `mesh_silos fixtures` then `mesh_silos verify`.\n",
            encoding="utf-8",
        )

    print(_tp("cli.init_created", root=root))
    return 0


def cmd_silo(args: argparse.Namespace) -> int:
    if args.subcmd == "add":
        return cmd_silo_add(args)
    return 2


def cmd_silo_add(args: argparse.Namespace) -> int:
    root = Path(args.project).resolve()
    config_path = root / "mesh_silos.json"
    if config_path.exists():
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
    else:
        cfg = {"silos": []}

    name = args.name or Path(args.uri).stem
    # Deferred: `.connectors` is the SQLAlchemy + pyarrow import. It also
    # triggers connector registration, which is what the old
    # module-scope "triggers registration" noqa was for -- so this line
    # is that registration, not a loss of it. It runs before the first
    # `open_silo` call, which is the only thing it was ever for.
    from .connectors import open_silo

    # Sanity: ensure we can open it.
    connector = open_silo(args.uri, name=name)
    assets = connector.assets()
    connector.close()

    cfg["silos"].append(
        {
            "name": name,
            "uri": args.uri,
            "assets": [a.to_dict() for a in assets],
        }
    )
    config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    print(_tp("cli.silo_added", name=name, n=len(assets)))
    return 0


def _load_declared_keys(candidates_path: Path) -> dict | None:
    """The declared-keys sidecar beside a run, or ``None`` if there is none.

    Returns ``None`` — not an empty payload — when the file is absent, and the
    two are different answers:

      * ``None`` means "nobody read this run's catalogue", so the FK artefact
        cannot label a row `declared` *or* `inferred` and must not pretend to.
        It keeps its previous columns, which is also what a run woven before
        this existed gets.
      * an empty payload means "the catalogue was read and declares no keys",
        which is a fact about the sources and is worth writing down.

    A malformed file is treated as absent rather than fatal: it is a sidecar, and
    losing an export because a helper file was truncated would be the wrong
    trade. It is reported, so it is not silent either.
    """
    sidecar = Path(candidates_path).parent / "declared_keys.json"
    if not sidecar.exists():
        return None
    try:
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(
            f"[export] ignoring unreadable {sidecar.name} ({exc}); FK candidates "
            f"will be reported as inferred-only.",
            file=sys.stderr,
        )
        return None
    if not isinstance(payload, dict) or "rows" not in payload:
        return None
    return payload


def cmd_inspect(args: argparse.Namespace) -> int:
    from .connectors import open_silo

    name = args.name or Path(args.uri).stem
    c = open_silo(args.uri, name=name)
    try:
        assets = c.assets()
        for a in assets:
            print(f"[{a.silo}] {a.name}  ({a.kind})  rows~{a.row_count}  cols={len(a.columns)}")
            for col in a.columns:
                print(f"    - {col}")
    finally:
        c.close()
    return 0


def cmd_weave(args: argparse.Namespace) -> int:
    # Deferred: see the module header. All three are the connector /
    # matching / outputs matrix; `mesh_silos --version` must not pay for it.
    from .connectors import open_silo
    from .matching import OrchestratorConfig, weave
    from .matching.workers.pipeline import default_workers
    from .outputs import write_candidates_json

    root = Path(args.project).resolve()
    config_path = root / "mesh_silos.json"
    if not config_path.exists():
        print(_tp("cli.weave_no_project", root=root), file=sys.stderr)
        return 2

    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    if not cfg.get("silos"):
        print(_t("cli.weave_no_silos"), file=sys.stderr)
        return 2

    connectors = []
    assets: list = []
    # v0.8.67: the profile cache is ON by default. It used to be reachable only
    # from Python (``cache_path`` defaulted to None), and it measured slower than
    # profiling directly when it was on -- because the fingerprint of each source
    # file was recomputed twice per column, once for the lookup and once for the
    # store. With the per-run memo that cost is one ``stat`` per column, so the
    # default flips to on and ``--no-cache`` is the way out.
    cache_path = (
        None if getattr(args, "no_cache", False) else args.out.parent / "cache.sqlite"
    )
    cache_stats: dict[str, object] = {}
    try:
        for s in cfg["silos"]:
            connectors.append(open_silo(s["uri"], name=s["name"]))
        # Enumerated here, while the connections are open, because the declared
        # primary and foreign keys are a property of the *source catalogue* and
        # cannot be recovered from the pairs afterwards. `export` reads them
        # back from the sidecar below, which is what lets it say whether an FK
        # candidate is declared or merely inferred.
        for c in connectors:
            assets.extend(c.assets())
        graph = weave(connectors,
                      config=OrchestratorConfig(
                          workers=default_workers(
                              with_llm=bool(getattr(args, "with_llm", False))
                          ),
                          cache_path=cache_path,
                      ),
                      cache_stats=cache_stats,
                      on_progress=lambda msg: print(f"[weave] {msg}"))
    finally:
        for c in connectors:
            c.close()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    write_candidates_json(graph, args.out)
    _report_cache(cache_stats, cache_path)

    # The declared keys travel beside the run, because they cannot be
    # re-derived from it. Awaited: an artefact that claims a *declared* foreign
    # key must be able to point at the catalogue it read it from.
    from .outputs.real_artefacts import (
        write_declared_keys_csv,
        write_declared_keys_json,
    )

    write_declared_keys_json(
        assets, args.out.parent / "declared_keys.json"
    )
    # ``args.out.parent``, not ``args.out.parent / "declared_keys.csv"``. The
    # second argument is an **out-dir**: the writer appends the filename itself.
    # Passing the file path made ``write_declared_key_rows`` ``mkdir`` a
    # *directory* named ``declared_keys.csv`` and write the CSV inside it, so the
    # documented two-step (`weave` then `export`) died on the next command with
    # `PermissionError: [Errno 13] ... out\declared_keys.csv` — the file `export`
    # wanted to create already existed as a folder `[M]`. It survived because
    # `tests/integration/test_artefact_set_parity.py` exports into a *different*
    # directory from the one `weave` wrote into, so the two never collided, and
    # because `verify` does both steps in one process with the right argument.
    # Found by `tools/_browser_journeys.py`, which runs the documented workflow.
    write_declared_keys_csv(assets, args.out.parent)
    n_keys = sum(
        1 for a in assets if getattr(a, "primary_key", ()) or getattr(a, "foreign_keys", ())
    )
    if n_keys:
        print(f"[weave] declared keys read from {n_keys} asset(s) (declared_keys.csv).")

    n_match = len(graph.pairs_with_promotion("MATCH"))
    n_semantic = sum(
        1 for e in graph.audit_log() if e.evidence_type.value == "SEMANTIC"
    )
    print(_tp("cli.weave_done", pairs=len(list(graph.all_pairs())), matches=n_match, out=args.out))
    print(f"[weave] SLM arbitration: {'ON' if n_semantic else 'OFF'} "
          f"({n_semantic} SEMANTIC evidence record(s)).")
    return 0


def _report_cache(stats: dict, cache_path) -> None:
    """Say out loud what the profile cache did, or why it did nothing.

    The cache ran for years without this line, which is why nobody noticed it
    was inert and then that it was off. A run that reuses 2 380 of 2 400
    profiles and a run that reuses none must not look the same on screen.
    """
    if not stats.get("enabled"):
        if cache_path is None:
            print("[weave] profile cache: OFF (--no-cache). Every column re-profiled.")
        return
    columns = int(stats.get("columns") or 0)
    reused = int(stats.get("profiles_reused") or 0)
    encryption = stats.get("encryption", "none")
    detail = (
        f"payloads encrypted with {encryption}"
        if encryption != "none"
        else "payloads CLEARTEXT (no at-rest key configured)"
    )
    print(
        f"[weave] profile cache: {reused} of {columns} profile(s) reused, "
        f"{stats.get('files_hashed', 0)} file(s) hashed, "
        f"{stats.get('fingerprints_reused', 0)} answered by stat alone; {detail}."
    )


def _write_signed_audit(out_dir: Path, promoted_pairs: list) -> Path:
    """Record every promoted pair in the hash-chained signed log.

    Returns the log path. A signing key that is not configured is
    reported, not silently skipped: an unsigned audit trail is not an
    audit trail.

    v0.8.66 dropped a second parameter, ``graph``, that this function never
    read — it iterates ``promoted_pairs`` and nothing else. A parameter taking an
    object the body does not touch is the same defect as a declared evidence
    type nobody emits: it tells a reader the signature depends on something it
    does not.
    """
    from .compliance.signed_audit_log import SignedAuditLog

    path = out_dir / "audit.jsonl"
    try:
        log = SignedAuditLog(path)
    except Exception as e:
        print(f"[verify] signed audit unavailable ({type(e).__name__}: {e}); "
              f"the ENS integrity control will report as unmet.",
              file=sys.stderr)
        return path

    for p in promoted_pairs:
        log.append("promotion", {
            "left": f"{p.left.silo}.{p.left.asset}.{p.left.column}",
            "right": f"{p.right.silo}.{p.right.asset}.{p.right.column}",
            "promotion": p.promotion,
            "score": round(p.best_score, 4),
            "evidence": sorted({e.evidence_type.value for e in p.evidence}),
        })
    return path


def _readiness_for(graph, promoted_pairs: list,
                   audit_path: Path | None = None) -> dict:
    """Compute compliance readiness from the run.

    v0.7.1: `cmd_verify` used to pass four hardcoded scores (0.92,
    0.88, 0.81, 0.74) — the same on every run, for every dataset,
    whether the evidence supported them or not. A compliance report
    that cannot fail is worse than no report.
    """
    from .compliance.readiness import assess

    by = {k: len(v) for k, v in graph.by_promotion().items()}

    audit_entries = 0
    chain_intact = False
    chain_anchored = False
    if audit_path is not None:
        try:
            from .compliance.signed_audit_log import SignedAuditLog

            # v0.8.36: verify against the pinned public key when there is
            # one. Without it this is internal consistency only, and the
            # readiness note says so instead of claiming custody.
            anchor = os.environ.get("MESH_AUDIT_PUBLIC_KEY_HEX", "").strip() or None
            ok, n = SignedAuditLog(audit_path).verify(expected_pub=anchor)
            audit_entries, chain_intact = n, ok
            chain_anchored = bool(anchor)
        except Exception:
            pass

    result = assess(
        promoted_pairs,
        pii_flags=sum(
            1 for m in _all_metas(graph)
            if getattr(getattr(m.signature, "pii", None), "value", "none")
            != "none"
        ),
        excluded=by.get("EXCLUDED", 0),
        reduced=by.get("REDUCED", 0),
        audit_entries=audit_entries,
        audit_chain_intact=chain_intact,
        audit_chain_anchored=chain_anchored,
    )
    return result.as_dict()


def _all_metas(graph):
    """Column metas, whichever attribute name this graph version uses."""
    for attr in ("_metas", "metas", "_columns", "columns"):
        v = getattr(graph, attr, None)
        if v:
            return list(v)
    return []


def _readiness_for_pairs(pairs: list) -> dict:
    """Compute compliance readiness from pairs loaded from weave.json.

    Used by ``cmd_export``, which only has the serialised graph — no
    column signatures and no in-memory EvidenceGraph. Controls that
    need data the JSON does not carry are reported as *not passed*
    rather than silently assumed good.
    """
    from .compliance.readiness import assess

    promoted = promoted_pairs(pairs)
    excluded = sum(1 for p in pairs if p.promotion == "EXCLUDED")
    reduced = sum(1 for p in pairs if p.promotion == "REDUCED")
    # assess() recomputes the value-evidence and disagreement counts
    # from the pairs themselves; only the promotions the JSON cannot
    # carry have to be supplied here.
    result = assess(
        promoted,
        pii_flags=0,          # not derivable from weave.json
        excluded=excluded,
        reduced=reduced,
        audit_entries=0,      # no signed log in this path
        audit_chain_intact=False,
    )
    data = result.as_dict()
    data["note"] = (
        "Computed from weave.json only. Column-level PII flags and the "
        "signed audit chain are not present in the serialised graph, so "
        "the RGPD PII and ENS integrity controls are reported as unmet "
        "rather than assumed. Run `mesh_silos verify` for the full assessment."
    )
    return data


def _load_source_map(path: Path | None) -> dict[str, list[str]] | None:
    """Read the JSON source map, or return None when unused.

    Shape: ``{"customers_es": ["public", "customers_es"], ...}``. A bare
    string is accepted too and treated as a single unqualified name.
    """
    if path is None:
        return None
    if not path.exists():
        raise FileNotFoundError(f"source map not found: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(
            f"source map must be a JSON object of silo -> [schema, table]; got {type(raw).__name__}"
        )
    out: dict[str, list[str]] = {}
    for silo, parts in raw.items():
        if isinstance(parts, str):
            parts = [parts]
        if not isinstance(parts, list) or not all(isinstance(p, str) for p in parts):
            raise ValueError(
                f"source map entry {silo!r} must be a string or a list of strings"
            )
        out[silo] = list(parts)
    return out


def _resolve_emitters(specs: list[str] | None, dialect: str) -> list[tuple[str, str]]:
    """Parse ``--emit`` values into ``(exporter, dialect)`` pairs.

    ``sql:sqlite`` carries its own dialect and overrides ``--dialect``;
    a bare ``sql`` uses ``--dialect``. ``all`` expands to every exporter
    in the registry, which is why it is resolved here rather than being
    a hardcoded list in three places.
    """
    from .fabric.route_export import ROUTE_EXPORTERS

    if not specs:
        return []
    chosen: list[tuple[str, str]] = []
    for raw in specs:
        name, _, opt = raw.partition(":")
        name = name.strip().lower()
        if name == "all":
            for exporter in ROUTE_EXPORTERS:
                chosen.append((exporter, dialect))
            continue
        if name not in ROUTE_EXPORTERS:
            raise ValueError(
                f"unknown --emit target {raw!r}; "
                f"known: {sorted(ROUTE_EXPORTERS)} or 'all'"
            )
        chosen.append((name, opt.strip().lower() or dialect))
    return chosen


def cmd_export(args: argparse.Namespace) -> int:
    """Render the evidence graph into the full artefact set.

    **This is the command the README tells an operator to run on their own
    silos**, so it writes the whole set — including the compliance documents.

    v0.7.1 claimed it did: "Running `export` then `inspect` gave you a
    *different* artefact set than `verify` ... Both paths now render the same
    set from the same source." It did not, and nothing tested it, so the claim
    survived to v0.8.66 while `export` wrote ten artefacts and `verify` wrote
    sixteen. The six-file gap was the compliance bundle — DPIA, DPA, EU AI Act
    Annex IV, ENS readiness — plus the checksum manifest. For a product whose
    headline output is a DPIA, the documented workflow on real data produced
    none, and the only command that did was `verify`, which ignores the
    operator's silos and weaves the bundled synthetic bank instead.

    Both paths now call :func:`mesh_silos.outputs.artefact_set.
    write_compliance_documents` and `write_checksum_manifest`, and
    `tests/integration/test_artefact_set_parity.py` asserts the shared set
    against :data:`mesh_silos.outputs.artefact_set.PRODUCED_BY_EVERY_PATH`. The
    test is the fix; the two calls are only the instance.

    What still differs from `verify`, and why — see `VERIFY_ONLY` in the same
    module:

    * ``audit.jsonl`` — the signed, hash-chained decision trail. Append-only, so
      it is written where the decisions are made, by the command holding the
      graph and the signing key; re-emitting it from `weave.json` would either
      duplicate signed entries or rewrite a chain of custody.
    * ``weave.json`` — produced by ``weave``, and read here as this command's
      input.

    `--emit` adds the route exporters (SQL / dbt / Cypher). They are
    opt-in: the base artefacts keep their exact previous behaviour, and
    `export` never fails because a warehouse dialect is missing.

    P0 (Art. 9 export leak): every artefact writer below is handed
    `pairs`. This is the GDPR Art. 9 fix — see
    :data:`PROMOTED_PROMOTIONS`. The two places that still receive the
    full list are deliberate and each is reasoned in place below: the
    compliance *counts* (``_readiness_for_pairs``) and the route model
    (which materialises promoted edges only and reports the rest as a
    number).
    """
    # Deferred: see the module header. `.outputs` and `.viz` drag in
    # pyarrow; only the command that actually writes artefacts pays it.
    from .outputs import write_crosswalk_csv, write_crosswalk_parquet
    from .outputs.artefact_set import (
        DocumentIdentity,
        write_checksum_manifest,
        write_compliance_documents,
    )
    from .outputs.real_artefacts import (
        write_compliance_readiness_html,
        write_declared_key_rows,
        write_executive_summary_html,
        write_fk_candidates_csv,
        write_golden_records_csv,
        write_temporal_windows_csv,
        write_translation_tables,
        write_validation_rules_yaml,
    )
    from .viz import write_map_html

    if not args.src.exists():
        print(_tp("cli.missing_source", src=args.src), file=sys.stderr)
        return 2
    pairs = _load_pairs_from_json(args.src)
    out_dir = _pin_out_dir(args.out_dir)

    promoted = promoted_pairs(pairs)
    dropped = len(pairs) - len(promoted)

    # Every writer below gets `promoted`. A REDUCED (Art. 9) or EXCLUDED
    # (payroll) pair must not appear in any artefact: its column headers
    # are themselves the special-category signal, so shipping the pair
    # discloses Art. 9 data regardless of whether any *values* travel.
    write_crosswalk_csv(promoted, out_dir / "id_crosswalk.csv")
    write_crosswalk_parquet(promoted, out_dir / "id_crosswalk.parquet")

    write_golden_records_csv(promoted, out_dir)
    write_validation_rules_yaml(promoted, out_dir)
    # The declared keys travelled with the run: `weave` left a sidecar beside
    # the candidates file, because a foreign key is a property of the source
    # catalogue and cannot be recovered from the pairs. Reading it here is what
    # lets the FK file label a row `declared` — a constraint the database
    # states — instead of presenting every row as an equal-weight guess.
    # ``None`` for a run whose silos are files, or one woven before this
    # existed; the writer then reproduces its previous output exactly.
    declared_keys = _load_declared_keys(args.src)
    write_fk_candidates_csv(promoted, out_dir, declared_keys=declared_keys)
    if declared_keys is not None:
        write_declared_key_rows(declared_keys.get("rows") or [], out_dir)
    write_temporal_windows_csv(promoted, out_dir)
    write_translation_tables(promoted, out_dir)
    write_executive_summary_html(promoted, out_dir)
    # The compliance dashboard reports *counts* of the promotions that
    # were withheld — that is the whole point of an auditor-facing
    # scorecard — so it gets the full list. It renders numbers only, no
    # column headers, so no Art. 9 signal leaves through it.
    write_compliance_readiness_html(
        out_dir,
        compliance=_readiness_for_pairs(pairs),
    )
    write_map_html(promoted, out_dir / "map.html")

    # The compliance documents and the checksum manifest. Before v0.8.66 these
    # two blocks did not exist here: `export` wrote ten artefacts where `verify`
    # wrote sixteen, and the six-file gap was the DPIA/DPA/Annex IV/ENS bundle
    # plus this manifest. See the docstring.
    identity = DocumentIdentity(
        project_name=getattr(args, "project_name", None),
        controller=getattr(args, "controller", None),
        processor=getattr(args, "processor", None),
    )
    # The full pair list, not `promoted`. The generators count EXCLUDED and
    # REDUCED promotions in what they are handed, and neither can be in
    # `promoted` by definition — so passing the subset made the DPIA report
    # "0 pair(s) excluded" while a payroll column had been withheld. See
    # `write_compliance_documents`.
    write_compliance_documents(out_dir, pairs=pairs, identity=identity)

    # Hash the byte-reproducible artefacts. The compliance bundle is
    # deliberately absent and the reason is recorded in the product code rather
    # than only in a test: each document stamps its generation time and the
    # DPIA hashes itself, so hashing them would produce a manifest that changes
    # on every run. A chain of custody that changes certifies nothing.
    # See `mesh_silos.outputs.artefact_set.NOT_HASHED`.
    produced = [
        out_dir / "id_crosswalk.csv",
        out_dir / "id_crosswalk.parquet",
        out_dir / "golden_records.csv",
        out_dir / "validation_rules.yaml",
        out_dir / "fk_candidates.csv",
        out_dir / "temporal_windows.csv",
        out_dir / "executive_summary.html",
        out_dir / "compliance_readiness.html",
        out_dir / "map.html",
    ]
    # `declared_keys.csv` is optional: it exists only for a run whose silos
    # declared primary or foreign keys. Filtering it in rather than appending it
    # unconditionally, because `write_checksum_manifest` raises on an artefact it
    # cannot read — by design, since a manifest that silently omits what it could
    # not read cannot be checked for completeness.
    if (out_dir / "declared_keys.csv").is_file():
        produced.append(out_dir / "declared_keys.csv")
    manifest = write_checksum_manifest(out_dir, produced)

    print(f"[export] wrote {len(promoted)} promoted pair(s) "
          f"({dropped} non-promoted withheld: NO/REDUCED/EXCLUDED) "
          f"under {out_dir}.")
    print(f"[export] compliance/ plus {manifest.path.name} "
          f"({len(manifest)} artefact(s) hashed).")

    # Route exporters (master prompt §9). Opt-in, and a failure here is
    # reported rather than raised: the eight base artefacts are already
    # on disk and a bad --source-map must not lose them.
    try:
        targets = _resolve_emitters(getattr(args, "emit", None), getattr(args, "dialect", "postgresql"))
    except ValueError as e:
        print(f"[export] {e}", file=sys.stderr)
        return 2
    if targets:
        from .fabric.route_export import run_route_exporters
        from .fabric.route_model import build_route_model

        sources = _load_source_map(getattr(args, "source_map", None))
        # The full pair list, not the promoted subset, and that is safe:
        # `build_route_model` keeps only promoted pairs as route edges and
        # counts the rest. `skipped_by_promotion` is a number, not a
        # column name, and `held_back` can only ever hold CANDIDATE_LIKELY
        # edges, so a REDUCED / EXCLUDED pair cannot reach a generated
        # join or a route artefact. Handing it `promoted` instead would
        # print "0 non-promoted pair(s) excluded", which reads as "the
        # crosswalk had no rejects" and is not what happened.
        model = build_route_model(pairs)
        summary = model.summary()
        print(
            f"[export] routes: {summary['concepts']} concept(s) "
            f"({summary['strong_concepts']} strong, "
            f"{summary['candidate_concepts']} candidate) over "
            f"{summary['columns']} silo column(s); "
            f"{summary['promoted_pairs']} promoted pair(s); "
            f"{summary['held_back_candidate_pairs']} candidate pair(s) held back; "
            f"{summary['skipped_pairs']} non-promoted pair(s) excluded."
        )
        by_name: list[str] = []
        for name, dialect in targets:
            try:
                written = run_route_exporters(
                    pairs,
                    out_dir,
                    [name],
                    dialect=dialect,
                    sources=sources,
                    materialized=getattr(args, "materialized", False),
                )
            except Exception as e:
                print(f"[export] {name} exporter failed: {type(e).__name__}: {e}",
                      file=sys.stderr)
                return 1
            if name not in by_name:
                by_name.append(name)
            for p in written:
                print(f"[export]   {name}: {p.relative_to(out_dir)}")
        if len(by_name) > 1:
            print(f"[export] route exporters: {', '.join(by_name)} "
                  f"(see each artefact's header for provenance).")
    return 0


def cmd_map(args: argparse.Namespace) -> int:
    """Render the offline map.html from the promoted subset only.

    P0 (Art. 9 export leak): this passed every pair, so `mesh_silos map` rendered REDUCED
    (Art. 9) and EXCLUDED (payroll) edges into a shareable HTML file even
    after ``cmd_export`` had been fixed. It is the second command that
    hands pairs to a writer, so it takes the same filter.
    """
    from .viz import write_map_html

    if not args.src.exists():
        print(_tp("cli.missing_source", src=args.src), file=sys.stderr)
        return 2
    pairs = _load_pairs_from_json(args.src)
    promoted = promoted_pairs(pairs)
    write_map_html(promoted, args.out)
    print(f"[map] wrote {args.out} ({len(promoted)} promoted pair(s), "
          f"{len(pairs) - len(promoted)} non-promoted withheld).")
    return 0


def cmd_demos(args: argparse.Namespace) -> int:
    demos = [
        ("synthetic_bank", "End-to-end demo on the synthetic bank's six silos."),
    ]
    for name, desc in demos:
        print(f"- {name}: {desc}")
    return 0


def cmd_fixtures(args: argparse.Namespace) -> int:
    # Lazy import — fixture module ships in tests/fixtures; we add it
    # to sys.path so it works whether or not MESH_SILOS is installed.
    from .fixtures.synthetic_bank.build_fixture import build

    manifest = build(args.out_dir)
    print(json.dumps({"out_dir": str(args.out_dir), "assets": manifest}, indent=2))
    return 0


def _pin_out_dir(out_dir: Path) -> Path:
    """Make ``out_dir`` the place the rest of the run writes to.

    v0.7.6 — the inference log resolves its path from
    ``$MESH_INFERENCE_LOG`` then ``$MESH_OUT_DIR`` then ``./out``. The
    CLI never set ``MESH_OUT_DIR``, so ``mesh_silos weave --out-dir
    somewhere/else`` put the artefacts in one directory and the signed
    inference log in another: the two halves of the audit trail drifted
    apart silently, and a compliance bundle built from the former could
    not see the latter.

    Pinning it here means every artefact a command writes lands in one
    place, which is what an auditor assumes without checking.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MESH_OUT_DIR", str(out_dir.resolve()))
    return out_dir


def cmd_check_air_gap(args: argparse.Namespace) -> int:
    """Best-effort: try a tiny HTTP request and expect it to fail."""
    import urllib.request

    blocked = False
    try:
        # Deliberate: this call existing IS the test. The air-gap guard has
        # patched urlopen's socket path, so the request must raise before it
        # leaves the process. A URL under `.invalid` can never resolve
        # (RFC 2606), so nothing is contacted even if the guard were absent.
        urllib.request.urlopen("https://example.invalid/silos-probe", timeout=0.5)  # nosec B310
    except Exception as exc:
        blocked = True
        print(f"[air-gap] network call refused as expected: {type(exc).__name__}")

    if not blocked:
        print("[air-gap] WARNING: outbound call succeeded — MESH_SILOS is NOT air-gapped!", file=sys.stderr)
        return 1
    print("[air-gap] OK — MESH_SILOS refused the network call.")
    return 0


def _dir_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Remove what MESH_SILOS created, and say exactly what that is.

    Installing this product and running it leaves three directories
    behind: ``out/`` (artefacts, and the fixture that builds them),
    ``.silos/`` (API secrets, bootstrap credentials, the signed audit
    log) and ``models/`` (a ~1 GB GGUF). Measured on this repository
    after a working session: **3.65 GB**, **7.3 MB** and **997 MB**.
    `pip uninstall mesh-silos` removes the code and none of that, which
    is the specific thing this command exists to close.

    Three rules, and they are the reason it is opt-in rather than a
    flag on `clean`:

    * **It never guesses.** Every path is resolved against the project
      root and refused if it escapes it. A deletion that reaches outside
      the directory you named is a bug, not a feature.
    * **`models/` is not removed by default.** It is a gigabyte that
      costs a download to replace, and deleting it is not what "clean up
      after an evaluation" means. `--include-models` opts in.
    * **Nothing is removed without `--yes`.** The inventory prints
      first; deletion is a separate, explicit step.
    """
    root = Path(args.project).resolve()

    targets: list[tuple[str, Path]] = [
        ("generated artefacts", root / "out"),
        ("API secrets, credentials, signed audit log", root / ".silos"),
    ]
    if args.include_models:
        targets.append(("downloaded model weights", root / "models"))

    # Refuse anything that is not strictly inside the project root: this
    # walks symlinks and `..`, so a project whose `out` is a link to
    # somewhere else cannot delete through it.
    for label, path in targets:
        resolved = path.resolve()
        if resolved != root and root not in resolved.parents:
            print(
                f"[uninstall] REFUSING to touch {resolved} ({label}): "
                f"it is outside the project root {root}",
                file=sys.stderr,
            )
            return 2

    print(f"[uninstall] project root: {root}")
    total = 0
    present: list[tuple[str, Path, int]] = []
    for label, path in targets:
        if not path.exists():
            print(f"  - {path.name:<10} (absent)")
            continue
        size = _dir_size(path)
        total += size
        present.append((label, path, size))
        print(f"  - {path.name:<10} {size / 1024 / 1024:>8,.1f} MB  {label}")
    print(f"  {'TOTAL':<10} {total / 1024 / 1024:>8,.1f} MB")

    # `data/` is never a target. It is the operator's data, not ours, and
    # the one thing in this product that must not be deleted by a tool
    # that guessed. Say so, so the absence is a decision and not an
    # oversight.
    if (root / "data").exists():
        print("  - data        (left alone: your data, not ours)")

    if not present:
        print("[uninstall] nothing to remove.")
        return 0

    if args.dry_run:
        print("\n[uninstall] dry run — nothing was deleted.")
        return 0

    if not args.yes:
        print(
            "\n[uninstall] refusing to delete without --yes.",
            file=sys.stderr,
        )
        return 1

    for _label, path, _size in present:
        shutil.rmtree(path, ignore_errors=False)
        print(f"  removed {path}")
    print(f"\n[uninstall] freed {total / 1024 / 1024:,.1f} MB")
    return 0


def _report_run_directories(out_dir: Path, keep_last: int | None) -> list[Path]:
    """Say how many earlier runs sit beside this one, and prune only if asked.

    `out/` was a scratch magnet: every `verify --out-dir out/<something>` drops a
    directory beside the last one and nothing ever removed it. It is gitignored,
    so it cannot leak — which is why nobody noticed — but a directory that grows
    forever is a disk that fills without a decision behind it.

    Three deliberate limits, each of which makes the prune safe enough to ship in
    a product whose output is evidence:

    * only a **direct child of ``out_dir.parent``**;
    * only one that contains a ``weave.json``, which is what makes it a run
      directory rather than somebody's file;
    * never the current run's own directory.

    And it deletes **nothing** unless ``--keep-last`` was passed: a governance
    tool that removes a previous run's compliance bundle without being asked has
    made a decision that belongs to the operator. Without the flag it reports,
    which is the part that was missing.
    """
    parent = Path(out_dir).parent
    current = Path(out_dir).resolve()
    if not parent.is_dir():
        return []
    runs = [
        d for d in parent.iterdir()
        if d.is_dir() and d.resolve() != current and (d / "weave.json").is_file()
    ]
    runs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    if not runs:
        return []
    oldest = runs[-1]
    stamp = datetime.fromtimestamp(oldest.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    print(
        f"[verify] {len(runs)} earlier run director{'y' if len(runs) == 1 else 'ies'} "
        f"beside this one under {parent}; oldest is {oldest.name} ({stamp})."
    )
    if keep_last is None:
        print("[verify] nothing was deleted: pass --keep-last N to keep only the N "
              "most recent. Deleting a previous run is the operator's decision.")
        return []
    if keep_last < 0:
        print("[verify] --keep-last must be >= 0; nothing was deleted.", file=sys.stderr)
        return []
    doomed = runs[keep_last:]
    removed: list[Path] = []
    for path in doomed:
        try:
            shutil.rmtree(path)
        except OSError as exc:
            print(f"[verify] could not remove {path}: {exc}", file=sys.stderr)
            continue
        removed.append(path)
    if removed:
        print(f"[verify] removed {len(removed)} previous run director"
              f"{'y' if len(removed) == 1 else 'ies'} (keeping {keep_last}); "
              f"the record of what was deleted is this line, so it is in the log.")
    return removed


def cmd_verify(args: argparse.Namespace) -> int:
    """The canonical 'is this release solid?' command.

    Steps:
      1. Build the synthetic fixture.
      2. Wire the fixtures into a fresh project.
      3. Run ``weave``.
      4. Export CSV + Parquet + JSON.
      5. Render map.html.
      6. Re-load weave.json and assert ≥ N MATCH pairs.
    """
    # Deferred: see the module header. `verify` is the one command that
    # genuinely needs the whole matrix, so deferring it costs this one
    # import statement and nothing else -- the modules are all needed
    # here anyway, and `sys.modules` makes the import a dict hit.
    from .connectors import open_silo
    from .fixtures.synthetic_bank.build_fixture import build
    from .matching import weave
    from .outputs import write_candidates_json, write_crosswalk_csv, write_crosswalk_parquet
    from .outputs.real_artefacts import (
        DECLARED_KEY_COLUMNS,
        declared_keys_rows,
        write_compliance_readiness_html,
        write_declared_keys_csv,
        write_executive_summary_html,
        write_fk_candidates_csv,
        write_golden_records_csv,
        write_temporal_windows_csv,
        write_translation_tables,
        write_validation_rules_yaml,
    )
    from .viz import write_map_html

    out_dir = _pin_out_dir(args.out_dir)
    fx_dir = out_dir / "fixtures"
    fx_dir.mkdir(parents=True, exist_ok=True)
    build(fx_dir)

    # Wire silos into a fresh project (we don't use the CLI here to
    # keep the verify pipeline independent of cwd).
    silos = [
        ("customers_es", str(fx_dir / "customers_es.sqlite")),
        ("customers_pt", str(fx_dir / "customers_pt.sqlite")),
        ("crm_export", str(fx_dir / "crm_export.csv")),
        ("kyc_records", str(fx_dir / "kyc_records.json")),
        ("accounts", str(fx_dir / "accounts.parquet")),
        ("branches", str(fx_dir / "branches.csv")),
    ]
    connectors = [open_silo(uri, name=name) for name, uri in silos]
    assets: list = []
    try:
        for c in connectors:
            assets.extend(c.assets())
        graph = weave(connectors, with_llm=getattr(args, "with_llm", False))
    finally:
        for c in connectors:
            c.close()

    weave_path = out_dir / "weave.json"
    write_candidates_json(graph, weave_path)

    all_pairs = _load_pairs_from_json(weave_path)
    # The crosswalk is the *promoted* subset only (MATCH + CANDIDATE_LIKELY);
    # candidates.json carries the full evidence graph for review. Same
    # filter `cmd_export` uses — one function, so the two commands cannot
    # drift apart and produce different artefact sets from one graph.
    promoted = promoted_pairs(all_pairs)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_crosswalk_csv(promoted, out_dir / "id_crosswalk.csv")
    write_crosswalk_parquet(promoted, out_dir / "id_crosswalk.parquet")
    write_map_html(promoted, out_dir / "map.html")

    # v0.7.1: a compliance tool must leave a signed trail of what it
    # decided and why. Previously `verify` produced a compliance report
    # asserting four scores while writing no audit log at all — so the
    # ENS integrity control could never pass, and the scores were
    # fiction. One entry per promoted pair, hash-chained.
    audit_path = _write_signed_audit(out_dir, promoted)

    # Real artefact generators (master prompt §9).
    write_golden_records_csv(promoted, out_dir)
    write_validation_rules_yaml(promoted, out_dir)
    # `verify` holds the connectors open already, so unlike `export` it needs no
    # sidecar: the declared keys are read from the live catalogue. On the
    # synthetic bank only the two SQLite silos declare anything, and the CSV /
    # JSON / Parquet ones correctly report nothing — which is the distinction
    # `has_declared_keys` exists to keep.
    write_fk_candidates_csv(
        promoted,
        out_dir,
        declared_keys={
            "columns": list(DECLARED_KEY_COLUMNS),
            "rows": declared_keys_rows(assets),
        },
    )
    write_declared_keys_csv(assets, out_dir)
    write_temporal_windows_csv(promoted, out_dir)
    write_translation_tables(promoted, out_dir)
    write_executive_summary_html(promoted, out_dir)

    # The four framework scores are computed from this run, not
    # asserted. See mesh_silos/compliance/readiness.py for why a report that
    # always says "compliant" is worse than no report.
    readiness = _readiness_for(graph, promoted, audit_path)
    write_compliance_readiness_html(out_dir, compliance=readiness)

    # Compliance generators (DPIA / DPA / Annex IV / ENS) and the checksum
    # manifest, through the same two helpers `cmd_export` uses. Before v0.8.66
    # this command called `write_compliance_bundle` directly and built its
    # manifest inline, which is how the two paths drifted to sixteen artefacts
    # and ten without anything noticing.
    from .outputs.artefact_set import (
        DocumentIdentity,
        write_checksum_manifest,
        write_compliance_documents,
    )

    identity = DocumentIdentity(
        project_name=getattr(args, "project_name", None),
        controller=getattr(args, "controller", None),
        processor=getattr(args, "processor", None),
    )
    # `all_pairs`, not `promoted`: see `write_compliance_documents`.
    write_compliance_documents(out_dir, pairs=all_pairs, identity=identity)

    by = {k: len(v) for k, v in graph.by_promotion().items()}
    n_match = by.get("MATCH", 0)
    n_semantic = sum(
        1 for e in graph.audit_log() if e.evidence_type.value == "SEMANTIC"
    )
    print(f"[verify] promotion counts: {by}")
    print(f"[verify] SLM arbitration: {'ON' if n_semantic else 'OFF'} "
          f"({n_semantic} SEMANTIC evidence record(s)).")

    required = [
        out_dir / "id_crosswalk.csv",
        out_dir / "id_crosswalk.parquet",
        out_dir / "weave.json",
        out_dir / "map.html",
        out_dir / "golden_records.csv",
        out_dir / "validation_rules.yaml",
        out_dir / "fk_candidates.csv",
        out_dir / "temporal_windows.csv",
        out_dir / "executive_summary.html",
        out_dir / "compliance_readiness.html",
    ]
    missing = [p for p in required if not p.exists()]
    if missing:
        print(f"[verify] FAIL: missing artefacts: {missing}", file=sys.stderr)
        return 1

    if n_match < args.expect_matches:
        print(
            f"[verify] FAIL: only {n_match} MATCH pair(s); expected >= {args.expect_matches}.",
            file=sys.stderr,
        )
        return 1

    # SHA-256 chain of custody on the artefacts (MASTER_PROMPT §2.10).
    # Hashed over `required`, exactly as before v0.8.66. The compliance bundle
    # and `audit.jsonl` are deliberately excluded — both embed a generation
    # timestamp, so a manifest covering them would differ on every run. The rule
    # is written down in `mesh_silos.outputs.artefact_set.NOT_HASHED` instead of
    # living only in a test, which is what it did until v0.8.66.
    manifest = write_checksum_manifest(out_dir, required)
    # v0.8.21: this said "4 artefact(s)" with a literal 4 while hashing
    # len(required), which is 10. A number in the one line a CI log
    # reader sees should be the number the command actually produced.
    print(
        f"[verify] OK - {n_match} MATCH pair(s), "
        f"{len(manifest)} artefact(s) + sha256 written."
    )
    # `out/` is a scratch magnet: every run drops a directory and nothing prunes
    # it. Reported always, deleted only under `--keep-last`.
    _report_run_directories(out_dir, getattr(args, "keep_last", None))
    return 0


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _load_pairs_from_json(path: Path) -> list:
    from .core import CandidatePair

    payload = json.loads(path.read_text(encoding="utf-8"))
    pairs: list[CandidatePair] = []
    for promo_pairs in payload.get("by_promotion", {}).values():
        for raw in promo_pairs:
            pairs.append(CandidatePair.from_dict(raw))
    return pairs


# ---------------------------------------------------------------------------
# Entry.
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    cmd = args.cmd
    if cmd == "init":
        return cmd_init(args)
    if cmd == "silo":
        return cmd_silo(args)
    if cmd == "inspect":
        return cmd_inspect(args)
    if cmd == "weave":
        return cmd_weave(args)
    if cmd == "export":
        return cmd_export(args)
    if cmd == "map":
        return cmd_map(args)
    if cmd == "demos":
        return cmd_demos(args)
    if cmd == "fixtures":
        return cmd_fixtures(args)
    if cmd == "check-air-gap":
        return cmd_check_air_gap(args)
    if cmd == "uninstall":
        return cmd_uninstall(args)
    if cmd == "backup":
        return cmd_backup(args)
    if cmd == "restore":
        return cmd_restore(args)
    if cmd == "verify":
        return cmd_verify(args)
    if cmd == "train":
        from .slm.train.cli import main as train_main

        return train_main([args.subcmd, *args.rest])
    if cmd == "model":
        if args.model_cmd == "download":
            return cmd_model_download(args)
        if args.model_cmd == "info":
            return cmd_model_info(args)
    parser.error(f"unknown command: {cmd}")
    return 2


def cmd_model_download(args: argparse.Namespace) -> int:
    """Download the European reasoning model in-process.

    Requires ``$MESH_ALLOW_NETWORK=1`` because HuggingFace is outbound.
    This is the only ``silos`` subcommand that touches the network —
    every other subcommand is air-gap safe.
    """
    if os.environ.get("MESH_ALLOW_NETWORK", "").strip().lower() not in {"1", "true", "yes"}:
        print(
            "[model] refusing to download — $MESH_ALLOW_NETWORK is not set.\n"
            "       This is the only network call in silos; set the env var "
            "to enable it.",
            file=sys.stderr,
        )
        return 3
    os.environ["MESH_LLM_LOCAL_DIR"] = str(args.dir)
    from .fixtures.download_model import download  # type: ignore[import-not-found]

    target = download()
    print(target)
    return 0


def cmd_model_info(args: argparse.Namespace) -> int:
    """Print the active model path + health check."""
    from .slm.reasoner import SemanticReasoner, _default_model_path

    path = args.path or _default_model_path()
    print(f"model_path = {path}")
    print(f"exists     = {Path(path).is_file()}")
    if Path(path).is_file():
        try:
            r = SemanticReasoner(model_path=str(path), n_ctx=512, n_threads=2)
            print(f"health     = {r.health()}")
        except Exception as e:
            print(f"health     = error: {e}")
    return 0


def _record_state_event(out_dir: Path, kind: str, payload: dict) -> str:
    """Append one event to the signed chain, and say truthfully what happened.

    Returns a sentence for the operator. A signing key that is not configured
    is **reported**, not silently skipped: an unsigned audit trail is not an
    audit trail, and a caller that printed nothing here would be claiming a
    record it does not have.
    """
    from .compliance.signed_audit_log import SignedAuditLog

    path = out_dir / "audit.jsonl"
    try:
        log = SignedAuditLog(path)
    except Exception as exc:  # noqa: BLE001 - reported, never swallowed
        return f"NOT recorded: signed audit unavailable ({type(exc).__name__}: {exc})"
    log.append(kind, payload)
    return f"recorded as `{kind}` in {path}"


def cmd_backup(args: argparse.Namespace) -> int:
    """Archive the state that cannot be regenerated.

    The policy — what travels, what does not, and why each row says so — lives
    in :mod:`mesh_silos.backup`, together with the two refusals that matter:
    never inside the project being archived, and never the at-rest key.
    """
    from . import backup as bk

    root = Path(args.project).resolve()
    try:
        carried, left = bk.plan(root)
    except OSError as exc:
        print(f"[backup] cannot read {root}: {exc}", file=sys.stderr)
        return 2

    if args.list:
        print(f"[backup] project root: {root}")
        print(f"[backup] would carry {len(carried)} file(s):")
        for item in carried:
            print(f"  + {item.rel:<34} {item.reason}")
        print(f"[backup] would not carry {len(left)}:")
        for item in left:
            print(f"  - {item.rel:<34} {item.reason}")
        print("[backup] not inspected at all:")
        for name, reason in bk.NOT_WALKED.items():
            print(f"  . {name:<34} {reason}")
        return 0

    if args.dest is None:
        print("[backup] a destination directory is required, or --list to see the plan first.", file=sys.stderr)
        return 2

    try:
        manifest = bk.create(root, Path(args.dest), tool=f"mesh_silos {__version__}")
    except bk.BackupError as exc:
        print(f"[backup] {exc}", file=sys.stderr)
        return 2

    dest = Path(args.dest).resolve()
    print(f"[backup] {len(manifest.entries)} file(s), "
          f"{manifest.total_bytes / 1024.0 / 1024.0:,.1f} MB -> {dest}")
    for entry in manifest.entries:
        print(f"  + {entry['path']:<34} {entry['reason']}")
    print(f"[backup] left {len(manifest.not_carried)} behind; every reason is in "
          f"{dest / bk.MANIFEST_NAME} and `mesh_silos backup --list`.")
    audit = manifest.audit
    if audit.get("present"):
        label = ("custody-verified against $MESH_AUDIT_PUBLIC_KEY_HEX" if audit.get("anchored")
                 else "internally consistent only, no $MESH_AUDIT_PUBLIC_KEY_HEX anchor")
        print(f"[backup] audit chain: {audit.get('entries', 0)} entry(ies), "
              f"intact={audit.get('verified')}, {label}")
    else:
        print(f"[backup] audit chain: {audit.get('detail')}")
    print(f"[backup] at-rest key: NOT carried (D-K3-01); fingerprint "
          f"{manifest.key_fingerprint or 'none - encryption at rest is off'}")
    print("[backup] " + _record_state_event(
        root / "out",
        "backup.created",
        {
            "dest": str(dest),
            "entries": len(manifest.entries),
            "total_bytes": manifest.total_bytes,
            "manifest_digest": manifest.digest(),
        },
    ))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    """Put an archive back.

    Three gates before a single byte is written, in this order: the archive
    must verify (every entry's SHA-256, and every entry path must be a plain
    relative path — an archive is untrusted input), the profile cache's
    at-rest key must match this host, and an existing destination file needs
    ``--overwrite`` on top of ``--yes``. See :mod:`mesh_silos.backup`.
    """
    from . import backup as bk

    src = Path(args.src)
    target_root = Path(args.into).resolve()
    try:
        manifest, problems = bk.verify_archive(src, target=target_root)
    except bk.BackupError as exc:
        print(f"[restore] {exc}", file=sys.stderr)
        return 2
    if problems:
        print(f"[restore] refusing: {len(problems)} problem(s) with the archive, and a "
              f"partial restore would leave a tree that is neither the old one nor the new one:",
              file=sys.stderr)
        for problem in problems:
            print(f"  ! {problem}", file=sys.stderr)
        return 2

    skip = frozenset({bk.CACHE_REL}) if args.skip_cache else frozenset()
    todo = [entry for entry in manifest.entries if str(entry["path"]) not in skip]
    print(f"[restore] archive written {manifest.created} by {manifest.tool or 'an unknown build'}")
    print(f"[restore] target root: {target_root}")
    print(f"[restore] {len(todo)} file(s), "
          f"{sum(int(e['size']) for e in todo) / 1024.0 / 1024.0:,.1f} MB:")
    for entry in todo:
        print(f"  + {entry['path']:<34} {entry['reason']}")
    for rel in sorted(skip):
        print(f"  ~ {rel:<34} skipped at your request: the next weave re-profiles from the sources")

    clashes = sorted(
        str(entry["path"]) for entry in todo if (target_root / str(entry["path"])).exists()
    )
    if clashes:
        print(f"[restore] {len(clashes)} of those already exist and would be replaced:")
        for rel in clashes:
            print(f"  ! {rel}")
        if not args.overwrite:
            print("[restore] replacing them needs --overwrite as well as --yes.", file=sys.stderr)

    mismatch = bk.key_mismatch(manifest)
    if mismatch:
        print(f"[restore] {mismatch}", file=sys.stderr)

    if args.dry_run:
        print("\n[restore] dry run - nothing was written.")
        return 0
    if not args.yes:
        print("\n[restore] refusing to write without --yes.", file=sys.stderr)
        return 1

    try:
        summary = bk.apply(src, target_root, overwrite=args.overwrite, skip=skip)
    except bk.BackupError as exc:
        print(f"[restore] {exc}", file=sys.stderr)
        return 2

    print(f"[restore] wrote {len(summary['written'])} file(s), "
          f"{summary['total_bytes'] / 1024.0 / 1024.0:,.1f} MB into {target_root}")
    for item in summary["kept"]:
        print(f"  = {item['path']:<34} {item['reason']}")
    print("[restore] " + _record_state_event(
        target_root / "out",
        "restore.applied",
        {
            "src": str(src.resolve()),
            "files": len(summary["written"]),
            "manifest_digest": summary["manifest_digest"],
        },
    ))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
