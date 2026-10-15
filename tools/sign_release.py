"""GPG release signer.

Wraps the system ``gpg`` (or ``gpg2``) binary to:

1. Generate a per-release manifest (SHA-256 of every artefact under
   ``out/``).
2. Sign the manifest with the operator's release key.
3. Write a detached signature next to the manifest.

We shell out to ``gpg`` rather than reimplementing OpenPGP — that's
the only sane way to stay interoperable with every auditor's toolchain.

Usage::

    python tools/sign_release.py --version 0.1.0 --key-id <fpr>

The script refuses to sign if no artefact manifest exists. Run
``mesh_silos verify`` first.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=Path("out"))
    parser.add_argument("--version", required=True, help="Release version, e.g. 0.1.0")
    parser.add_argument(
        "--key-id",
        default=None,
        help="GPG fingerprint / key id (defaults to the default-secret-key).",
    )
    parser.add_argument(
        "--gpg",
        default=shutil.which("gpg") or shutil.which("gpg2") or "gpg",
        help="Path to gpg binary.",
    )
    args = parser.parse_args(argv)

    out_dir: Path = args.out_dir
    if not out_dir.exists():
        print(f"[sign_release] ERROR: {out_dir} does not exist; run 'mesh_silos verify' first.", file=sys.stderr)
        return 2

    manifest = out_dir.parent / f"release-{args.version}.SHA256SUMS"
    lines = []
    for f in sorted(out_dir.iterdir()):
        if f.is_file():
            lines.append(f"{_sha256(f)}  {f.name}")
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[sign_release] Wrote {manifest}")

    sig = Path(str(manifest) + ".asc")
    cmd = [args.gpg, "--armor", "--detach-sign", "--output", str(sig)]
    if args.key_id:
        cmd += ["--local-user", args.key_id]
    cmd.append(str(manifest))
    print(f"[sign_release] Running: {' '.join(cmd)}")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"[sign_release] gpg failed:\n{r.stderr}", file=sys.stderr)
        return r.returncode

    print(f"[sign_release] Wrote {sig}")
    print("[sign_release] Done. To verify:")
    print(f"  gpg --verify {sig.name} {manifest.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
