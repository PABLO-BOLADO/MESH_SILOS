#!/usr/bin/env python3
"""Fail if the working tree contains anything that looks like a credential.

Why this is a repo script and not a SaaS scanner
------------------------------------------------
MESH_SILOS is an air-gapped product. Its whole security story is "no outbound
network", and its CI runs the same way the product does. A secret scanner that
phones home, or that only exists as a hosted GitHub Action, would be the one
component of this repository that needs the network — and the one component
that could not be run by an operator on a disconnected machine.

So this is ~200 lines of stdlib regex, it runs in about a second, and it can be
executed by anyone with a checkout:

    python tools/_scan_secrets.py            # scan, exit 1 on findings
    python tools/_scan_secrets.py --staged   # scan only what `git add`ed

What it looks for
-----------------
Two classes, deliberately kept apart:

1. **Shapes that are always a credential** — AWS key ids, GitHub tokens, Slack
   tokens, Google API keys, PEM private-key headers, JWTs. These have a fixed
   prefix and a fixed length, so a match is a finding, not a suspicion.

2. **Assignments of long literals to a sensitive name** — `password = "…"`,
   `api_key: "…"`. These are how a real credential most often leaks into a
   test helper or a config default, and the length floor is what keeps the rule
   from firing on `password = os.environ[...]`.

A third, weaker class — bare high-entropy strings — is **not** implemented on
purpose. It cannot be made to pass on this repository: `mesh_silos/backend/csp_hashes.json`
is 14 base64 CSP hashes, `frontend/package-lock.json` is thousands of integrity
hashes, and the fixtures are full of synthetic IBANs. A detector that has to
allowlist half the tree to pass is a detector everyone learns to ignore. The
high-confidence classes above are what actually catch leaks.

Opting a line out
-----------------
Some lines must match: the regexes are tested, and a test for "a hardcoded
password is rejected" contains a hardcoded password. Those lines end with

    # allowlist-secret: <why>

and the reason is mandatory — an opt-out without a reason is how a real secret
eventually gets waved through. `_ALLOWLISTED_PATHS` is for whole files whose
content is structurally uninteresting (a hash manifest).

Exit codes: 0 clean, 1 findings, 2 could not scan.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: Whole files that are hash manifests, not credential stores. Kept to two
#: entries on purpose: every addition here is an area the scanner no longer
#: looks at.
_ALLOWLISTED_PATHS = frozenset(
    {
        "mesh_silos/backend/csp_hashes.json",  # CSP sha256 source expressions
        "frontend/package-lock.json",  # npm integrity hashes
    }
)

#: Markers that opt a single line out. The reason after the colon is required.
_OPT_OUT_RE = re.compile(r"#\s*allowlist-secret:\s*\S", re.IGNORECASE)

#: Symbols this scanner never reads.
_SKIP_SUFFIXES = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".woff",
        ".woff2", ".ttf", ".eot", ".zip", ".gz", ".whl", ".gguf", ".parquet",
        ".sqlite", ".so", ".pyd", ".dll", ".exe", ".bin", ".pyc",
    }
)

#: Directories that are generated, vendored or user data — never source.
_SKIP_DIRS = frozenset(
    {
        ".git", ".venv", ".venv-llm", "venv", "env", "node_modules", "out",
        "build", "dist", "__pycache__", ".pytest_cache", ".ruff_cache",
        ".mypy_cache", ".hypothesis", ".next", "htmlcov", ".silos", "models",
    }
)

#: Fixed-shape credential patterns. A match here is never a false positive in
#: the sense of "could be innocent text" — these prefixes exist only to name a
#: credential.
_CREDENTIAL_SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("AWS access key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("GitHub fine-grained PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9]{32,}\b")),
    ("private key block", re.compile(
        r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("JSON Web Token", re.compile(
        r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
)

#: Long literal assigned to a sensitive name. The `{12,}` floor is the point:
#: `password = getenv(...)`, `secret = None` and `token = ""` all stay silent.
_SENSITIVE_ASSIGNMENT = re.compile(
    r"""(?ix)
    \b(?:password|passwd|pwd|secret|api[_-]?key|apikey|access[_-]?token|
         auth[_-]?token|client[_-]?secret|private[_-]?key)\b
    \s*[:=]\s*
    (?:[rubf]{0,2})?                    # optional string prefix
    ["']([^"'\n]{12,})["']
    """
)

#: A long literal that is obviously not a stored credential: an opaque token
#: has no code punctuation in it, so a captured "literal" containing brackets
#: means the regex matched code rather than a credential. Observed in this
#: repository: `ln.startswith("password=")][0].split("=", 1)[1]` — the rule
#: saw `password="`, took everything up to the next quote, and reported
#: `)][0].split(` as a secret.
_CODE_PUNCTUATION = frozenset("()[]{}<>;")

#: A long literal that is obviously not a stored credential.
_PLACEHOLDER_HINTS = (
    "example", "changeme", "placeholder", "dummy", "your-", "your_", "xxx",
    "redacted", "todo", "fixme", "the ", "<", "${", "%s",
)


def _candidate_files(root: Path, staged_only: bool) -> list[Path]:
    """The files worth reading: tracked (or staged) text files, nothing else."""
    try:
        if staged_only:
            out = subprocess.run(
                ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
                cwd=root, capture_output=True, text=True, check=True,
            ).stdout
        else:
            out = subprocess.run(
                ["git", "ls-files"], cwd=root,
                capture_output=True, text=True, check=True,
            ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"[secrets] could not list files via git: {exc}", file=sys.stderr)
        raise SystemExit(2)

    files: list[Path] = []
    for name in out.splitlines():
        name = name.strip()
        if not name:
            continue
        path = root / name
        if path.suffix.lower() in _SKIP_SUFFIXES:
            continue
        if any(part in _SKIP_DIRS for part in Path(name).parts):
            continue
        if name.replace("\\", "/") in _ALLOWLISTED_PATHS:
            continue
        if path.is_file():
            files.append(path)
    return files


def _redact(value: str) -> str:
    """Show enough to locate the finding, never enough to use it."""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}…{value[-2:]} ({len(value)} chars)"


def _is_placeholder(literal: str) -> bool:
    """True when a captured literal cannot be a stored credential."""
    if any(ch in _CODE_PUNCTUATION for ch in literal):
        return True
    lowered = literal.lower()
    return any(hint in lowered for hint in _PLACEHOLDER_HINTS)


def scan_paths(paths: list[Path], root: Path) -> list[str]:
    """Return one human-readable finding per hit: `path:line: kind (value)`.

    A line is opted out only by `# allowlist-secret: <reason>` **on that same
    line**, with a reason after the colon. Same-line only is deliberate: a
    marker that also covered the following block would silently excuse
    anything appended below it later.
    """
    findings: list[str] = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeDecodeError):
            # A binary or unreadable file is not a text leak; the suffix filter
            # above already removed the usual ones.
            continue
        rel = path.relative_to(root).as_posix()
        for number, line in enumerate(text.splitlines(), start=1):
            if _OPT_OUT_RE.search(line):
                continue
            for kind, pattern in _CREDENTIAL_SHAPES:
                m = pattern.search(line)
                if m:
                    findings.append(f"{rel}:{number}: {kind} → {_redact(m.group(0))}")
            m = _SENSITIVE_ASSIGNMENT.search(line)
            if m and not _is_placeholder(m.group(1)):
                findings.append(
                    f"{rel}:{number}: literal assigned to a credential "
                    f"name → {_redact(m.group(1))}"
                )
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--staged", action="store_true",
                    help="scan only the files staged for commit")
    ap.add_argument("--root", type=Path, default=REPO)
    args = ap.parse_args(argv)

    root: Path = args.root.resolve()
    paths = _candidate_files(root, args.staged)
    findings = scan_paths(paths, root)

    scope = "staged files" if args.staged else f"{len(paths)} tracked file(s)"
    if not findings:
        print(f"[secrets] clean — scanned {scope}, no credential-shaped text")
        return 0

    print(f"[secrets] {len(findings)} finding(s) in {scope}:", file=sys.stderr)
    for line in findings:
        print(f"  {line}", file=sys.stderr)
    print(
        "\nIf a match is intentional (a test for the detector itself), append "
        "`# allowlist-secret: why` to that line. Otherwise remove the "
        "credential and rotate it — assume it is already public.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
