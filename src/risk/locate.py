"""Find where a clause sits on the pages of the PDF it was read from."""

from __future__ import annotations

import difflib
import re
from collections import Counter

import pymupdf

from src.risk import layout as page_layout
from src.risk.document import Piece

MIN_RUN = 3        # words that must agree in a row to count as the same wording
MOST_PLACES = 8    # candidate places on a page compared word by word
SPACING = 4        # words of slack at either end of a matching stretch
SOLID_RUN = 6      # a page counts only if this many words agree somewhere on it
MORE_PAGES = 2     # a clause may carry on over this many following pages
TOP_PART = 0.4     # where on a page a carried-over clause must begin, as a share of its height
BOTTOM_PART = 0.6  # a clause ending above this share of the height stays on its page


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def _tokens(text: str) -> list[str]:
    return [t for t in map(_norm, text.split()) if t]


def _page_words(page, parts: list) -> tuple[list[str], list[tuple]]:
    """The page's words, normalised, beside their positions, in the order the
    clauses were read in."""
    kept, boxes = [], []
    for word in page_layout.words(page, parts):
        token = _norm(word[4])
        if token:
            kept.append(token)
            boxes.append(word)
    return kept, boxes


def _match(clause: list[str], words: list[str], minimum: int) -> list[tuple[int, int, int]]:
    """Runs of agreement as ``(position in clause, position on page, length)``.

    All runs come from one stretch of the page, so wording repeated elsewhere
    is not picked up piece by piece. A stretch holding the clause's opening
    words is preferred, since the rest may be overleaf; then the fullest one.
    """
    trigrams: dict[tuple, list[int]] = {}
    for at in range(len(clause) - 2):
        trigrams.setdefault(tuple(clause[at:at + 3]), []).append(at)
    # Where on the page the clause would have to begin for a run of three words
    # to fall in place; the likeliest places are the ones compared.
    votes: Counter[int] = Counter()
    opening: set[int] = set()
    for i in range(len(words) - 2):
        for at in trigrams.get(tuple(words[i:i + 3]), ()):
            start = max(0, i - at)
            votes[start] += 1
            if at == 0:
                opening.add(start)
    starts = sorted({start for start, _ in votes.most_common(MOST_PLACES)} | opening)
    if len(clause) < 3:
        starts = [0]
    reach = int(len(clause) * 1.3) + 20
    best: list[tuple[int, int, int]] = []
    score, tried = (False, 0), -SPACING
    for start in starts:
        if start - tried < SPACING:
            continue
        tried = start
        first = max(0, start - SPACING)
        size = len(clause) + 2 * SPACING if len(clause) < 12 else reach
        matcher = difflib.SequenceMatcher(None, words[first:first + size], clause, autojunk=False)
        runs = [(b.b, first + b.a, b.size) for b in matcher.get_matching_blocks() if b.size]
        long = [run for run in runs if run[2] >= minimum]
        if not long:
            continue
        low, high = long[0][1], long[-1][1] + long[-1][2]
        runs = [run for run in runs if low - SPACING <= run[1] < high + SPACING]
        total = (long[0][0] == 0, sum(run[2] for run in runs))
        if total > score:
            best, score = runs, total
    return best


def _lines(boxes: list[tuple], at: list[int]) -> list[list[float]]:
    """One rectangle per printed line over the chosen words."""
    rows: dict[tuple, list[float]] = {}
    for index in at:
        x0, y0, x1, y1, _, block, line, _ = boxes[index]
        rect = rows.setdefault((block, line), [x0, y0, x1, y1])
        rect[0], rect[1] = min(rect[0], x0), min(rect[1], y0)
        rect[2], rect[3] = max(rect[2], x1), max(rect[3], y1)
    return list(rows.values())


def locate(document: pymupdf.Document, piece: Piece,
           layout: dict | None = None) -> dict[int, dict]:
    """``{page: {"width", "height", "rects"}}`` for the pages holding the clause.

    The words are compared with the PDF's own, so a clause is found wherever it
    is printed; nothing is shown for wording that cannot be matched.
    """
    layout = layout or {}
    clause = _tokens(piece.text)
    found: dict[int, dict] = {}
    if not clause:
        return found
    done = 0  # words of the clause already placed on earlier pages
    for number in range(piece.page, min(piece.page + 1 + MORE_PAGES, document.page_count + 1)):
        rest = clause[done:]
        if not rest:
            break
        page = document[number - 1]
        words, boxes = _page_words(page, layout.get(number, []))
        minimum = min(MIN_RUN if number == piece.page else MIN_RUN + 1, len(rest))
        runs = _match(rest, words, minimum)
        # Stray phrases are not the clause: one solid run is needed.
        if not runs or max(size for _, _, size in runs) < min(SOLID_RUN, len(rest)):
            if number == piece.page:
                continue
            break
        chosen = sorted({at for _, start, size in runs for at in range(start, start + size)})
        if number > piece.page and boxes[chosen[0]][1] > TOP_PART * page.rect.height:
            break  # overflow begins at the head of a page
        last = max(begin + size for begin, _, size in runs)
        found[number] = {"width": page.rect.width, "height": page.rect.height,
                         "rects": _lines(boxes, chosen)}
        done += last
        if done >= len(clause) - 1 or boxes[chosen[-1]][3] < BOTTOM_PART * page.rect.height:
            break  # all placed, or it ended well above the foot of the page
    if not found:  # short list entries: settle for pairs on the starting page
        page = document[piece.page - 1]
        words, boxes = _page_words(page, layout.get(piece.page, []))
        runs = _match(clause, words, min(2, len(clause)))
        if runs:
            chosen = sorted({at for _, start, size in runs for at in range(start, start + size)})
            found[piece.page] = {"width": page.rect.width, "height": page.rect.height,
                                 "rects": _lines(boxes, chosen)}
    return found
