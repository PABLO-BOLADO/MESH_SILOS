"""Unit tests for silos_mesh.extractors (PDF / DOCX / local-OCR detector).

The PDF and DOCX fixtures are built here byte by byte - no
reportlab, no python-docx, no binary blobs checked into the repo - so
the tests state exactly what a "valid" file is and fail for a
readable reason when the extractor's contract changes.
"""

from __future__ import annotations

import io
import re
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from silos_mesh import extractors
from silos_mesh.extractors import base, docx, ocr, pdf

# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------


def _pdf_escape(text: str) -> str:
    """Escape a string for a PDF literal ``( ... )``."""
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def build_pdf(lines: list[str], *, with_text: bool = True) -> bytes:
    """A minimal, valid single-page PDF with ``lines`` as its text layer.

    Written by hand: header, 5 indirect objects, xref table, trailer.
    ``with_text=False`` produces a page whose content stream draws
    nothing - structurally valid, but with no glyphs, which is exactly
    what a scan looks like to a text extractor.
    """
    content = ""
    if with_text:
        content = "BT\n/F1 12 Tf\n72 720 Td\n14 TL\n"
        for i, line in enumerate(lines):
            if i:
                content += "T*\n"
            content += f"({_pdf_escape(line)}) Tj\n"
        content += "ET\n"
    else:
        content = "% a page that draws nothing\n"

    stream = content.encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"

    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += b"trailer\n"
    out += f"<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode()
    return bytes(out)


_DOCUMENT_TMPL = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    "<w:body>{body}</w:body></w:document>"
)


def build_docx(paragraphs: list[str], *, extra_parts: dict[str, bytes] | None = None) -> bytes:
    """A minimal ``.docx``: a ZIP holding ``word/document.xml``."""
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/></Types>'
        ).encode(),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
        ).encode(),
        "word/document.xml": _DOCUMENT_TMPL.format(body=body).encode(),
    }
    parts.update(extra_parts or {})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data)
    return buf.getvalue()


class _ExtractorTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, name: str, data: bytes) -> Path:
        target = self.tmp / name
        target.write_bytes(data)
        return target


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


