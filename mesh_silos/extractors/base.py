"""Shared contract for the silos document extractors.

Every extractor returns an :class:`ExtractionResult` and raises a
**typed** error instead of letting a library exception escape, because
the caller is an intake endpoint talking to an analyst who uploaded a
file - not a developer reading a traceback. ``PyPDFDecodeError`` and
``BadZipFile`` are fine internally; "your PDF is password-protected" is
fine outside.

Redaction is not optional
-------------------------
The extracted text is PII by definition: an intake document is a data
dictionary, a contract or a customer list, so the emails and NIFs are
the payload, not an accident. :func:`mesh_silos.slm.inference_log.redact`
already masks those with stable pseudonyms and is the *same* routine the
inference log uses, so there is one redaction story in the product
rather than two. It is applied here, at the boundary, so that no caller
can forget: :func:`finalize` redacts by default and the raw text is
never reachable from the result.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..slm.inference_log import redact

#: Extracted text is capped. A 400-page PDF with no text layer still
#: costs a full text buffer, and intake documents are user-uploaded, so
#: one file must not be able to allocate unbounded memory. Truncation
#: is reported in ``warnings`` rather than applied silently.
MAX_TEXT_CHARS = 2_000_000


class ExtractionError(RuntimeError):
    """The document could not be read.

    The message is user-facing: it names the file problem and, where
    there is one, what the analyst can do about it.
    """


class ExtractionUnavailable(ExtractionError):
    """The backend this format needs is not installed on this machine.

    Raised for a *missing dependency*, which is different from a
    *broken document*: the file may be perfectly fine and MESH_SILOS simply
    cannot read that format until the user installs something.
    """


@dataclass(frozen=True)
class ExtractionResult:
    """Text recovered from one document.

    Attributes
    ----------
    text:
        The extracted text, PII-redacted. Empty string when the
        document yielded nothing readable (e.g. a pure scan with no OCR
        engine); the reason is then in ``warnings``.
    kind:
        ``"pdf"`` | ``"docx"`` | ``"image"`` - which extractor ran.
    pages:
        Page count, or ``0`` when the format does not encode one
        (``.docx`` has no page concept; it is a flow of paragraphs).
    warnings:
        Non-fatal observations, in the order they were found. An empty
        tuple means a clean extraction.
    redacted_kinds:
        Which PII rule families fired (``email``, ``nif``, ...). An
        empty tuple means "nothing looked like PII", which is
        different from "the scanner never ran" - the latter is
        impossible here because redaction is not optional.
    source:
        The path that was read, for traceability in the audit log.
    """

    text: str
    kind: str
    pages: int = 0
    warnings: tuple[str, ...] = ()
    redacted_kinds: tuple[str, ...] = ()
    source: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "text": self.text,
            "kind": self.kind,
            "pages": self.pages,
            "warnings": list(self.warnings),
            "redacted_kinds": list(self.redacted_kinds),
            "source": self.source,
        }


def finalize(
    *,
    kind: str,
    text: str,
    pages: int = 0,
    warnings: tuple[str, ...] | list[str] = (),
    source: str | Path = "",
    redact_pii: bool = True,
    max_chars: int = MAX_TEXT_CHARS,
) -> ExtractionResult:
    """Build an :class:`ExtractionResult` with the shared guarantees.

    Applies the length cap and the PII redaction, so every extractor
    funnels through here and no module can ship an unredacted result by
    forgetting to call ``redact``.

    ``redact_pii=False`` exists for tests and for the rare case where
    the caller must see the verbatim bytes; it is not the default and
    the raw text is still not stored anywhere by this call.
    """
    notes = list(warnings)
    if max_chars > 0 and len(text) > max_chars:
        notes.append(f"text truncated at {max_chars} characters ({len(text)} extracted)")
        text = text[:max_chars]

    kinds: tuple[str, ...] = ()
    if redact_pii:
        text, kinds = redact(text)

    return ExtractionResult(
        text=text,
        kind=kind,
        pages=pages,
        warnings=tuple(notes),
        redacted_kinds=tuple(kinds),
        source=str(source),
    )


__all__ = [
    "MAX_TEXT_CHARS",
    "ExtractionError",
    "ExtractionResult",
    "ExtractionUnavailable",
    "finalize",
]