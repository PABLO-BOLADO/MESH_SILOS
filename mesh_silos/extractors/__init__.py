"""MESH_SILOS document extractors — PDF, DOCX, local OCR (MASTER §2 tree).

Public surface
--------------
::

    from mesh_silos.extractors import extract, ExtractionResult

    result = extract("/path/to/customer-list.pdf")
    result.text        # PII already redacted
    result.pages       # 0 when the format has no page concept
    result.warnings    # scanned PDF, page count unavailable, ...

``extract`` is the single entry point the intake path needs: it picks
the extractor from the file suffix and funnels the result through the
same redaction and length cap every extractor applies, so a caller
cannot accidentally persist an unredacted document.

Three rules this package holds to
---------------------------------
1. **Air-gap.** No module here opens a socket. OCR is local-only and
   says so (:mod:`mesh_silos.extractors.ocr`).
2. **Optional, not required.** PDF needs ``pypdf`` and OCR needs a
   local Tesseract, both declared as extras. A missing backend raises
   :class:`ExtractionUnavailable` with installation instructions; it
   never breaks importing this package for the formats that do work.
3. **No raw PII escapes.** :func:`~mesh_silos.extractors.base.finalize`
   redacts with the same routine as the inference log, so intake
   documents cannot copy emails and NIFs into another artefact.
"""

from __future__ import annotations

from pathlib import Path

from . import docx, ocr, pdf
from .base import (
    MAX_TEXT_CHARS,
    ExtractionError,
    ExtractionResult,
    ExtractionUnavailable,
    finalize,
)

#: Suffix -> extractor module. An intake upload is dispatched on the
#: suffix, because the master prompt's intake is a drag-and-drop of
#: business documents and sniffing content types is guesswork.
_DISPATCH: dict[str, object] = {
    ".pdf": pdf,
    ".docx": docx,
    ".docm": docx,
    **{suffix: ocr for suffix in ocr.IMAGE_SUFFIXES},
}

#: Suffixes ``extract`` accepts, sorted, for error messages and docs.
SUPPORTED_SUFFIXES: tuple[str, ...] = tuple(sorted(_DISPATCH))

#: DOCX needs nothing, so it is always available.
SUPPORTED_FORMATS: tuple[str, ...] = ("docx", "pdf", "image (local OCR only)")


def _dispatch(suffix: str):
    module = _DISPATCH.get(suffix)
    if module is None:
        raise ExtractionError(
            f"unsupported document type '{suffix or '(no extension)'}'. "
            f"MESH_SILOS extracts: {', '.join(SUPPORTED_SUFFIXES)}. "
            f"It never uploads a file to convert it - convert locally first."
        )
    return module


def extract(path: str | Path, *, redact_pii: bool = True) -> ExtractionResult:
    """Extract text from a local document, redacting PII.

    Dispatches on the suffix: ``.pdf`` to :mod:`~mesh_silos.extractors.pdf`,
    ``.docx``/``.docm`` to :mod:`~mesh_silos.extractors.docx`, images to the
    local OCR path.

    Raises
    ------
    ExtractionError
        The document is unsupported, missing, encrypted or corrupt.
    ExtractionUnavailable
        The backend that format needs is not installed; the message
        carries the exact installation steps.
    """
    p = Path(path)
    module = _dispatch(p.suffix.lower())
    return module.extract(p, redact_pii=redact_pii)  # type: ignore[attr-defined]


def available_formats() -> dict[str, bool]:
    """Which formats this machine can actually read right now."""
    return {
        "pdf": pdf.is_available(),
        "docx": docx.is_available(),
        "image": ocr.is_available(),
    }


def unavailable_formats() -> dict[str, str]:
    """Why a format cannot be used, keyed by format.

    Same purpose as ``mesh_silos.connectors.unavailable_schemes()``: an
    operator learns that ``pdf`` is unavailable because pypdf is
    missing *before* uploading the file, instead of hitting a failed
    request. OCR reports the precise reason (no binary, or no wrapper).
    """
    out: dict[str, str] = {}
    if not pdf.is_available():
        out["pdf"] = pdf.PDF_INSTALL_HINT
    status = ocr.engine_status()
    if not status["available"]:
        out["image"] = str(status["reason"])
    return out


def ocr_status() -> dict[str, object]:
    """Full local-OCR status (binary path, wrapper, install hint)."""
    return ocr.engine_status()


__all__ = [
    "MAX_TEXT_CHARS",
    "SUPPORTED_FORMATS",
    "SUPPORTED_SUFFIXES",
    "ExtractionError",
    "ExtractionResult",
    "ExtractionUnavailable",
    "available_formats",
    "docx",
    "extract",
    "finalize",
    "ocr",
    "ocr_status",
    "pdf",
    "unavailable_formats",
]