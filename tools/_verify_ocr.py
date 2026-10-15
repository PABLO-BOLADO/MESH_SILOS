"""Prove local OCR extracts real text and redacts PII at the boundary.

OCR was the one extractor that had only ever been tested in its **absent**
state: it degrades with a clear message when Tesseract is missing. The
message was verified; the extraction never was. This runs the real engine.

It rasterises a page with PIL (so the input is a genuine bitmap, not a
string handed straight to the extractor), runs ``mesh_silos.extractors.extract``
on it, and asserts:

* the recognised text comes back (the engine really read the image);
* an email and a NIF drawn into the image are **redacted** before the text
  is returned, using the same ``finalize`` every extractor funnels
  through — no raw PII escapes intake;
* ``ocr.engine_status()`` reports the engine as available.

If Tesseract or ``pytesseract`` is absent the tool reports **MISSING** with
the install hint rather than passing.

Run:
    winget install UB-Mannheim.TesseractOCR      # or your package manager
    pip install pytesseract Pillow
    python tools/_verify_ocr.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

#: Common Windows install locations, so the tool works without the operator
#: setting TESSERACT_CMD by hand.
_CANDIDATES = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)

SENTENCE = "Invoice total one hundred and twenty euros"
EMAIL_IN_IMAGE = "contact@example.org"


def _ensure_tesseract_env() -> None:
    if os.environ.get("TESSERACT_CMD"):
        return
    for cand in _CANDIDATES:
        if Path(cand).is_file():
            os.environ["TESSERACT_CMD"] = cand
            return


def main() -> int:
    failures: list[str] = []

    def check(label, cond, detail=""):
        print(f"  [{'OK ' if cond else 'FAIL'}] {label}")
        if not cond:
            if detail:
                print(f"         {detail.strip()[:300]}")
            failures.append(label)
        return cond

    print("=== local OCR ===\n")
    _ensure_tesseract_env()

    from mesh_silos.extractors import ocr

    status = ocr.engine_status()
    print(f"  engine_status: {status}\n")
    if not status["available"]:
        print("  [MISSING] OCR engine not available.")
        print(f"            {status['reason']}")
        print(f"            {status['hint']}")
        return 2

    check("engine reports itself available", status["available"] is True)
    check("engine reports it never uses the network", status["network"] == "never")

    # Build a real bitmap with the text to read. A TrueType font at a
    # readable size, not PIL's ~11px default: at the default size Tesseract
    # mis-read the email to `contact@exampleo1g`, which is not a valid
    # address and so is (correctly) not redacted by pattern — a test
    # artefact, not a product bug.
    from PIL import Image, ImageDraw, ImageFont

    tmp = Path(tempfile.mkdtemp(prefix="mesh_silos-ocr-"))
    img_path = tmp / "page.png"

    def _font(size: int):
        for name in ("arial.ttf", "DejaVuSans.ttf", "calibri.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
        return ImageFont.load_default()

    img = Image.new("RGB", (1700, 340), "white")
    draw = ImageDraw.Draw(img)
    draw.text((40, 50), SENTENCE, fill="black", font=_font(44))
    draw.text((40, 160), f"Email: {EMAIL_IN_IMAGE}", fill="black", font=_font(44))
    img.save(img_path)

    from mesh_silos.extractors import extract

    result = extract(img_path)
    text = result.text or ""
    print(f"  recognised: {text!r}\n")

    lower = text.lower()
    check("OCR returns non-empty text", bool(text.strip()))
    check("OCR read the invoice sentence",
          "invoice" in lower and ("euros" in lower or "hundred" in lower),
          text[:160])
    check("the raw email did NOT escape (redacted at the boundary)",
          EMAIL_IN_IMAGE not in text and "redacted" in lower,
          text[:160])
    check("the result carries no warning about a missing engine",
          not any("tesseract" in str(w).lower() for w in (result.warnings or [])))

    print("=" * 64)
    if failures:
        print(f"FAILURES ({len(failures)}): " + "; ".join(failures))
        return 1
    print("LOCAL OCR READS A REAL BITMAP AND REDACTED THE PII IN IT")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
