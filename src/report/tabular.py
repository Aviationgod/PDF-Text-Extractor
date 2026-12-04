"""CSV and XLSX reports: one row per hit.

CSV is one file per document (``<doc_id>.csv``, next to the extracted text),
which is what a person opens in Excel to filter one paper. XLSX is one
workbook for the whole run with a Summary sheet plus one sheet per document,
because Excel is easier to scan that way.

Both use the same columns and the same row builder, so the two formats can
never disagree. Offsets are in the page's original text, like the JSON.
"""

from __future__ import annotations

import re
from pathlib import Path

from src.models import DocResult, RunResult
from src.report import json_writer

# One row per hit, in the CSV files.
CSV_COLUMNS = (
    "doc_id",
    "page_no",
    "keyword",
    "mode",
    "score",
    "offset",
    "matched_form",
    "context",
)

# One row per hit, inside the XLSX sheets (doc_id is the sheet name already).
SHEET_COLUMNS = ("page_no", "keyword", "mode", "score", "offset", "matched_form", "context")

SUMMARY_COLUMNS = ("doc_id", "path", "pages", "characters", "hits", "error", "warnings")

# Excel refuses these in a sheet name and caps the length at 31 characters.
_SHEET_BAD = re.compile(r"[\[\]:*?/\\]")
_SHEET_LIMIT = 31


def _modes(run: RunResult) -> dict[str, str]:
    """``raw keyword -> mode``, so each row can say how it was matched."""
    return {keyword.raw: keyword.mode for keyword in run.keywords}


def _hit_rows(doc: DocResult, modes: dict[str, str]) -> list[list]:
    return [
        [
            doc.doc_id,
            match.page_no,
            match.keyword,
            modes.get(match.keyword, ""),
            round(match.score, 2),
            match.offset,
            match.matched_form,
            match.context,
        ]
        for match in doc.matches
    ]


def write_csv(run: RunResult, results_dir: str | Path) -> list[Path]:
    """Write one CSV per document; returns the files written."""
    import csv

    directory = Path(results_dir)
    directory.mkdir(parents=True, exist_ok=True)
    modes = _modes(run)

    written: list[Path] = []
    for doc in run.docs:
        target = directory / f"{doc.doc_id}.csv"
        with target.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(CSV_COLUMNS)
            writer.writerows(_hit_rows(doc, modes))
        written.append(target)
    return written


def _sheet_name(doc_id: str, used: set[str]) -> str:
    """A valid, unique Excel sheet name for ``doc_id``."""
    base = _SHEET_BAD.sub("-", doc_id).strip("-") or "document"
    base = base[:_SHEET_LIMIT]

    name = base
    counter = 2
    while name.lower() in {other.lower() for other in used}:
        suffix = f"-{counter}"
        counter += 1
        name = base[: _SHEET_LIMIT - len(suffix)] + suffix
    used.add(name)
    return name


def write_xlsx(
    run: RunResult,
    results_dir: str | Path,
    summary_sheet: bool = True,
) -> list[Path]:
    """Write ``results.xlsx``: a Summary sheet plus one sheet per document."""
    from openpyxl import Workbook

    directory = Path(results_dir)
    directory.mkdir(parents=True, exist_ok=True)
    modes = _modes(run)

    workbook = Workbook()
    used: set[str] = set()

    if summary_sheet:
        summary = workbook.active
        summary.title = "Summary"
        used.add("Summary")
        summary.append(list(SUMMARY_COLUMNS))
        for doc in run.docs:
            summary.append(
                [
                    doc.doc_id,
                    doc.path,
                    doc.page_count,
                    sum(doc.page_char_counts),
                    len(doc.matches),
                    doc.error or "",
                    "; ".join(doc.warnings),
                ]
            )
    else:
        workbook.remove(workbook.active)

    for doc in run.docs:
        sheet = workbook.create_sheet(_sheet_name(doc.doc_id, used))
        sheet.append(list(SHEET_COLUMNS))
        for row in _hit_rows(doc, modes):
            sheet.append(row[1:])  # doc_id is the sheet name

    if not workbook.sheetnames:  # openpyxl cannot save a sheetless workbook
        workbook.create_sheet("Results")

    target = directory / "results.xlsx"
    workbook.save(str(target))
    return [target]


def write_reports(run: RunResult, settings) -> list[Path]:
    """Write every format listed in ``settings.formats``; returns the files."""
    results_dir = Path(settings.results_dir)
    written: list[Path] = []

    for name in settings.formats:
        if name == "json":
            written.append(json_writer.write_json(run, results_dir / "results.json"))
        elif name == "csv":
            written.extend(write_csv(run, results_dir / "csv"))
        elif name == "xlsx":
            written.extend(
                write_xlsx(run, results_dir, settings.summary_sheet)
            )

    return written
