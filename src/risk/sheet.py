"""Read the standard positions from the user's spreadsheet.

Nothing about any particular company's positions is held in the code: topics,
wording and even the column titles come from the file given at run time.
Hidden sheets, and columns other than the five below, are never read.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import openpyxl

# Each column is found by words its title contains. The row numbers are taken
# from the column just left of the category, whatever it is called.
COLUMNS = {
    "category": (("category",), ("topic",)),
    "reference": (("clause", "no"),),
    "position": (("position",),),
    "risk": (("deviat",),),
}
REQUIRED = ("category", "position")
SCAN_ROWS = 40
MAX_PARAMETERS = 100


class SheetError(Exception):
    """The spreadsheet does not hold what is needed."""


@dataclass
class Parameter:
    number: str
    category: str
    reference: str
    position: str
    risk: str


@dataclass
class Sheet:
    titles: dict[str, str]  # the file's own column titles
    parameters: list[Parameter]


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        value = f"{value:.10g}"
    return " ".join(str(value).split())


def _header(row: list[str]) -> dict[str, int]:
    """Which column holds what, if this row is the title row."""
    found: dict[str, int] = {}
    for name, choices in COLUMNS.items():
        for words in choices:
            at = next((i for i, cell in enumerate(row)
                       if i not in found.values() and all(w in cell.lower() for w in words)), None)
            if at is not None:
                found[name] = at
                break
    if not all(name in found for name in REQUIRED):
        return {}
    left = found["category"] - 1
    if left >= 0 and left not in found.values():
        found["number"] = left
    return found


def read_sheet(content: bytes) -> Sheet:
    try:
        book = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception:
        raise SheetError("the spreadsheet could not be opened: use an .xlsx file") from None
    try:
        for ws in book.worksheets:
            if ws.sheet_state != "visible":
                continue
            rows = [[_text(value) for value in row] for row in ws.iter_rows(values_only=True)]
            for index, row in enumerate(rows[:SCAN_ROWS]):
                columns = _header(row)
                if columns:
                    return _parameters(row, columns, rows[index + 1:])
    finally:
        book.close()
    raise SheetError('no sheet has columns titled "Category" and "Position"')


def _parameters(titles: list[str], columns: dict[str, int], rows: list[list[str]]) -> Sheet:
    def cell(row: list[str], name: str) -> str:
        at = columns.get(name)
        return row[at] if at is not None and at < len(row) else ""

    found: list[Parameter] = []
    for row in rows:
        category, position = cell(row, "category"), cell(row, "position")
        if not category or not position:
            continue
        found.append(Parameter(cell(row, "number") or str(len(found) + 1), category,
                               cell(row, "reference"), position, cell(row, "risk")))
    if not found:
        raise SheetError("no rows with both a category and a position were found")
    if len(found) > MAX_PARAMETERS:
        raise SheetError(f"at most {MAX_PARAMETERS} topics are supported")
    return Sheet({name: cell(titles, name) for name in ("number", *COLUMNS)}, found)
