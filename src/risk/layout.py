"""Read a page in the order a person would.

Read straight across, a page set in two columns mixes the left column's
sentences with the right's, and so does a table whose cells run to several
lines. Two columns are read left then right; such a table is read row by row,
each cell whole. A page with neither is left alone.

A page's layout is its parts from top to bottom: areas of plain text, and
tables to read cell by cell.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from statistics import median

import pymupdf

from src.ingest.loader import _line_styles

FRAME_CHARS = 600   # a cell holding more is a box around the text, not a table cell
ROW_NUMBER = re.compile(r"\d{1,3}(\.\d{1,3})*[.)]?")
GAP = 7             # the least clear space between two columns, in points
COLUMN_LINES = 10   # lines each column needs before a page is split
COLUMN_CHARS = 25   # in a typical line of a column
COLUMN_FILL = 0.6   # share of its column a typical line spans
CROSSING = 0.25     # most of the lines that may run across both columns


@dataclass
class Table:
    box: tuple[float, float, float, float]
    rows: list[list[tuple]]  # the boxes of each row's cells


def _inside(word: tuple, box: tuple) -> bool:
    x, y = (word[0] + word[2]) / 2, (word[1] + word[3]) / 2
    return box[0] <= x < box[2] and box[1] <= y < box[3]


def _jumbles(table: Table, words: list[tuple]) -> bool:
    """Whether some row has two cells of several lines each, side by side."""
    jumbled = False
    for row in table.rows:
        wrapped = 0
        for box in row:
            held = [w for w in words if _inside(w, box)]
            if sum(len(w[4]) + 1 for w in held) > FRAME_CHARS:
                return False
            wrapped += len({(w[5], w[6]) for w in held}) > 1
        jumbled = jumbled or wrapped > 1
    return jumbled


def _printed_lines(words: list[tuple]) -> list[list[tuple]]:
    """Words sharing a height on the page, left to right."""
    rows: list[list[tuple]] = []
    middle = None
    for word in sorted(words, key=lambda w: w[1] + w[3]):
        centre = (word[1] + word[3]) / 2
        if middle is None or centre - middle > 3:
            rows.append([])
            middle = centre
        rows[-1].append(word)
    return [sorted(row, key=lambda w: w[0]) for row in rows]


def _runs_across(line: list[tuple], x: float) -> bool:
    """Whether a printed line continues over ``x`` with no column gap there."""
    left = [w[2] for w in line if (w[0] + w[2]) / 2 < x]
    right = [w[0] for w in line if (w[0] + w[2]) / 2 >= x]
    if any(w[0] < x < w[2] for w in line):
        return True
    return bool(left and right) and min(right) - max(left) < GAP


def _is_column(words: list[tuple]) -> bool:
    """Whether one side of the page reads like a column of running text."""
    lines: dict[tuple, list[tuple]] = {}
    for word in words:
        lines.setdefault((word[5], word[6]), []).append(word)
    if len(lines) < COLUMN_LINES:
        return False
    width = max(w[2] for w in words) - min(w[0] for w in words)
    chars = median(sum(len(w[4]) + 1 for w in line) for line in lines.values())
    span = median(max(w[2] for w in line) - min(w[0] for w in line) for line in lines.values())
    return chars >= COLUMN_CHARS and span >= COLUMN_FILL * width


def _columns(words: list[tuple], area: pymupdf.Rect) -> list[pymupdf.Rect]:
    """``area`` as the pieces to read one after another: itself, unless it holds
    two columns."""
    held = [w for w in words if _inside(w, tuple(area))]
    lines = _printed_lines(held)
    if len(lines) < COLUMN_LINES:
        return [area]
    low, high = area.x0 + 0.35 * area.width, area.x0 + 0.65 * area.width
    counts = {x: sum(_runs_across(line, x) for line in lines)
              for x in range(int(low), int(high))}
    if not counts:
        return [area]
    least = min(counts.values())
    if least > CROSSING * len(lines):
        return [area]
    best = [x for x, n in counts.items() if n == least]
    x = best[len(best) // 2]
    across = [line for line in lines if _runs_across(line, x)]
    full = {w for line in across for w in line}
    if not all(_is_column([w for w in held if w not in full and ((w[0] + w[2]) / 2 < x) == left])
               for left in (True, False)):
        return [area]
    # Lines running across both columns split the page into bands.
    bands: list[list[float]] = []
    for line in across:
        top, bottom = min(w[1] for w in line), max(w[3] for w in line)
        if bands and top <= bands[-1][1] + 2:
            bands[-1][1] = max(bands[-1][1], bottom)
        else:
            bands.append([top, bottom])
    parts, top = [], area.y0
    for start, end in bands + [[area.y1, area.y1]]:
        if start > top:
            parts += [pymupdf.Rect(area.x0, top, x, start), pymupdf.Rect(x, top, area.x1, start)]
        if end > start:
            parts.append(pymupdf.Rect(area.x0, start, area.x1, end))
        top = max(top, end)
    return parts


def _parts(page, words: list[tuple], tables: list[Table]) -> list:
    width, height = page.rect.width, page.rect.height
    parts: list = []
    top = 0.0
    for table in tables:
        x0, y0, x1, y1 = table.box
        if y0 > top:
            parts += _columns(words, pymupdf.Rect(0, top, width, y0))
        parts += [pymupdf.Rect(0, y0, x0, y1), table,  # text beside the table
                  pymupdf.Rect(x1, y0, width, y1)]
        top = y1
    if height > top:
        parts += _columns(words, pymupdf.Rect(0, top, width, height))
    return [p for p in parts
            if isinstance(p, Table) or any(_inside(w, tuple(p)) for w in words)]


def find(document: pymupdf.Document) -> dict[int, list]:
    """The layout of each page that cannot be read straight across."""
    found: dict[int, list] = {}
    for number, page in enumerate(document, start=1):
        try:
            words = page.get_text("words", sort=True)
            tables = []
            if page.get_cdrawings():  # tables are found by their ruled lines
                tables = [Table(tuple(t.bbox), [[c for c in row.cells if c] for row in t.rows])
                          for t in page.find_tables().tables]
                tables = sorted((t for t in tables if _jumbles(t, words)),
                                key=lambda t: t.box[1])
            parts = _parts(page, words, tables)
        except Exception:  # an odd page is read the plain way
            continue
        if tables or len(parts) > 1:
            found[number] = parts
    return found


def _rows(table: Table, words: list[tuple]) -> list[list[list[tuple]]]:
    """The table's words as rows of cells. Each word appears once."""
    left = [w for w in words if _inside(w, table.box)]
    rows = []
    for row in table.rows:
        cells = []
        for box in row:
            held = [w for w in left if _inside(w, box)]
            left = [w for w in left if w not in held]
            if held:
                cells.append(sorted(held, key=lambda w: (w[5], w[6], w[7])))
        if cells:
            rows.append(cells)
    return rows + ([[left]] if left else [])


