"""Findings laid out as rows that follow the user's own sheet."""

from __future__ import annotations

from src.risk import review
from src.risk.document import Piece
from src.risk.sheet import Sheet

LABELS = {
    review.MATCHES: "Matches",
    review.DEVIATES: "Deviates",
    review.UNCLEAR: "Unclear, check manually",
    review.NOT_FOUND: "Not found, check manually",
    review.NOT_ANALYSED: "Not analysed",
}


def rows(sheet: Sheet, pieces: list[Piece], findings: list[dict]) -> list[dict]:
    by_id = {p.id: p for p in pieces}
    out = []
    for parameter, finding in zip(sheet.parameters, findings):
        found = [by_id[i] for i in finding["ids"]]
        reason = finding["reason"]
        if finding.get("partial"):
            reason = f"{reason} (Part of the contract was not analysed.)".strip()
        out.append({
            "number": parameter.number,
            "category": parameter.category,
            "reference": parameter.reference,
            "position": parameter.position,
            "risk": parameter.risk,
            "status": finding["status"],
            "label": LABELS[finding["status"]],
            "reason": reason,
            "clauses": [{"id": p.id, "number": p.number, "heading": p.heading, "page": p.page, "text": p.text}
                        for p in found],
        })
    return out


def titles(sheet: Sheet) -> list[str]:
    """CSV column titles: the sheet's own where it has them."""
    own = sheet.titles
    return [own.get("number") or "No.", own.get("category") or "Category",
            own.get("reference") or "Clause No.", "Clause",
            own.get("position") or "Position", own.get("risk") or "Risk if Deviated",
            "Status", "Reason", "Contract clause no.", "Page"]


def table(sheet: Sheet, report: list[dict]) -> list[list[str]]:
    """The CSV: a title row, then one row per topic."""
    out = [titles(sheet)]
    for row in report:
        found = row["clauses"]
        out.append([
            row["number"], row["category"], row["reference"],
            "\n\n".join(c["text"] for c in found),
            row["position"], row["risk"], row["label"], row["reason"],
            "; ".join(dict.fromkeys(c["number"] for c in found if c["number"])),
            "; ".join(dict.fromkeys(str(c["page"]) for c in found)),
        ])
    return out
