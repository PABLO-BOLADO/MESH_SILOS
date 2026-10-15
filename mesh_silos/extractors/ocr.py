"""Local OCR - an honest capability detector, never a fake.

The hard constraint
-------------------
MESH_SILOS runs air-gapped: zero egress. So there is exactly one admissible
OCR path here, a **locally installed** engine, and this module contains
no HTTP client, no API key, no vendor SDK and no "send the image to be
processed" fallback. If a cloud OCR endpoint is ever added to this
product it does not belong in this file.

What is actually implemented, and what is not
---------------------------------------------
:class:`engine_status` is fully implemented and tested: it reports
whether a Tesseract binary is on ``PATH`` and whether the
``pytesseract`` wrapper is importable.

:func:`extract` has a real ``pytesseract`` branch **and it is
unverified in this repository**. No Tesseract binary exists on the
build or CI host, so that branch has never executed against a real
image. It is written defensively and the module is honest about it: if
anything is missing, missing, or fails, the caller gets an
:class:`~mesh_silos.extractors.base.ExtractionUnavailable` that says which
piece is absent and how to install it. A stub that returned plausible
text nobody could trace back to an engine would be far worse for a
governance product than an extractor that refuses and explains.

Tesseract installation, stated exactly
--------------------------------------
1. Binary: install the Tesseract OCR engine **on the machine, from a
   local installer or internal mirror** - Windows: the UB Mannheim
   build; Debian/Ubuntu: ``apt install tesseract-ocr``; macOS:
   ``brew install tesseract``. Then ensure ``tesseract --version``
   works on ``PATH``.
2. Python wrapper: ``pip install 'silos[ocr]'`` (offline wheelhouse is
   fine; ``pytesseract`` is pure Python).
3. Optional: set the ``TESSERACT_CMD`` environment variable if the
   binary is not on ``PATH``.

Both steps are local. Nothing here contacts a network at any point,
including during the availability probe.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from .base import ExtractionError, ExtractionResult, ExtractionUnavailable, finalize

#: Environment override for a Tesseract binary that is installed but
#: not on PATH.
TESSERACT_ENV = "TESSERACT_CMD"

#: Shown when nothing is installed. Exact steps, no padding.
OCR_INSTALL_HINT = (
    "OCR is not available: MESH_SILOS runs air-gapped and only accepts a locally "
    "installed engine. Install Tesseract on this machine (offline installer or "
    "internal mirror: 'apt install tesseract-ocr', 'brew install tesseract', or the "
    "UB Mannheim Windows build), make sure 'tesseract --version' works on PATH "
    f"(or set {TESSERACT_ENV}), then install the wrapper with pip install 'silos[ocr]'."
)

#: File suffixes routed here by :func:`mesh_silos.extractors.extract`.
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"})

#: Languages passed to Tesseract. Kept minimal on purpose: each extra
#: language is a multi-megabyte local model the user must install.
DEFAULT_LANG = "spa+eng"


def _tesseract_binary() -> str | None:
    """Locate the local Tesseract binary, or None."""
    configured = os.environ.get(TESSERACT_ENV, "").strip()
    if configured and Path(configured).exists():
        return configured
    return shutil.which("tesseract")


def _has_pytesseract() -> bool:
    """True when the pure-Python wrapper is importable. No side effects."""
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return True


def is_available() -> bool:
    """True only when a real, runnable OCR engine is installed."""
    return bool(_tesseract_binary()) and _has_pytesseract()


def engine_status() -> dict[str, object]:
    """Describe the OCR capability of this machine.

    Mirrors ``mesh_silos.connectors.unavailable_schemes()``: an operator (or
    ``/healthz``) can ask what is missing before uploading the one file
    that needs it, instead of discovering it as a failed request.

    Keys: ``available``, ``tesseract``, ``pytesseract``, ``reason``,
    ``hint``.
    """
    binary = _tesseract_binary()
    wrapper = _has_pytesseract()
    available = bool(binary) and wrapper
    if available:
        reason = ""
    elif not binary:
        reason = "no local Tesseract binary found on PATH"
    else:
        reason = "Tesseract binary found but the pytesseract wrapper is not installed"
    return {
        "available": available,
        "tesseract": binary or "",
        "pytesseract": wrapper,
        "reason": reason,
        # The install hint is exactly what an operator needs when the
        # capability is missing, and noise when it is present.
        "hint": "" if available else OCR_INSTALL_HINT,
        # No OCR service, no uploads, no vendor SDK. Stated so an
        # auditor reading the artefact does not have to infer it.
        "network": "never",
    }


def _require_engine() -> str:
    binary = _tesseract_binary()
    if not binary:
        raise ExtractionUnavailable(OCR_INSTALL_HINT)
    if not _has_pytesseract():
        raise ExtractionUnavailable(
            f"Tesseract is installed ({binary}) but the pytesseract wrapper is not "
            f"installed. Install it offline with: pip install 'silos[ocr]'"
        )
    return binary


def _page_count(image) -> int:
    """Frame count for a multi-page TIFF, else 1."""
    try:
        frames = getattr(image, "n_frames", 1)
        return max(1, int(frames))
    except Exception:  # noqa: BLE001 - a broken frame counter is not fatal
        return 1


def extract(
    path: str | Path,
    *,
    redact_pii: bool = True,
    lang: str = DEFAULT_LANG,
) -> ExtractionResult:
    """OCR an image **locally**.

    Raises :class:`ExtractionUnavailable` with exact installation steps
    when no engine is installed, and :class:`ExtractionError` when the
    image cannot be decoded. Never returns fabricated text.
    """
    _require_engine()
    p = Path(path)
    if not p.exists():
        raise ExtractionError(f"file not found: {p}")

    import pytesseract
    from PIL import Image, UnidentifiedImageError

    binary = os.environ.get(TESSERACT_ENV, "").strip()
    if binary and Path(binary).exists():
        pytesseract.pytesseract.tesseract_cmd = binary

    try:
        with Image.open(p) as image:
            pages = _page_count(image)
            try:
                text = pytesseract.image_to_string(image, lang=lang)
            except pytesseract.TesseractError as exc:
                # Most often a language pack that is not installed.
                raise ExtractionError(
                    f"{p.name}: the local Tesseract rejected the request ({exc}). "
                    f"If this mentions a language, install the '{lang}' language data "
                    f"package locally and retry."
                ) from exc
    except ExtractionError:
        raise
    except UnidentifiedImageError as exc:
        raise ExtractionError(
            f"{p.name} is not an image Pillow can decode. Check the file really is an "
            f"image and not renamed."
        ) from exc
    except FileNotFoundError as exc:
        raise ExtractionUnavailable(
            f"Tesseract was found at install time but is gone now ({exc}). {OCR_INSTALL_HINT}"
        ) from exc
    except OSError as exc:
        raise ExtractionError(f"cannot read {p.name}: {exc}") from exc

    warnings: list[str] = []
    if not text.strip():
        warnings.append(
            "the local OCR engine returned no text - the image may be blank, or "
            "rotated/low-contrast beyond recognition"
        )

    return finalize(
        kind="image",
        text=text.strip(),
        pages=pages,
        warnings=warnings,
        source=p,
        redact_pii=redact_pii,
    )


__all__ = [
    "DEFAULT_LANG",
    "IMAGE_SUFFIXES",
    "OCR_INSTALL_HINT",
    "TESSERACT_ENV",
    "engine_status",
    "extract",
    "is_available",
]