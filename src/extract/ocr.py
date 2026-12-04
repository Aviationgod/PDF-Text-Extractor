"""OCR for pages that are pictures of text -- optional, and skippable.

PyMuPDF reads the native text layer; this module is the fallback for pages
that have none (scans, photos of pages). Everything it needs is OPTIONAL and
deliberately not in ``requirements.txt`` yet, so a missing OCR stack can never
stop a run: every call raises ``OcrUnavailable`` with the exact fix, and
``src/extract/text.py`` records a warning and keeps the native text.

To turn it on, install into the project venv (never globally):

    python -m pip install pytesseract pdf2image pillow

and put the tesseract binary and poppler on PATH. Then set
``extract.ocr_enabled: true`` in ``config/settings.yaml``.
"""

from __future__ import annotations

import io
from pathlib import Path

# Rasterization resolution. 300 dpi is the usual minimum for OCR accuracy;
# higher costs time and memory for no reliable gain.
DPI = 300

_INSTALL_HINT = (
    "OCR needs the optional packages (python -m pip install pytesseract "
    "pdf2image pillow), the tesseract binary and poppler on PATH"
)


class OcrUnavailable(RuntimeError):
    """OCR was asked for but the optional stack is missing or broken."""


def ocr_ready() -> tuple[bool, str]:
    """Return ``(True, "")`` when OCR can run, else ``(False, reason)``.

    Checks the three packages and that the tesseract binary actually runs, so
    the CLI can say up front whether turning OCR on will do anything.
    """
    try:
        import pytesseract
    except ImportError:
        return False, "pytesseract is not installed"
    try:
        from PIL import Image  # noqa: F401
    except ImportError:
        return False, "pillow is not installed"
    try:
        import pdf2image  # noqa: F401
    except ImportError:
        return False, "pdf2image is not installed"

    try:
        pytesseract.get_tesseract_version()
    except Exception as exc:  # binary missing, or not runnable
        return False, f"the tesseract binary is not runnable ({exc})"

    return True, ""


def ocr_page(page, language: str = "eng") -> str:
    """OCR one PyMuPDF page by rendering it to a PNG and reading the pixels."""
    try:
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        raise OcrUnavailable(_INSTALL_HINT) from exc

    try:
        pixmap = page.get_pixmap(dpi=DPI)
        image = Image.open(io.BytesIO(pixmap.tobytes("png")))
        return pytesseract.image_to_string(image, lang=language) or ""
    except OcrUnavailable:
        raise
    except Exception as exc:
        raise OcrUnavailable(f"OCR failed on this page ({exc}); is {language} installed?") from exc


def ocr_pages(
    path: str | Path,
    page_numbers: list[int],
    language: str = "eng",
    warnings: list[str] | None = None,
) -> dict[int, str]:
    """OCR the given 1-based pages of ``path``, returning ``{page_no: text}``.

    Raises ``OcrUnavailable`` when the stack is missing at all (nothing is
    OCR'd); a page that fails on its own is left out of the result and noted
    in ``warnings``, so the other pages are still read.
    """
    ready, reason = ocr_ready()
    if not ready:
        raise OcrUnavailable(f"{reason}; {_INSTALL_HINT}")

    import pymupdf

    texts: dict[int, str] = {}
    document = pymupdf.open(str(path))
    try:
        for page_no in sorted(set(page_numbers)):
            if not 1 <= page_no <= document.page_count:
                continue
            try:
                texts[page_no] = ocr_page(document[page_no - 1], language)
            except OcrUnavailable as exc:
                if warnings is not None:
                    warnings.append(f"page {page_no}: OCR failed ({exc})")
    finally:
        document.close()
    return texts
