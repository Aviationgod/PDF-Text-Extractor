"""Turn one loaded PDF's raw pages into ``PageText`` objects ready to match.

This is the only place where the whole document is judged at once, so it is
where header/footer detection, cleaning, normalizing and the OCR decision for
each page happen, in that order:

  1. ``detect_boilerplate`` over every raw page (needs all pages together),
  2. ``clean_page`` per page, counting what was dropped for the warnings,
  3. ``normalize`` per page -- the SAME function the keywords go through,
  4. routing: a page with no native text (a scan) or fewer than
     ``min_native_chars`` goes to ``src/extract/ocr.py`` when OCR is enabled;
     otherwise the native text is kept and one warning explains why.

A page that has no text at all ends up ``SOURCE_EMPTY`` with
``char_count == 0`` when OCR is off or OCR finds nothing. A page with *some*
native text below ``min_native_chars`` keeps that text (a title page is still
content) rather than being thrown away; only the OCR attempt may replace it.
"""

from __future__ import annotations

from collections import Counter

from src.config import Settings
from src.extract import ocr
from src.extract.cleaner import clean_page, detect_boilerplate
from src.keywords.normalize import normalize
from src.models import (
    SOURCE_EMPTY,
    SOURCE_NATIVE,
    SOURCE_OCR,
    LoadedPdf,
    PageText,
)


def extract_pages(
    loaded: LoadedPdf,
    settings: Settings,
    warnings: list[str] | None = None,
) -> list[PageText]:
    """Clean, normalize and route every page of one loaded PDF.

    Appends to ``warnings`` (when given): what boilerplate was dropped, why
    pages without native text were left alone, and why OCR failed. A failed
    document returns an empty list -- its ``error`` is already on ``loaded``.
    """
    if warnings is None:
        warnings = []
    if loaded.error or not loaded.pages:
        return []

    boilerplate = detect_boilerplate(
        loaded.pages,
        settings.boilerplate_edge_lines,
        settings.boilerplate_min_page_ratio,
    )
    removed: Counter[str] = Counter()
    cleaned = [
        clean_page(page, boilerplate, settings.aggressive_rejoin, removed)
        for page in loaded.pages
    ]
    warnings.extend(boilerplate.record(removed))

    pages: list[PageText] = []
    scanned: list[int] = []

    for page_no, raw in enumerate(cleaned, start=1):
        text = normalize(raw)
        # An empty page is the *typical* scan (no text layer at all), so it
        # must be routed to OCR too -- not skipped because it is empty.
        if len(text) < settings.min_native_chars:
            scanned.append(page_no)
        pages.append(
            PageText(
                doc_id=loaded.doc_id,
                page_no=page_no,
                text=text,
                char_count=len(text),
                source=SOURCE_NATIVE if text else SOURCE_EMPTY,
                original=raw,
            )
        )

    if scanned:
        _route_ocr(loaded, pages, scanned, settings, warnings)
    return pages


def _route_ocr(
    loaded: LoadedPdf,
    pages: list[PageText],
    scanned: list[int],
    settings: Settings,
    warnings: list[str],
) -> None:
    """Try OCR on the pages that had almost no native text, in place."""
    where = ", ".join(str(number) for number in scanned)

    if not settings.ocr_enabled:
        warnings.append(
            f"{loaded.doc_id}: page(s) {where} have fewer than "
            f"{settings.min_native_chars} characters of native text; OCR is "
            "disabled (set extract.ocr_enabled to try it)"
        )
        return

    try:
        ocr_text = ocr.ocr_pages(loaded.path, scanned, settings.ocr_language, warnings)
    except ocr.OcrUnavailable as exc:
        warnings.append(f"{loaded.doc_id}: OCR skipped for page(s) {where}: {exc}")
        return

    for page_no, page_text in ocr_text.items():
        if not page_text:
            continue
        text = normalize(page_text)
        if len(text) <= pages[page_no - 1].char_count:
            continue  # OCR gained nothing over the native text: keep the native one
        index = page_no - 1
        pages[index].text = text
        pages[index].char_count = len(text)
        pages[index].source = SOURCE_OCR
        pages[index].original = page_text


def page_char_counts(pages: list[PageText]) -> list[int]:
    """Per-page character counts, for ``DocResult.page_char_counts``."""
    return [page.char_count for page in pages]
