"""Read tables cell by cell.

Read straight across the page, a table whose cells run to several lines mixes
one column's sentence into the next. Such tables are read row by row, each cell
whole. Everything else on a page, tables of one-line cells included, is read as
before.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

import pymupdf

FRAME_CHARS = 600  # a cell holding more is a box around the text, not a table cell
ROW_NUMBER = re.compile(r"\d{1,3}(\.\d{1,3})*[.)]?")


@dataclass
class Table:
    box: tuple[float, float, float, float]
    rows: list[list[tuple]]  # the boxes of each row's cells


def _inside(word: tuple, box: tuple) -> bool:
    x, y = (word[0] + word[2]) / 2, (word[1] + word[3]) / 2
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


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


def find(document: pymupdf.Document) -> dict[int, list[Table]]:
    """The tables to read cell by cell, by page number."""
    found: dict[int, list[Table]] = {}
    for number, page in enumerate(document, start=1):
        try:
            if not page.get_cdrawings():
                continue  # tables are found by their ruled lines
            words = page.get_text("words", sort=True)
            tables = [Table(tuple(t.bbox), [[c for c in row.cells if c] for row in t.rows])
                      for t in page.find_tables().tables]
            tables = sorted((t for t in tables if _jumbles(t, words)), key=lambda t: t.box[1])
        except Exception:  # an odd page is read the plain way
            continue
        if tables:
            found[number] = tables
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


def _line(row: list[list[tuple]]) -> str:
    """A row as one line. Its number stays with the wording it numbers, so a
    numbered row is still read as one."""
    cells = [" ".join(w[4] for w in cell) for cell in row]
    if len(cells) > 1 and ROW_NUMBER.fullmatch(cells[0]):
        cells[:2] = [f"{cells[0]} {cells[1]}"]
    return " | ".join(cells)


def _parts(page, tables: list[Table]):
    """The page from top to bottom: ``(area, None)`` or ``(None, table)``."""
    width, height = page.rect.width, page.rect.height
    top = 0.0
    for table in tables:
        x0, y0, x1, y1 = table.box
        yield pymupdf.Rect(0, top, width, y0), None
        yield pymupdf.Rect(0, y0, x0, y1), None  # text beside the table
        yield None, table
        yield pymupdf.Rect(x1, y0, width, y1), None
        top = y1
    yield pymupdf.Rect(0, top, width, height), None


def words(page, tables: list[Table]) -> list[tuple]:
    """The page's words in the order ``text`` gives them."""
    every = page.get_text("words", sort=True)
    if not tables:
        return every
    ordered: list[tuple] = []
    left = every
    for area, table in _parts(page, tables):
        if table is None:
            taken = [w for w in left if area.is_empty is False and _inside(w, tuple(area))]
        else:
            taken = [w for row in _rows(table, left) for cell in row for w in cell]
        ordered += taken
        used = set(taken)
        left = [w for w in left if w not in used]
    return ordered + left


def text(page, tables: list[Table], plain: str) -> str:
    """The page's text with its tables read cell by cell.

    ``plain``, the text read the usual way, is kept if anything would be lost.
    """
    every = page.get_text("words", sort=True)
    parts = []
    for area, table in _parts(page, tables):
        if table is None:
            if not area.is_empty:
                parts.append(page.get_text("text", clip=area, sort=True).rstrip())
        else:
            parts.extend(map(_line, _rows(table, every)))
    rebuilt = "\n".join(part for part in parts if part.strip()) + "\n"
    letters = lambda value: Counter(ch for ch in value if ch.isalnum())
    return rebuilt if not letters(plain) - letters(rebuilt) else plain
