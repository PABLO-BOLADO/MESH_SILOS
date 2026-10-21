"""The documented two-step, run the way the documentation states it.

## What was broken, and why nothing saw it

`README.md` says an operator runs `mesh_silos weave` and then `mesh_silos export`
over the result. Those two commands were exercised in this suite — but never
**into the same output directory**, and that is the only arrangement in which the
defect appears:

    [weave]  writes declared_keys.csv  ->  a *directory* named declared_keys.csv
    [export] writes declared_keys.csv  ->  PermissionError: [Errno 13] `[M]`

The cause was one argument: `cmd_weave` passed `out / "declared_keys.csv"` to
`write_declared_keys_csv`, whose second parameter is an **out-dir**. It therefore
`mkdir`-ed the file path and wrote the CSV one level deeper. Every other caller
passes a directory, so the function was right and the call was wrong.

Three gates were green through all of it, and the reason each one was blind is
worth keeping:

* `tests/integration/test_artefact_set_parity.py` runs `verify` (which does both
  steps in-process, with the correct argument) and then `export` into a **fresh**
  directory, where no `declared_keys.csv` folder exists to collide with.
* `tools/_live_engines_e2e.py` exports into the API job's output directory, which
  the CLI `weave` never wrote to.
* Every unit test calls `write_declared_keys_csv` with a directory, because that
  is what its signature says.

`tools/_browser_journeys.py` found it on the first run of its fifth journey, by
preparing a project exactly as the README describes. That is the argument for
driving the product instead of its parts.

## Why a subprocess

The defect is in what the commands *do*, in sequence, to one directory. A unit
test over `write_declared_key_rows` would have passed before and after, because
the function was never wrong.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

pytest.importorskip("pyarrow", reason="`export` writes a Parquet crosswalk")


def _run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "mesh_silos", *args],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=600,
    )


@pytest.fixture(scope="module")
def project(tmp_path_factory) -> dict:
    """Two CSV silos registered, woven and exported into **one** directory."""
    root = tmp_path_factory.mktemp("weave-export")
    data = root / "data"
    proj = root / "project"
    data.mkdir()
    proj.mkdir()
    (data / "clientes.csv").write_text(
        "dni,nombre\n00000001A,Cliente 1\n00000002A,Cliente 2\n", encoding="utf-8")
    (data / "crm.csv").write_text(
        "dni,nombre,segmento\n00000001A,Cliente 1,premium\n00000002A,Cliente 2,basico\n",
        encoding="utf-8")

    env = dict(os.environ)
    env.update({
        "MESH_ALLOW_NETWORK": "1",
        "MESH_LLM_DISABLED": "1",
        "MESH_DATA_ROOT": str(data),
        "MESH_DATA_ROOTS": str(data),
        "PYTHONPATH": str(REPO),
    })
    for name in ("clientes", "crm"):
        done = _run(["silo", "add", str(data / f"{name}.csv"),
                     "--name", name, "--project", str(proj)], env)
        assert done.returncode == 0, f"`silo add {name}`:\n{done.stdout}\n{done.stderr}"

    out = proj / "out"
    done = _run(["weave", "--project", str(proj), "--out", str(out / "weave.json")], env)
    assert done.returncode == 0, f"`weave`:\n{done.stdout}\n{done.stderr}"

    exported = _run(["export", "--from", str(out / "weave.json"), "--out-dir", str(out)], env)
    return {"out": out, "env": env, "export": exported}


class TestTheDocumentedWorkflow:
    def test_weave_leaves_declared_keys_as_a_file(self, project):
        """The half that was wrong: a file, not a directory with the same name."""
        out = project["out"]
        target = out / "declared_keys.csv"
        assert target.exists(), sorted(p.name for p in out.iterdir())
        assert target.is_file(), (
            "`weave` left declared_keys.csv as a directory: `cmd_weave` passed the "
            "file path to a writer whose argument is an out-dir, so the joined "
            "path became declared_keys.csv/declared_keys.csv"
        )
        assert target.read_text(encoding="utf-8").splitlines()[0].split(",")[0] == "silo"

    def test_export_into_the_same_directory_succeeds(self, project):
        """The step that crashed. Same `out/`, exactly as the README states."""
        done = project["export"]
        assert done.returncode == 0, (
            "`export` into the directory `weave` wrote must work; it failed with\n"
            f"--- stdout ---\n{done.stdout}\n--- stderr ---\n{done.stderr}"
        )

    def test_the_full_declared_set_is_there_after_both_steps(self, project):
        """The point of the pair of commands: `PRODUCED_BY_EVERY_PATH`, in full."""
        from mesh_silos.outputs.artefact_set import PRODUCED_BY_EVERY_PATH

        missing = []
        for name in PRODUCED_BY_EVERY_PATH:
            target = project["out"] / name.rstrip("/")
            if name.endswith("/"):
                if not target.is_dir():
                    missing.append(name)
            elif not target.is_file():
                missing.append(name)
        assert missing == [], f"the documented workflow left {missing} missing"

    def test_the_manifest_did_not_hash_a_declared_keys_directory(self, project):
        """A stray directory would have been hashed as a name nobody can resolve."""
        entries = [
            line.partition("  ")[2].strip()
            for line in (project["out"] / "artefacts.sha256").read_text(
                encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert "declared_keys.csv" in entries, entries
        assert "declared_keys.csv/declared_keys.csv" not in entries, entries
