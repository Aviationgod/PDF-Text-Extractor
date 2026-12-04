"""Run every keyword rule over one document's pages.

Matching happens in NORMALIZED space, then each hit is mapped back to an
offset in the page's original (cleaned but un-normalized) text, so a human can
find it in the PDF and read it in ``output/extracted/``. That mapping is the
whole reason ``normalize_for_index()`` exists.

Rules of the house:
  * exclusion rules (``!``) are checked FIRST: a page that matches one reports
    no hits from any other rule, and one warning names the rule that dropped
    it, so an excluded page is never removed silently;
  * one page, one keyword, at most ``max_hits_per_page`` hits (and the cap is
    noted in the warnings when it bites, so a truncated result is never silent);
  * a keyword that cannot be compiled is skipped with a warning -- a bad rule
    never ends a run;
  * no I/O, no cleaning, no normalization of the page again: the page text
    arrives ready from ``src/extract/text.py``.
"""

from __future__ import annotations

import re

from src.keywords.normalize import normalize_for_index
from src.match import scoring
from src.models import (
    MODE_ANY,
    MODE_FUZZY,
    MODE_PROXIMITY,
    MODE_SUBSTRING,
    Keyword,
    Match,
    PageText,
)


def match_pages(
    doc_id: str,
    pages: list[PageText],
    keywords: list[Keyword],
    settings,
    warnings: list[str] | None = None,
) -> list[Match]:
    """Return every hit in ``pages``, sorted by page, then position.

    Rules with ``exclude`` set remove pages instead of reporting hits: a page
    matching one gets a single warning naming that rule and no hits at all.
    ``settings`` supplies ``max_hits_per_page`` and ``context_chars``.
    ``doc_id`` is used only for the warnings; each page carries its own.
    """
    if warnings is None:
        warnings = []

    exclusions = [keyword for keyword in keywords if keyword.exclude]
    active = [keyword for keyword in keywords if not keyword.exclude]

    matches: list[Match] = []
    for page in pages:
        if not page.text:
            continue

        original = page.original or page.text
        normalized, index_map = normalize_for_index(original)
        if not normalized:
            continue

        if exclusions and _excluded(page, exclusions, normalized, warnings):
            continue

        for keyword in active:
            for start, end, score in _hits(
                page, keyword, normalized, settings, warnings
            ):
                found = _to_match(
                    keyword,
                    page,
                    index_map,
                    original,
                    start,
                    end,
                    score,
                    settings.context_chars,
                )
                if found is not None:
                    matches.append(found)

    matches.sort(key=lambda match: (match.page_no, match.offset, match.keyword))
    for number, match in enumerate(matches, start=1):
        match.occurrence_id = f"{doc_id}#{number}"
    return matches


def _excluded(
    page: PageText,
    exclusions: list[Keyword],
    normalized: str,
    warnings: list[str],
) -> bool:
    """True when an exclusion rule matches this page, with one warning said."""
    for keyword in exclusions:
        try:
            spans, _ = _spans(keyword, normalized, 1)
        except (re.error, ValueError) as exc:
            warnings.append(
                f"{page.doc_id}: keyword {keyword.raw!r} skipped: {exc}"
            )
            continue
        if spans:
            warnings.append(
                f"{page.doc_id} page {page.page_no}: excluded by {keyword.raw!r}"
            )
            return True
    return False


def _hits(
    page: PageText,
    keyword: Keyword,
    normalized: str,
    settings,
    warnings: list[str],
) -> list[tuple[int, int, float]]:
    """Hit spans for one keyword on one page, capped, in reading order."""
    limit = settings.max_hits_per_page
    try:
        spans, capped = _spans(keyword, normalized, limit)
    except (re.error, ValueError) as exc:
        warnings.append(
            f"{page.doc_id}: keyword {keyword.raw!r} skipped: {exc}"
        )
        return []

    if capped:
        warnings.append(
            f"{page.doc_id} page {page.page_no}: stopped after {limit} "
            f"hits for {keyword.raw!r}"
        )
    return spans


def _spans(
    keyword: Keyword,
    text: str,
    limit: int,
) -> tuple[list[tuple[int, int, float]], bool]:
    """Spans for one rule, as ``(spans, capped)``.

    ``any`` gives the union of its alternatives and ``proximity`` the pairs
    of its two terms, both already merged so overlapping alternatives (or
    overlapping pairs) are reported once.
    """
    if keyword.mode == MODE_FUZZY:
        return scoring.fuzzy_windows(
            text, keyword.normalized, keyword.threshold, limit
        ), False

    if keyword.mode == MODE_SUBSTRING:
        return scoring.substring_spans(text, keyword.normalized, limit)

    if keyword.mode == MODE_ANY:
        spans: list[tuple[int, int, float]] = []
        for part in keyword.alternatives:
            part_spans, _ = _spans(part, text, limit)
            spans.extend(part_spans)
        return scoring.merge(spans, limit)

    if keyword.mode == MODE_PROXIMITY:
        return scoring.proximity_spans(
            text, keyword.left, keyword.right, keyword.distance, limit
        )

    pattern = scoring.compile_rule(keyword)
    hits: list[tuple[int, int, float]] = []
    for found in pattern.finditer(text):
        if found.end() <= found.start():
            continue  # a pattern such as /x*/ can match nothing: not a hit
        if len(hits) >= limit:
            return hits, True
        hits.append((found.start(), found.end(), scoring.PERFECT))
    return hits, False


def _to_match(
    keyword: Keyword,
    page: PageText,
    index_map: list[int],
    original: str,
    start: int,
    end: int,
    score: float,
    context_chars: int,
) -> Match | None:
    """Map a normalized span back to the original text and build the hit."""
    if not 0 <= start < len(index_map) or not 0 <= end - 1 < len(index_map):
        return None  # cannot happen with a correct map; never a crash

    offset = index_map[start]
    last = min(index_map[end - 1] + 1, len(original))
    if last <= offset:
        return None

    return Match(
        keyword=keyword.raw,
        doc_id=page.doc_id,
        page_no=page.page_no,
        offset=offset,
        matched_form=original[offset:last],
        score=score,
        context=scoring.context_window(original, offset, last, context_chars),
        passage=scoring.passage_window(original, offset, last),
    )
