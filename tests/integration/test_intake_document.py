"""``POST /api/intake/document`` — the analyst uploads a local document
and MESH_SILOS persists only the redacted text.

What these tests hold (and what they deliberately do *not* claim):

* The endpoint refuses a path-shaped filename at the model layer, and
  the on-disk name is content-addressed, so traversal is unreachable.
* Raw bytes are deleted on every path, including the error paths.
* The persisted artefact contains pseudonyms, never the original PII.
* A format whose backend is missing answers 501 with an install hint
  rather than a fake success.

What is NOT claimed: no PDF was read from a real PDF reader here. The
DOCX case is a genuine OOXML zip (stdlib ``zipfile``) which the real
extractor opens; the PDF case only exercises the unavailable-backend
branch, and is labelled as such.
"""

from __future__ import annotations

import base64
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("MESH_ALLOW_NETWORK", "1")
os.environ.setdefault("MESH_API_SECRET", "dev-secret")
os.environ.setdefault("MESH_CSRF_DISABLE", "1")

from fastapi.testclient import TestClient

import mesh_silos.backend.app as app_module
import mesh_silos.connectors  # noqa: F401 - registers connector schemes
from mesh_silos.backend.app import app as fastapi_app
from mesh_silos.backend.auth import ROLE_MATRIX


def _live_user_store():
    """Resolve the store lazily.

    Another test module may ``importlib.reload`` ``mesh_silos.backend.app``, which
    rebinds the module-level store; grabbing it at import time would
    seed a stale one and every token request would fail.
    """
    return app_module._user_store


