"""PDF text extraction (``pypdf``, optional extra ``pdf``).

Why ``pypdf``
-------------
``pypdf`` is pure Python: no compiler, no system binary, no wheel that
only exists for some platforms. That matters for a product whose entire
selling point is "installs on your machine and never talks to anything",
and it is why PDF is an **extra** rather than a hard dependency - an
analyst who never ingests a PDF should not pay for the package.

Graceful degradation, all three document cases
----------------------------------------------
* **encrypted** - the empty user password is tried, because "protected
  from printing/copying" PDFs are encrypted with an empty owner/user
  password and are still perfectly readable. A real password stops
  here: MESH_SILOS does not guess passwords.
* **scanned** - a PDF whose pages carry only images has no text layer.
  ``extract_text()`` returns ``""``, which is reported as a warning
  pointing at local OCR, never as silent empty output and never as an
  error: the document was read, it just has no text.
* **corrupt** - truncated or non-PDF bytes raise ``PdfReadError`` deep
  inside pypdf; that is translated into one clear sentence.

No network is used or possible: ``pypdf`` parses bytes on disk.
"""

from __future__ import annotations

from pathlib import Path

from .base import ExtractionError, ExtractionResult, ExtractionUnavailable, finalize

#: What to print when pypdf is missing. Kept as a module constant so a
#: test can assert the exact instructions the user is shown.
PDF_INSTALL_HINT = (
    "PDF extraction needs pypdf (pure Python, no system binaries). "
    "Install it offline, e.g. from a local wheelhouse: "
    "pip install 'silos[pdf]'"
)


def _load_pypdf():
    """Import pypdf lazily, or explain how to install it.

    Lazy because the import is optional: a missing pypdf must degrade
    to "PDF is unavailable", not break importing ``mesh_silos.extractors``
    for the DOCX path.
    """
    try:
        import pypdf
    except ImportError as exc:  # pragma: no cover - depends on env
        raise ExtractionUnavailable(PDF_INSTALL_HINT) from exc
    return pypdf


def is_available() -> bool:
    """True when this machine can read PDFs."""
    try:
        _load_pypdf()
    except ExtractionUnavailable:
        return False
    return True


def _open(path: Path):
    """Open a PDF, translating every failure into a clear error."""
    pypdf = _load_pypdf()
    if not path.exists():
        raise ExtractionError(f"file not found: {path}")
    if path.is_dir():
        raise ExtractionError(f"not a file: {path}")
    try:
        return pypdf.PdfReader(str(path), strict=False)
    except pypdf.errors.PdfReadError as exc:
        raise ExtractionError(
            f"corrupt or unreadable PDF ({path.name}): the file structure is damaged "
            f"or truncated. Re-export or re-scan the document."
        ) from exc
    except OSError as exc:
        raise ExtractionError(f"cannot read {path.name}: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 - any pypdf failure is a bad PDF
        raise ExtractionError(
            f"corrupt or unreadable PDF ({path.name}): {type(exc).__name__}: {exc}"
        ) from exc


def _decrypt(reader, name: str) -> None:
    """Unlock a PDF that only carries an empty password.

    Acrobat's "no changes, no copy" permission flag encrypts with an
    empty password. Those files are readable and must not be reported
    as locked; a genuine password stops the extraction here.
    """
    if not reader.is_encrypted:
        return
    try:
        outcome = reader.decrypt("")
    except Exception as exc:  # noqa: BLE001 - broken encryption dictionary
        raise ExtractionError(
            f"{name} is encrypted and its encryption dictionary is unreadable: {exc}"
        ) from exc
    # PasswordType.NOT_DECRIED == 0
    if not outcome:
        raise ExtractionError(
            f"{name} is password-protected. MESH_SILOS does not guess passwords and "
            f"does not send the file anywhere - remove the password locally, then re-run."
        )


def extract(path: str | Path, *, redact_pii: bool = True) -> ExtractionResult:
    """Extract the text layer of ``path``.

    Returns an :class:`~mesh_silos.extractors.base.ExtractionResult` with PII
    already redacted.
    """
    p = Path(path)
    reader = _open(p)
    _decrypt(reader, p.name)

    try:
        pages = list(reader.pages)
    except Exception as exc:  # noqa: BLE001 - page tree is part of the file
        raise ExtractionError(
            f"corrupt or unreadable PDF ({p.name}): the page tree is damaged ({exc})"
        ) from exc

    warnings: list[str] = []
    chunks: list[str] = []
    empty_pages = 0
    for index, page in enumerate(pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001 - one bad page must not lose the rest
            warnings.append(f"page {index} could not be decoded: {type(exc).__name__}")
            continue
        if text.strip():
            chunks.append(text)
        else:
            empty_pages += 1

    if not pages:
        warnings.append("the PDF has no pages")

    text = "\n\n".join(chunks).strip()

    # The scanned-PDF case: the file parsed fine, it simply has no
    # glyphs. Say so explicitly, and point at the local OCR path.
    if pages and not text:
        warnings.append(
            f"no text layer found on {len(pages)} page(s) - this PDF is almost certainly a "
            f"scan or an image export. Run it through the local OCR engine "
            f"(mesh_silos.extractors.ocr) to recover the text."
        )
    elif empty_pages:
        warnings.append(f"{empty_pages} of {len(pages)} page(s) had no extractable text")

    return finalize(
        kind="pdf",
        text=text,
        pages=len(pages),
        warnings=warnings,
        source=p,
        redact_pii=redact_pii,
    )


__all__ = ["PDF_INSTALL_HINT", "extract", "is_available"]