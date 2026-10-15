"""DOCX text extraction - **stdlib only**, no ``python-docx``.

Why not python-docx
-------------------
A ``.docx`` is a ZIP archive of XML parts; the body of a typical
business document is ``word/document.xml`` and nothing in reading it
requires a third-party package. Writing it with ``zipfile`` +
``xml.etree`` costs about sixty lines and buys:

* **no dependency at all**, which for an air-gapped, size-sensitive
  product is the whole point - there is nothing to install offline;
* **no behavioural surprises**, because we read the XML the format is
  defined by rather than through another abstraction over it.

Scope, stated plainly
---------------------
This reads the *body*: paragraphs, list items, table cells (they are
paragraphs too, so they come for free) and hard line breaks. It does
not read headers, footers, footnotes, comments, tracked-change
authors, or embedded images - none of which carry document text that
intake needs, and each of which would be another part to open.

Two deliberate limits
---------------------
``pages`` is always ``0`` with a warning: the ``.docx`` format has no
page concept, it is a flow of paragraphs, and inventing a number would
be a lie in a governance report.

The XML is parsed with a size cap, because this parses **untrusted
user uploads** and entity-expansion ("billion laughs") is the obvious
attack against a stdlib XML parser on an attacker-supplied file.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from .base import ExtractionError, ExtractionResult, finalize

#: WordprocessingML namespace.
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

#: The part that holds the document body.
_BODY_PART = "word/document.xml"

#: Refuse to parse a ``document.xml`` larger than this. A legitimate
#: business document is far below it; a decompression bomb is not.
MAX_XML_BYTES = 64 * 1024 * 1024

#: A DOCTYPE declaration in a body part. Nothing legitimate writes one, and
#: expat expands internal entities, so a handful of nested ``<!ENTITY>``
#: definitions is the "billion laughs" denial of service. ``MAX_XML_BYTES``
#: above does **not** cover it: the compressed part stays tiny while the
#: expansion happens in memory inside the parser. Found by running bandit
#: (B314) over this module, which had no such guard.
_DOCTYPE_RE = re.compile(rb"<!DOCTYPE", re.IGNORECASE)

#: OLE2 compound-file magic: legacy ``.doc`` and encrypted OOXML alike.
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

#: ZIP local-file-header magic.
_ZIP_MAGIC = b"PK\x03\x04"


def is_available() -> bool:
    """Always True: this extractor has no optional dependency."""
    return True


def _read_body_xml(path: Path) -> bytes:
    """Return ``word/document.xml``, or explain precisely what is wrong."""
    if not path.exists():
        raise ExtractionError(f"file not found: {path}")
    if path.is_dir():
        raise ExtractionError(f"not a file: {path}")

    with path.open("rb") as fh:
        head = fh.read(8)

    if head.startswith(_OLE2_MAGIC):
        raise ExtractionError(
            f"{path.name} is an OLE2 compound file, not a .docx. That is either a "
            f"legacy Word 97-2003 .doc or a password-protected .docx. MESH_SILOS reads "
            f"OOXML only: convert it locally (Word/LibreOffice 'Save As .docx') - "
            f"do not email it to anyone to convert."
        )
    if not head.startswith(_ZIP_MAGIC):
        raise ExtractionError(
            f"{path.name} is not a .docx: it is neither a ZIP archive nor a Word "
            f"document. Check the file really is Word XML and not renamed .doc/.rtf."
        )

    try:
        with zipfile.ZipFile(path) as zf:
            try:
                info = zf.getinfo(_BODY_PART)
            except KeyError as exc:
                names = ", ".join(sorted(n for n in zf.namelist() if n.endswith(".xml"))[:6])
                raise ExtractionError(
                    f"{path.name} is a ZIP without {_BODY_PART}, so it is not a Word "
                    f"document. XML parts found: {names or 'none'}. A renamed .xlsx or "
                    f".pptx lands here."
                ) from exc
            if info.file_size > MAX_XML_BYTES:
                raise ExtractionError(
                    f"{path.name} declares a {_BODY_PART} of {info.file_size} bytes "
                    f"(limit {MAX_XML_BYTES}). Refusing to expand it."
                )
            return zf.read(_BODY_PART)
    except ExtractionError:
        raise
    except zipfile.BadZipFile as exc:
        raise ExtractionError(
            f"corrupt .docx ({path.name}): the ZIP central directory is damaged or the "
            f"file was truncated in transit. Re-export the document."
        ) from exc
    except OSError as exc:
        raise ExtractionError(f"cannot read {path.name}: {exc}") from exc


def _paragraph_text(paragraph: ET.Element) -> str:
    """Flatten one ``<w:p>`` into a line of text.

    Only ``<w:t>`` is collected. ``<w:delText>`` (tracked deletions) and
    ``<w:instrText>`` (field codes such as ``PAGE`` or a merge field)
    are different elements and are therefore excluded for free - the
    deleted text of a redlined contract must not reappear in intake.
    """
    parts: list[str] = []
    for node in paragraph.iter():
        tag = node.tag
        if tag == f"{_W}t":
            parts.append(node.text or "")
        elif tag == f"{_W}tab":
            parts.append("\t")
        elif tag in (f"{_W}br", f"{_W}cr"):
            parts.append("\n")
    return "".join(parts)


def extract(path: str | Path, *, redact_pii: bool = True) -> ExtractionResult:
    """Extract the body text of a ``.docx``.

    Returns an :class:`~mesh_silos.extractors.base.ExtractionResult` with PII
    already redacted.
    """
    p = Path(path)
    xml = _read_body_xml(p)

    if _DOCTYPE_RE.search(xml):
        raise ExtractionError(
            f"refusing to parse {p.name}: {_BODY_PART} carries a DOCTYPE. Word "
            f"and LibreOffice never write one, and a DOCTYPE is how an XML parser "
            f"is made to expand entities until it exhausts memory. Re-export the "
            f"document from Word or LibreOffice."
        )

    try:
        # Safe to hand to expat: a DOCTYPE was refused above, so no entity can
        # be defined or expanded, and the body is already bounded by
        # MAX_XML_BYTES.
        root = ET.fromstring(xml)  # nosec B314
    except ET.ParseError as exc:
        raise ExtractionError(
            f"corrupt .docx ({p.name}): {_BODY_PART} is not well-formed XML ({exc}). "
            f"Re-export the document."
        ) from exc

    lines = [_paragraph_text(node) for node in root.iter(f"{_W}p")]
    text = "\n".join(line for line in (ln.strip() for ln in lines) if line)

    warnings = ["page count is not stored in the .docx format; reported as 0"]
    if not text:
        warnings.append(
            "no body text found - the document is empty, or holds only images "
            "(export it to PDF and use the local OCR path)"
        )

    return finalize(
        kind="docx",
        text=text,
        pages=0,
        warnings=warnings,
        source=p,
        redact_pii=redact_pii,
    )


__all__ = ["MAX_XML_BYTES", "extract", "is_available"]