def _make_docx(paragraphs: list[str]) -> bytes:
    """A real, minimal OOXML .docx — ``word/document.xml`` + content types."""
    import io

    body = "".join(
        f"<w:p><w:r><w:t xml:space=\"preserve\">{p}</w:t></w:r></w:p>" for p in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
        'officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("word/document.xml", document)
    return buf.getvalue()


class TestIntakeDocument(unittest.TestCase):
    client: TestClient
    intake_dir: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(fastapi_app)
        store = _live_user_store()
        existing = {u["username"] for u in store.list_users()}
        if "alice" not in existing:
            store.create_user("alice", "alice-passphrase-1", "engineer")
        if "bob" not in existing:
            store.create_user("bob", "bob-passphrase-1", "reviewer")

        # The endpoint resolves _INTAKE_DIR once at import time, so the
        # redirection has to happen on the module attribute, not the env.
        cls.intake_dir = Path(tempfile.mkdtemp(prefix="mesh_silos_intake_"))
        cls._orig_intake_dir = app_module._INTAKE_DIR
        app_module._INTAKE_DIR = cls.intake_dir

    @classmethod
    def tearDownClass(cls) -> None:
        app_module._INTAKE_DIR = cls._orig_intake_dir

    def _token(self, user: str, pw: str) -> str:
        r = self.client.post("/api/auth/token", json={"username": user, "password": pw})
        self.assertEqual(r.status_code, 200, msg=r.text)
        return r.json()["access_token"]

    def _post(self, token: str, filename: str, payload: bytes, **kw):
        return self.client.post(
            "/api/intake/document",
            json={"filename": filename, "content_base64": base64.b64encode(payload).decode()},
            headers={"Authorization": f"Bearer {token}"},
            **kw,
        )

    # -- happy path -------------------------------------------------------

    def test_docx_is_extracted_and_persisted(self):
        token = self._token("alice", "alice-passphrase-1")
        raw = _make_docx(["Cliente: Ada Lovelace", "Segmento: Enterprise"])
        r = self._post(token, "clientes.docx", raw)
        self.assertEqual(r.status_code, 200, msg=r.text)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertIn("Ada Lovelace", body["text"])
        self.assertEqual(body["kind"], "docx")
        stored = Path(body["path"])
        self.assertTrue(stored.is_file(), msg=f"{stored} was not written")
        self.assertIn("Ada Lovelace", stored.read_text(encoding="utf-8"))

    def test_pii_is_redacted_on_disk_and_in_response(self):
        token = self._token("alice", "alice-passphrase-1")
        raw = _make_docx(["Contacto: ana.garcia@example-bank.es", "NIF: 12345678Z"])
        r = self._post(token, "contacto.docx", raw)
        self.assertEqual(r.status_code, 200, msg=r.text)
        body = r.json()
        payload = body["text"] + Path(body["path"]).read_text(encoding="utf-8")
        self.assertNotIn("ana.garcia@example-bank.es", payload)
        self.assertNotIn("12345678Z", payload)
        self.assertIn("<redacted:", payload)
        self.assertTrue(body["redacted_kinds"], msg="expected the response to name what it masked")

    def test_raw_bytes_are_not_left_on_disk(self):
        token = self._token("alice", "alice-passphrase-1")
        raw = _make_docx(["Secret: 4111111111111111"])
        r = self._post(token, "card.docx", raw)
        self.assertEqual(r.status_code, 200, msg=r.text)
        scratch = self.intake_dir / "_scratch"
        leftovers = list(scratch.glob("*")) if scratch.is_dir() else []
        self.assertEqual(leftovers, [], msg=f"scratch files survived: {leftovers}")
        # And the raw bytes appear nowhere under the intake tree.
        for p in self.intake_dir.rglob("*"):
            if p.is_file():
                self.assertNotIn(b"4111111111111111", p.read_bytes(), msg=f"raw PII survived in {p}")

    def test_document_is_audited(self):
        token = self._token("alice", "alice-passphrase-1")
        r = self._post(token, "audito.docx", _make_docx(["Audit me"]))
        self.assertEqual(r.status_code, 200, msg=r.text)
        doc_id = r.json()["document_id"]
        audit = self.client.get("/api/audit", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(audit.status_code, 200, msg=audit.text)
        events = audit.json()["items"]
        hits = [e for e in events if e.get("kind") == "intake.document"]
        self.assertTrue(hits, msg="intake.document never reached the audit log")
        payload = hits[-1].get("payload", {})
        self.assertEqual(payload.get("document_id"), doc_id)
        self.assertEqual(payload.get("author"), "alice")
        # The audit records a digest of the source, never the source.
        self.assertIn("source_sha256", payload)
        self.assertNotIn("Audit me", json_dumps(payload))

    # -- rejection paths --------------------------------------------------

    def test_unsupported_suffix_rejected(self):
        token = self._token("alice", "alice-passphrase-1")
        r = self._post(token, "malware.exe", b"MZ\x90\x00")
        self.assertEqual(r.status_code, 415, msg=r.text)
        self.assertIn("unsupported document type", r.json()["detail"])

    def test_path_shaped_filename_rejected(self):
        token = self._token("alice", "alice-passphrase-1")
        raw = _make_docx(["x"])
        for evil in ("../../etc/passwd.docx", "..\\..\\windows\\x.docx", "a/b.docx"):
            r = self._post(token, evil, raw)
            self.assertEqual(r.status_code, 422, msg=f"{evil} -> {r.status_code} {r.text}")

    def test_traversal_filename_cannot_escape_intake_dir(self):
        """Even with the validator hypothetically bypassed, storage is content-addressed."""
        from mesh_silos.backend.app import _document_id

        name = _document_id("../../etc/passwd.docx", b"payload")
        self.assertNotIn("/", name)
        self.assertNotIn("\\", name)
        self.assertNotIn("..", name)
        self.assertTrue(name.endswith(".docx"))

    def test_invalid_base64_rejected(self):
        token = self._token("alice", "alice-passphrase-1")
        r = self.client.post(
            "/api/intake/document",
            json={"filename": "x.docx", "content_base64": "!!!not base64!!!"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 400, msg=r.text)

    def test_corrupt_docx_is_422_not_a_fake_success(self):
        token = self._token("alice", "alice-passphrase-1")
        r = self._post(token, "broken.docx", b"this is not a zip file at all")
        self.assertEqual(r.status_code, 422, msg=r.text)
        self.assertIn("could not extract", r.json()["detail"])
        scratch = self.intake_dir / "_scratch"
        self.assertEqual(list(scratch.glob("*")) if scratch.is_dir() else [], [])

    def test_missing_backend_is_501_with_hint(self):
        """A PDF on a machine without pypdf must say so, not return empty text."""
        import mesh_silos.extractors.pdf as pdf_mod

        if pdf_mod.is_available():
            self.skipTest("pypdf is installed here, so the unavailable branch is unreachable")
        token = self._token("alice", "alice-passphrase-1")
        r = self._post(token, "scan.pdf", b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        self.assertEqual(r.status_code, 501, msg=r.text)
        self.assertIn("extractor unavailable", r.json()["detail"])

    # -- authorisation ----------------------------------------------------

    def test_role_matrix_covers_the_new_endpoints(self):
        self.assertIn("POST /intake/document", ROLE_MATRIX)
        self.assertIn("GET /intake/capabilities", ROLE_MATRIX)

    def test_reviewer_cannot_upload(self):
        """Uploading evidence is a steward/engineer act, not a grader's."""
        token = self._token("bob", "bob-passphrase-1")
        r = self._post(token, "x.docx", _make_docx(["x"]))
        self.assertEqual(r.status_code, 403, msg=r.text)

    def test_unauthenticated_rejected(self):
        r = self.client.post(
            "/api/intake/document",
            json={"filename": "x.docx", "content_base64": "eA=="},
        )
        self.assertIn(r.status_code, (401, 403), msg=r.text)

    # -- capabilities -----------------------------------------------------

    def test_capabilities_reports_availability(self):
        token = self._token("alice", "alice-passphrase-1")
        r = self.client.get("/api/intake/capabilities", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r.status_code, 200, msg=r.text)
        body = r.json()
        self.assertIn("docx", body["available"])
        self.assertTrue(body["available"]["docx"], msg="DOCX needs no backend and must always be available")
        # Every unavailable format must carry a reason the operator can act on.
        for fmt, reason in body["unavailable"].items():
            self.assertTrue(reason.strip(), msg=f"{fmt} unavailable without a reason")


def json_dumps(obj) -> str:
    import json

    return json.dumps(obj, default=str)


if __name__ == "__main__":
    unittest.main()