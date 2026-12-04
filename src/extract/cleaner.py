"""Page cleaning that needs the whole document to make its decisions.

Kept separate from ``src/keywords/normalize.py`` on purpose: header/footer
detection is only possible when all pages are visible at once. The extract
stage calls ``detect_boilerplate()`` over every page's raw text, then
``clean_page()`` for each page with that result -- or ``clean_document()``,
which does both.

What cleaning does:
  * drops control characters (keeps printable text only),
  * removes lines that repeat at the top/bottom of pages ("Page 12 of 40",
    the running title, a footer stamp),
  * rejoins words broken across lines or columns (see ``_unwrap``),
  * collapses blank-line runs and trims each page.

Two kinds of edge line are removed, because they need different evidence:

  * PAGE NUMBERS ("Page 12 of 40", "12 / 40", a bare "12"): the comparison
    key contains a digit placeholder and nothing else but page-number words, so
    it is a number, not a heading. Removed when it repeats at a page edge on
    at least two pages, however short the document is -- a page number is never
    content, and a 2-page PDF should not keep it.
  * PLAIN REPEATED TEXT (a running title, a stamp, a letterhead line): this
    could be a real heading, and two pages is weak evidence, so it is only
    removed on documents with at least 3 pages, repeating at the edge on at
    least ``min_page_ratio`` of them.

Every removed line is reported: ``Boilerplate.record()`` turns the per-key
counts into warning lines, so a removal is visible in the report instead of
being silent. Nothing outside the top/bottom ``edge_lines`` lines of a page is
ever considered boilerplate.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Mapping

_WHITESPACE = re.compile(r"[^\S\n]+")       # spaces/tabs but keep newlines
_BLANK_LINES = re.compile(r"\n{3,}")
_DIGITS = re.compile(r"\d+")

# Words that can appear in a page-number line and still not make it content.
# A key like "page # of #" or "#/#" is a page number; "chapter #" is not.
_PAGE_NUMBER_WORDS = frozenset({"page", "pages", "p", "pp", "pg", "of"})

# Plain repeated text is only stripped once the document is long enough for a
# repeat to be evidence (see the module docstring).
_MIN_PAGES_FOR_TEXT = 3


@dataclass(frozen=True)
class Boilerplate:
    """What to strip from every page, and why each line qualified.

    ``keys`` are ``_line_key`` values; ``samples`` keep one real line per key
    so a warning can show what was dropped; ``kinds`` is ``"page number"`` or
    ``"repeated text"``; ``page_counts`` is how many pages the line appeared
    on at an edge.

    ``key in boilerplate`` works, so a plain ``set`` of keys is still accepted
    by ``clean_page``.
    """

    keys: frozenset[str] = frozenset()
    samples: Mapping[str, str] = field(default_factory=dict)
    kinds: Mapping[str, str] = field(default_factory=dict)
    page_counts: Mapping[str, int] = field(default_factory=dict)

    def __contains__(self, key: object) -> bool:
        return key in self.keys

    def __bool__(self) -> bool:
        return bool(self.keys)

    def record(self, removed: Counter[str]) -> list[str]:
        """Warning lines for the lines actually dropped, most frequent first."""
        lines: list[str] = []
        for key in sorted(removed, key=lambda k: (-removed[k], k)):
            count = removed[key]
            if count <= 0:
                continue
            sample = self.samples.get(key, key)
            kind = self.kinds.get(key, "repeated edge text")
            pages = self.page_counts.get(key, 0)
            lines.append(
                f"boilerplate: dropped {count} line(s) on {pages} page(s) "
                f"matching {sample!r} ({kind})"
            )
        return lines


def _strip_control(text: str) -> str:
    """Drop control characters, keeping newlines, tabs and printable text."""
    return "".join(
        ch
        for ch in text
        if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf")
    )


def _line_key(line: str) -> str:
    """Build the comparison key for boilerplate detection.

    Whitespace collapses and digits become ``#`` so "Page 3 of 40" and
    "Page 12 of 40" share one key; case is ignored too. This function is
    local to header detection: it is NOT the matching normalizer.
    """
    text = _WHITESPACE.sub(" ", line).strip().lower()
    text = _DIGITS.sub("#", text)
    return text


def _is_page_number_key(key: str) -> bool:
    """True when ``key`` looks like a page number, not like heading text.

    "page # of #", "#/#", "#" and "# - #" qualify (no letters left over);
    "chapter #" and "figure #" do not, because they keep a content word.
    """
    if "#" not in key:
        return False
    words = re.sub(r"[^a-z]+", " ", key).split()
    return all(word in _PAGE_NUMBER_WORDS for word in words)


def _edge_lines(page_text: str, edge_lines: int) -> list[str]:
    """Top and bottom non-empty lines of one page, as raw strings."""
    lines = [line.strip() for line in page_text.splitlines() if line.strip()]
    if edge_lines <= 0 or not lines:
        return []
    return lines[:edge_lines] + lines[-edge_lines:]


def detect_boilerplate(
    pages: list[str],
    edge_lines: int = 3,
    min_page_ratio: float = 0.5,
) -> Boilerplate:
    """Decide which page-edge lines to strip, from every page at once.

    Page numbers repeat at an edge on any two pages; plain text needs at least
    ``_MIN_PAGES_FOR_TEXT`` pages and ``min_page_ratio`` of them (and never
    fewer than two). See the module docstring for the reasoning.
    """
    if edge_lines <= 0 or not pages:
        return Boilerplate()

    counts: Counter[str] = Counter()
    samples: dict[str, str] = {}

    for page_text in pages:
        seen_here: dict[str, str] = {}
        for line in _edge_lines(page_text, edge_lines):
            key = _line_key(line)
            if key:
                seen_here.setdefault(key, line)
        counts.update(seen_here.keys())  # keys only: values are the sample lines
        for key, line in seen_here.items():
            samples.setdefault(key, line)

    total = len(pages)
    required_text = max(2, math.ceil(min_page_ratio * total))

    kinds: dict[str, str] = {}
    for key, count in counts.items():
        if count < 2:
            continue
        if _is_page_number_key(key):
            kinds[key] = "page number"
        elif total >= _MIN_PAGES_FOR_TEXT and count >= required_text:
            kinds[key] = "repeated text"

    return Boilerplate(
        keys=frozenset(kinds),
        samples={key: samples[key] for key in kinds},
        kinds=kinds,
        page_counts={key: counts[key] for key in kinds},
    )


def _unwrap(lines: list[str], aggressive_rejoin: bool) -> str:
    """Rejoin words broken across lines or columns.

    A line ending in a hyphen joins the next line without the hyphen
    ("hydro-\\ngen" -> "hydrogen"). With ``aggressive_rejoin`` a line that
    ends in a letter and does not end a sentence also joins the next line that
    starts lowercase, with no space. Off by default because it can glue two
    real words together.
    """
    joined: list[str] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if not joined:
            joined.append(line)
            continue

        previous = joined[-1]
        if (
            previous.endswith("-")
            and len(previous) > 1
            and previous[-2].isalpha()
            and line[0].isalpha()
        ):
            joined[-1] = previous[:-1] + line
        elif (
            aggressive_rejoin
            and previous[-1].isalpha()
            and previous[-1] not in ".!?:;"
            and line[0].islower()
        ):
            joined[-1] = previous + line
        else:
            joined.append(line)
    return "\n".join(joined)


def clean_page(
    text: str,
    boilerplate: Boilerplate | set[str] | frozenset[str] = frozenset(),
    aggressive_rejoin: bool = False,
    removed: Counter[str] | None = None,
) -> str:
    """Clean one page's raw text, dropping lines that are boilerplate.

    ``boilerplate`` comes from ``detect_boilerplate()`` over the whole
    document (a plain set of keys is accepted too); passing nothing only
    strips control characters and rejoins words. When ``removed`` is given,
    each dropped line is counted against its key, so the caller can report it.
    """
    text = _strip_control(text.replace("\r\n", "\n").replace("\r", "\n"))

    kept = []
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            kept.append("")
            continue
        key = _line_key(stripped)
        if key and key in boilerplate:
            if removed is not None:
                removed[key] += 1
            continue
        kept.append(_WHITESPACE.sub(" ", stripped))

    cleaned = _unwrap(kept, aggressive_rejoin)
    cleaned = _BLANK_LINES.sub("\n\n", cleaned)
    return cleaned.strip()


def clean_document(
    pages: list[str],
    edge_lines: int = 3,
    min_page_ratio: float = 0.5,
    aggressive_rejoin: bool = False,
    warnings: list[str] | None = None,
) -> list[str]:
    """Detect boilerplate across ``pages``, clean each page, report removals.

    Pass ``warnings`` to have one line appended per kind of removed line, so
    the run's report shows exactly what was stripped. The return value is one
    cleaned string per page, in the same order.
    """
    boilerplate = detect_boilerplate(pages, edge_lines, min_page_ratio)
    removed: Counter[str] = Counter()
    cleaned = [
        clean_page(page, boilerplate, aggressive_rejoin, removed) for page in pages
    ]
    if warnings is not None:
        warnings.extend(boilerplate.record(removed))
    return cleaned