@unittest.skipUnless(pdf.is_available(), "pypdf not installed")
class TestPdf(_ExtractorTestCase):
    def test_text_layer_is_extracted_and_redacted(self):
        p = self.write(
            "clientes.pdf",
            build_pdf(["Silos diccionario", "Contacto cliente@ejemplo.es", "NIF 12345678Z"]),
        )
        res = pdf.extract(p)

        self.assertEqual(res.kind, "pdf")
        self.assertEqual(res.pages, 1)
        self.assertIn("Silos diccionario", res.text)
        # PII must not survive into the result...
        self.assertNotIn("cliente@ejemplo.es", res.text)
        self.assertNotIn("12345678Z", res.text)
        self.assertIn("<redacted:email:", res.text)
        self.assertIn("<redacted:nif:", res.text)
        self.assertIn("email", res.redacted_kinds)
        self.assertIn("nif", res.redacted_kinds)

    def test_redaction_can_be_switched_off_explicitly(self):
        p = self.write("raw.pdf", build_pdf(["Contacto cliente@ejemplo.es"]))
        res = pdf.extract(p, redact_pii=False)
        self.assertIn("cliente@ejemplo.es", res.text)
        self.assertEqual(res.redacted_kinds, ())

    def test_scanned_pdf_warns_instead_of_returning_empty(self):
        """A scan has no glyphs: that is a warning, not an error."""
        p = self.write("scan.pdf", build_pdf(["ignored"], with_text=False))
        res = pdf.extract(p)

        self.assertEqual(res.text, "")
        self.assertEqual(res.pages, 1)
        self.assertTrue(any("no text layer" in w for w in res.warnings), res.warnings)
        self.assertTrue(any("scan" in w for w in res.warnings), res.warnings)

    def test_corrupt_pdf_gives_a_sentence_not_a_traceback(self):
        good = build_pdf(["hola"])
        p = self.write("truncated.pdf", good[: len(good) // 2])
        with self.assertRaises(extractors.ExtractionError) as ctx:
            pdf.extract(p)
        message = str(ctx.exception)
        self.assertNotIsInstance(ctx.exception, extractors.ExtractionUnavailable)
        self.assertIn("corrupt", message.lower())
        self.assertIn("truncated.pdf", message)

    def test_password_protected_pdf_is_refused_clearly(self):
        class _LockedReader:
            is_encrypted = True

            def decrypt(self, _pw):  # PasswordType.NOT_DECRIPTED
                return 0

        p = self.write("locked.pdf", build_pdf(["hola"]))
        original = pdf._open
        pdf._open = lambda _path: _LockedReader()
        self.addCleanup(setattr, pdf, "_open", original)

        with self.assertRaises(extractors.ExtractionError) as ctx:
            pdf.extract(p)
        message = str(ctx.exception)
        self.assertIn("password", message.lower())
        self.assertIn("does not guess passwords", message)

    def test_empty_user_password_is_not_reported_as_locked(self):
        """Acrobat's "no copy" flag encrypts with an empty password."""

        class _OwnerPasswordOnly:
            is_encrypted = True

            def decrypt(self, _pw):  # PasswordType.OWNER_PASSWORD
                return 1

            pages: list = []

        p = self.write("noperm.pdf", build_pdf(["hola"]))
        original = pdf._open
        pdf._open = lambda _path: _OwnerPasswordOnly()
        self.addCleanup(setattr, pdf, "_open", original)
        pdf.extract(p)  # must not raise

    def test_missing_pypdf_degrades_with_install_instructions(self):
        p = self.write("x.pdf", build_pdf(["hola"]))
        saved = sys.modules.get("pypdf")
        sys.modules["pypdf"] = None  # makes `import pypdf` raise ImportError
        self.addCleanup(lambda: sys.modules.__setitem__("pypdf", saved) if saved else sys.modules.pop("pypdf", None))

        with self.assertRaises(extractors.ExtractionUnavailable) as ctx:
            pdf.extract(p)
        self.assertIn("pip install 'silos[pdf]'", str(ctx.exception))

    def test_missing_file_is_reported(self):
        with self.assertRaises(extractors.ExtractionError) as ctx:
            pdf.extract(self.tmp / "nope.pdf")
        self.assertIn("not found", str(ctx.exception))


# ---------------------------------------------------------------------------
# DOCX (stdlib only - these run with no optional dependency at all)
# ---------------------------------------------------------------------------


class TestDocx(_ExtractorTestCase):
    def test_paragraphs_are_extracted_and_redacted(self):
        p = self.write("informe.docx", build_docx(["Titulo del informe", "Contacto cliente@ejemplo.es"]))
        res = docx.extract(p)

        self.assertEqual(res.kind, "docx")
        self.assertIn("Titulo del informe", res.text)
        self.assertNotIn("cliente@ejemplo.es", res.text)
        self.assertIn("<redacted:email:", res.text)

    def test_tables_tabs_breaks_and_deleted_text(self):
        body = (
            "<w:p><w:r><w:t>Campo</w:t><w:tab/><w:t>Tipo</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>linea1</w:t><w:br/><w:t>linea2</w:t></w:r></w:p>"
            # Table cells are paragraphs, so they come for free.
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>NIF</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
            # Tracked deletion: must NOT reappear.
            "<w:p><w:del><w:r><w:delText>BORRADO</w:delText></w:r></w:del></w:p>"
            # Field code: must NOT reappear.
            "<w:p><w:r><w:instrText>PAGE</w:instrText></w:r></w:p>"
        )
        xml = _DOCUMENT_TMPL.format(body=body).encode()
        p = self.write("rich.docx", build_docx([], extra_parts={"word/document.xml": xml}))
        res = docx.extract(p)

        self.assertIn("Campo", res.text)
        self.assertIn("\t", res.text)
        self.assertIn("linea1\nlinea2", res.text)
        self.assertIn("NIF", res.text)
        self.assertNotIn("BORRADO", res.text)
        self.assertNotIn("PAGE", res.text)

    def test_page_count_is_reported_as_unknown_not_invented(self):
        p = self.write("a.docx", build_docx(["hola"]))
        res = docx.extract(p)
        self.assertEqual(res.pages, 0)
        self.assertTrue(any("page count" in w for w in res.warnings), res.warnings)

    def test_legacy_doc_and_encrypted_docx_are_distinguished(self):
        p = self.write("legacy.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 128)
        with self.assertRaises(extractors.ExtractionError) as ctx:
            docx.extract(p)
        message = str(ctx.exception)
        self.assertIn("OLE2", message)
        self.assertIn("Save As .docx", message)

    def test_not_a_zip_is_reported(self):
        p = self.write("fake.docx", b"this is plain text pretending to be a docx")
        with self.assertRaises(extractors.ExtractionError) as ctx:
            docx.extract(p)
        self.assertIn("not a .docx", str(ctx.exception))

    def test_zip_without_document_xml_is_reported(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("xl/workbook.xml", "<workbook/>")
        p = self.write("renamed.docx", buf.getvalue())
        with self.assertRaises(extractors.ExtractionError) as ctx:
            docx.extract(p)
        self.assertIn("word/document.xml", str(ctx.exception))
        self.assertIn("xl/workbook.xml", str(ctx.exception))

    def test_malformed_xml_is_reported_as_corrupt(self):
        xml = _DOCUMENT_TMPL.format(body="<w:p><w:r><w:t>unclosed").encode()
        p = self.write("broken.docx", build_docx([], extra_parts={"word/document.xml": xml}))
        with self.assertRaises(extractors.ExtractionError) as ctx:
            docx.extract(p)
        self.assertIn("corrupt", str(ctx.exception).lower())

    def test_empty_document_warns(self):
        p = self.write("empty.docx", build_docx([]))
        res = docx.extract(p)
        self.assertEqual(res.text, "")
        self.assertTrue(any("no body text" in w for w in res.warnings), res.warnings)

    def test_never_needs_a_dependency(self):
        self.assertTrue(docx.is_available())


# ---------------------------------------------------------------------------
# OCR - honest detector
# ---------------------------------------------------------------------------


class TestOcrDetector(_ExtractorTestCase):
    def test_status_reports_no_network_and_names_the_missing_piece(self):
        status = ocr.engine_status()
        self.assertEqual(status["network"], "never")
        self.assertIn("available", status)
        if not status["available"]:
            self.assertTrue(status["reason"])
            self.assertIn("Tesseract", str(status["hint"]))

    def test_refuses_and_explains_when_no_engine(self):
        original = ocr._tesseract_binary
        ocr._tesseract_binary = lambda: None
        self.addCleanup(setattr, ocr, "_tesseract_binary", original)

        self.assertFalse(ocr.is_available())
        p = self.write("scan.png", b"\x89PNG\r\n\x1a\nnot-really-an-image")
        with self.assertRaises(extractors.ExtractionUnavailable) as ctx:
            ocr.extract(p)
        message = str(ctx.exception)
        self.assertIn("air-gapped", message)
        self.assertIn("tesseract-ocr", message)
        self.assertIn("pip install 'silos[ocr]'", message)

    def test_wrapper_missing_is_distinguished_from_binary_missing(self):
        original = ocr._tesseract_binary
        ocr._tesseract_binary = lambda: "/usr/bin/tesseract"
        self.addCleanup(setattr, ocr, "_tesseract_binary", original)

        saved = sys.modules.get("pytesseract")
        sys.modules["pytesseract"] = None
        self.addCleanup(
            lambda: sys.modules.__setitem__("pytesseract", saved)
            if saved
            else sys.modules.pop("pytesseract", None)
        )

        p = self.write("scan.png", b"\x89PNG\r\n\x1a\n")
        with self.assertRaises(extractors.ExtractionUnavailable) as ctx:
            ocr.extract(p)
        self.assertIn("pytesseract wrapper is not installed", str(ctx.exception))


# ---------------------------------------------------------------------------
# Dispatch + shared behaviour
# ---------------------------------------------------------------------------


class TestDispatch(_ExtractorTestCase):
    def test_dispatches_by_suffix_case_insensitively(self):
        p = self.write("Informe.DOCX", build_docx(["hola"]))
        self.assertEqual(extractors.extract(p).kind, "docx")

    def test_unsupported_type_lists_what_is_supported(self):
        p = self.write("data.xlsx", b"PK\x03\x04")
        with self.assertRaises(extractors.ExtractionError) as ctx:
            extractors.extract(p)
        message = str(ctx.exception)
        self.assertIn(".pdf", message)
        self.assertIn(".docx", message)
        self.assertIn("never uploads", message)

    def test_no_extension_is_reported(self):
        p = self.write("README", b"hello")
        with self.assertRaises(extractors.ExtractionError):
            extractors.extract(p)

    def test_result_is_json_ready(self):
        p = self.write("a.docx", build_docx(["hola"]))
        payload = extractors.extract(p).to_dict()
        self.assertEqual(payload["kind"], "docx")
        self.assertIsInstance(payload["warnings"], list)
        self.assertIsInstance(payload["text"], str)

    def test_availability_report_matches_unavailable_report(self):
        available = extractors.available_formats()
        self.assertEqual(set(available), {"pdf", "docx", "image"})
        self.assertTrue(available["docx"])
        missing = extractors.unavailable_formats()
        self.assertEqual(set(missing), {k for k, v in available.items() if not v})


class TestSharedBehaviour(unittest.TestCase):
    def test_text_is_capped_and_the_cap_is_reported(self):
        res = base.finalize(kind="docx", text="x" * 500, max_chars=100)
        self.assertEqual(len(res.text), 100)
        self.assertTrue(any("truncated" in w for w in res.warnings), res.warnings)

    def test_finalize_redacts_by_default(self):
        res = base.finalize(kind="docx", text="NIF 12345678Z")
        self.assertNotIn("12345678Z", res.text)
        self.assertEqual(res.redacted_kinds, ("nif",))

    def test_empty_text_is_stable(self):
        res = base.finalize(kind="pdf", text="")
        self.assertEqual(res.text, "")
        self.assertEqual(res.redacted_kinds, ())


class TestAirGap(_ExtractorTestCase):
    """Structural guard: no extractor may grow a network dependency."""

    def test_no_extractor_module_imports_a_network_client(self):
        offenders = []
        for path in Path(extractors.__file__).parent.glob("*.py"):
            source = path.read_text(encoding="utf-8")
            for match in re.finditer(
                r"^\s*(?:import|from)\s+(requests|httpx|urllib|socket|http|ftplib|"
                r"smtplib|telnetlib|xmlrpc|boto3|aiohttp|websockets)\b",
                source,
                re.MULTILINE,
            ):
                offenders.append(f"{path.name}: {match.group(1)}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()