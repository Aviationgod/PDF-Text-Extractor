"""Build a matcher for one keyword rule, and score what it finds.

Everything here works on NORMALIZED text (see ``src/keywords/normalize.py``).
That is safe because the page text and the keywords go through the same
``normalize()``: a pattern built from a normalized keyword matches normalized
page text exactly when the PDF shows it.

The three regex modes get a real pattern; the fuzzy mode has no literal form
to search for, so it is scored over word windows instead. ``substring_spans``
serves ``%word``, ``term_spans`` and ``proximity_spans`` serve ``a ~N b``,
and ``merge`` joins the spans a ``a | b`` rule produced.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from src.models import MODE_EXACT, MODE_PHRASE, MODE_REGEX, Keyword

# A hit from an exact, phrase or regex rule is an exact hit.
PERFECT = 100.0

# Word tokens, used to cut a page into fuzzy candidate windows.
_WORD = re.compile(r"\w+")


def _edge(needle: str, at_start: bool) -> str:
    """Word-boundary lookaround for one end of a pattern.

    ``"act"`` must not match ``"contact"``. Lookarounds are used instead of
    ``\\b`` because ``\\b`` silently does nothing when the keyword starts or
    ends with a non-word character (``"e.g."``, ``"(a)"``).
    """
    return r"(?<!\w)" if at_start else r"(?!\w)"


def word_pattern(word: str) -> re.Pattern[str]:
    """Whole-word pattern for an exact keyword."""
    return re.compile(
        _edge(word, True) + re.escape(word) + _edge(word, False)
    )


def phrase_pattern(phrase: str) -> re.Pattern[str]:
    """The words in this order, any whitespace between them, on word edges."""
    parts = [re.escape(part) for part in phrase.split()]
    if not parts:
        raise ValueError("empty phrase")
    body = r"\s+".join(parts)
    return re.compile(_edge(phrase, True) + body + _edge(phrase, False))


def compile_rule(keyword: Keyword) -> re.Pattern[str]:
    """Compile the pattern for an exact, phrase or regex keyword."""
    if keyword.mode == MODE_REGEX:
        return re.compile(keyword.normalized)
    if keyword.mode == MODE_PHRASE:
        return phrase_pattern(keyword.normalized)
    if keyword.mode == MODE_EXACT:
        return word_pattern(keyword.normalized)
    raise ValueError(f"cannot compile a {keyword.mode!r} keyword as a pattern")


def context_window(text: str, start: int, end: int, chars: int) -> str:
    """A one-line window of ``text`` around ``[start, end)``."""
    if chars <= 0:
        return " ".join(text[start:end].split())
    left = max(0, start - chars)
    right = min(len(text), end + chars)
    return " ".join(text[left:right].split())


# End of a sentence, or a blank line between blocks of text.
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+|\n\s*\n")


def passage_window(
    text: str,
    start: int,
    end: int,
    sentences: int = 2,
    max_chars: int = 450,
) -> str:
    """The sentence holding ``[start, end)`` plus ``sentences`` on each side.

    The hit is wrapped in ``[[ ]]`` so it can be told apart from other
    occurrences of the same word nearby. Each side is limited to ``max_chars``
    because text pulled from a PDF (lists, tables) may have no punctuation.
    """
    begin = max(0, start - max_chars)
    before = text[begin:start]
    cuts = [found.end() for found in _SENTENCE_END.finditer(before)]
    if len(cuts) > sentences:
        before = before[cuts[-(sentences + 1)]:]
    elif begin and " " in before:
        before = before[before.find(" ") + 1:]  # do not begin mid-word

    after = text[end:end + max_chars]
    cuts = [found.end() for found in _SENTENCE_END.finditer(after)]
    if len(cuts) > sentences:
        after = after[:cuts[sentences]]
    elif end + max_chars < len(text) and " " in after:
        after = after[:after.rfind(" ")]  # do not stop mid-word

    return " ".join(f"{before}[[{text[start:end]}]]{after}".split())


def fuzzy_windows(
    haystack: str,
    needle: str,
    threshold: float,
    limit: int,
) -> list[tuple[int, int, float]]:
    """Best fuzzy hits in ``haystack`` as ``(start, end, score)`` windows.

    A fuzzy rule ("~word") has no literal form, so the page is split into
    word windows and each window is scored with rapidfuzz. A one-word needle
    is scored against single words; a phrase is scored against windows of the
    same word count and one extra word, because a real page may carry one
    more word than the phrase the user typed.

    Overlapping windows are resolved in favour of the higher score, and only
    the best ``limit`` are kept, so "~hydrogen" cannot report the same words
    twice from two window sizes.
    """
    needle_words = needle.split()
    if not needle_words or not haystack:
        return []

    spans = [(match.start(), match.end()) for match in _WORD.finditer(haystack)]
    if not spans:
        return []

    if len(needle_words) == 1:
        sizes = (1,)
    else:
        sizes = (len(needle_words), len(needle_words) + 1)

    scored: list[tuple[int, int, float]] = []
    for size in sizes:
        for index in range(0, len(spans) - size + 1):
            start = spans[index][0]
            end = spans[index + size - 1][1]
            score = float(fuzz.partial_ratio(needle, haystack[start:end]))
            if score >= threshold:
                scored.append((start, end, score))

    if not scored:
        return []

    scored.sort(key=lambda hit: (-hit[2], hit[0]))
    kept: list[tuple[int, int, float]] = []
    for hit in scored:
        if len(kept) >= limit:
            break
        if any(hit[0] < other[1] and other[0] < hit[1] for other in kept):
            continue  # overlaps something already kept
        kept.append(hit)

    kept.sort(key=lambda hit: hit[0])
    return kept


def merge(
    spans: list[tuple[int, int, float]],
    limit: int,
) -> tuple[list[tuple[int, int, float]], bool]:
    """Collapse overlapping spans (keeping the widest), sort, and cap.

    An ``a | b`` rule can produce two hit spans over the same words (``%hydro``
    and ``%hydrogen``), and a proximity rule can produce overlapping pairs;
    this keeps one span per passage. Returns ``(spans, capped)``.
    """
    if not spans:
        return [], False

    ordered = sorted(spans, key=lambda span: (span[0], -span[1]))
    kept: list[tuple[int, int, float]] = []
    for span in ordered:
        if kept and span[0] < kept[-1][1]:
            start, end, score = kept[-1]
            kept[-1] = (start, max(end, span[1]), max(score, span[2]))
            continue
        kept.append(span)

    return kept[:limit], len(kept) > limit


def substring_spans(
    text: str,
    needle: str,
    limit: int,
) -> tuple[list[tuple[int, int, float]], bool]:
    """Literal substring hits, as ``(start, end, PERFECT)`` spans.

    No word boundaries on purpose: ``%hydrogen`` matches ``biohydrogen`` and
    ``hydrogenated``. Returns ``(spans, capped)``.
    """
    if not needle:
        return [], False

    spans: list[tuple[int, int, float]] = []
    start = text.find(needle)
    while start != -1:
        if len(spans) >= limit:
            return spans, True
        spans.append((start, start + len(needle), PERFECT))
        start = text.find(needle, start + len(needle))
    return spans, False


def term_spans(term: Keyword, text: str, limit: int) -> list[tuple[int, int, float]]:
    """All spans of one proximity term (an exact word or a "phrase")."""
    pattern = compile_rule(term)
    spans: list[tuple[int, int, float]] = []
    for found in pattern.finditer(text):
        if found.end() <= found.start():
            continue
        spans.append((found.start(), found.end(), PERFECT))
        if len(spans) >= limit:
            break
    return spans


def proximity_spans(
    text: str,
    left: Keyword,
    right: Keyword,
    distance: int,
    limit: int,
) -> tuple[list[tuple[int, int, float]], bool]:
    """Spans where both terms occur within ``distance`` words, either order.

    The span runs from the start of the earlier term to the end of the later
    one, so ``matched_form`` reads as the passage that made the hit.
    """
    left_spans = term_spans(left, text, limit)
    right_spans = term_spans(right, text, limit)

    spans: list[tuple[int, int, float]] = []
    for start, end, _ in left_spans:
        for other_start, other_end, _ in right_spans:
            if other_start >= end:
                if len(text[end:other_start].split()) <= distance:
                    spans.append((start, other_end, PERFECT))
            elif start >= other_end:
                if len(text[other_end:start].split()) <= distance:
                    spans.append((other_start, end, PERFECT))

    return merge(spans, limit)