def words(page, parts: list) -> list[tuple]:
    """The page's words in the order ``text`` gives them."""
    left = page.get_text("words", sort=True)
    ordered: list[tuple] = []
    for part in parts:
        if isinstance(part, Table):
            taken = [w for row in _rows(part, left) for cell in row for w in cell]
        else:
            taken = [w for w in left if _inside(w, tuple(part))]
        ordered += taken
        used = set(taken)
        left = [w for w in left if w not in used]
    return ordered + left


def styles(page, parts: list) -> list:
    """How each line is set, part by part, so headings are still recognised."""
    return [style for part in parts
            for style in _line_styles(page, part.box if isinstance(part, Table) else part)]


def _line(row: list[list[tuple]]) -> str:
    """A row as one line. Its number stays with the wording it numbers, so a
    numbered row is still read as one."""
    cells = [" ".join(w[4] for w in cell) for cell in row]
    if len(cells) > 1 and ROW_NUMBER.fullmatch(cells[0]):
        cells[:2] = [f"{cells[0]} {cells[1]}"]
    return " | ".join(cells)


def _key(line: str) -> str:
    return "".join(ch for ch in line if ch.isalnum())


def text(page, parts: list, kept: str) -> str:
    """The page's text, part by part.

    ``kept`` is the text read straight across, with running headers and footers
    already taken out. Those lines are left out here too, and ``kept`` itself is
    returned if reading by parts would lose anything or read it twice.
    """
    every = page.get_text("words", sort=True)
    pieces = []
    for part in parts:
        if isinstance(part, Table):
            pieces.extend(map(_line, _rows(part, every)))
        else:
            pieces.append(page.get_text("text", clip=part, sort=True).rstrip())
    rebuilt = [line for piece in pieces if piece.strip() for line in piece.splitlines()]
    whole = page.get_text("text", sort=True)
    if Counter(_key(whole)) != Counter(_key("".join(rebuilt))):
        return kept
    dropped = Counter(map(_key, whole.splitlines())) - Counter(map(_key, kept.splitlines()))
    lines = []
    for line in rebuilt:
        if dropped[_key(line)]:
            dropped[_key(line)] -= 1
        else:
            lines.append(line)
    return "\n".join(lines) + "\n"
