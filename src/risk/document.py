"""Every clause of a contract, cut into pieces small enough to send."""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.contract.clauses import RULE_HEADING, RULE_TOC, build_clauses

PIECE_CHARS = 2400


@dataclass
class Piece:
    id: str
    number: str  # the contract's own clause number
    heading: str
    page: int
    text: str


def _cut(text: str, limit: int) -> list[str]:
    """Split long text at sentence ends. Nothing is left out."""
    parts: list[str] = []
    while len(text) > limit:
        ends = [m.end() for m in re.finditer(r"[.;:]\s", text[:limit])]
        at = ends[-1] if ends and ends[-1] > limit // 2 else text.rfind(" ", 0, limit)
        at = at if at > 0 else limit
        parts.append(text[:at].strip())
        text = text[at:].strip()
    return parts + [text] if text else parts


def pieces_of(doc, limit: int = PIECE_CHARS) -> list[Piece]:
    """The document's clauses in order, without contents lines, bare headings
    or word-for-word repeats."""
    seen: set[str] = set()
    found: list[Piece] = []
    for clause in build_clauses(doc.doc_id, doc.page_texts, [], doc.line_styles,
                                doc.outline, every=True):
        if clause.rule in (RULE_TOC, RULE_HEADING):
            continue
        text = " ".join(clause.text.split())
        if not any(ch.isalpha() for ch in text) or text.lower() in seen:
            continue
        seen.add(text.lower())
        for part in _cut(text, limit):
            found.append(Piece(str(len(found) + 1), clause.number or clause.section,
                               clause.heading[:100], clause.page, part))
    return found
