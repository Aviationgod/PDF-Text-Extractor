"""Rebuild the clauses of a contract and place each keyword hit in one.

Works on the cleaned page text (one line per PDF line). Clauses may run over a
page break. Wording is only ever sliced from that text, never rewritten.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

RULE_TOC = "contents"
RULE_HEADING = "heading"

# A clause with a number may grow this long before it is cut at a sentence end;
# text without numbering is cut much sooner.
NUMBERED_LIMIT = 1800
PLAIN_LIMIT = 700

_NUMBER = re.compile(
    r"^(?:"
    r"(?P<num>\d{1,3}(?:\.\d{1,3})+\.?|\d{1,3}\.)(?=\s+[\"'“(\[]?[A-Z])"
    r"|(?P<word>(?:ARTICLE|SECTION|CLAUSE|SCHEDULE|ANNEX(?:URE)?|EXHIBIT|APPENDIX|"
    r"Article|Section|Clause|Schedule|Annex(?:ure)?|Exhibit|Appendix)"
    r"\s+(?:\d+[A-Z]?(?:\.\d+)*|[IVXL]+|[A-Z])\b)(?=$|\s*[-–—:.]|\s+[A-Z])"
    r")"
)
_LEADER = re.compile(r"(?:\.\s?){4,}\s*(?:\d+|[ivxl]+)$|…{2,}\s*(?:\d+|[ivxl]+)$")
_CONTENTS = re.compile(r"^(?:table of )?contents$|^index$", re.IGNORECASE)
_ENDS_IN_PAGE = re.compile(r"\s(?:\d{1,4}|[ivxl]{1,6})$")
_VERB = re.compile(
    r"\b(?:shall|will|may|must|should|is|are|be|been|agrees?|has|have|not)\b", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?][\"'”)\]]*$")
_MINOR = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or",
          "the", "to", "with", "upon", "under"}


@dataclass
class Hit:
    id: str
    keyword: str
    start: int  # position in the clause text
    end: int


@dataclass
class Clause:
    id: str
    doc_id: str
    number: str
    heading: str
    page: int
    text: str
    rule: str = ""  # set when a rule, not the AI, puts it aside
    hits: list[Hit] = field(default_factory=list)


@dataclass
class _Line:
    page: int
    offset: int  # position in that page's text
    text: str
    number: str = ""
    toc: bool = False


def _lines(pages: list[str]) -> list[_Line]:
    found: list[_Line] = []
    for page_no, page in enumerate(pages, start=1):
        here: list[_Line] = []
        offset = 0
        for text in page.split("\n"):
            if text.strip():
                here.append(_Line(page_no, offset, text))
            offset += len(text) + 1
        _mark_contents(here)
        for line in here:
            match = _NUMBER.match(line.text)
            if match:
                line.number = (match.group("num") or match.group("word")).rstrip(".")
        found.extend(here)
    return found


def _mark_contents(lines: list[_Line]) -> None:
    """Flag table-of-contents lines on one page."""
    for line in lines:
        line.toc = bool(_LEADER.search(line.text.strip()))
    # A page titled "Contents" whose lines mostly end in a page number.
    if any(_CONTENTS.match(line.text.strip()) for line in lines[:4]):
        numbered = [line for line in lines if _ENDS_IN_PAGE.search(line.text.strip())]
        if len(numbered) >= max(3, len(lines) // 2):
            for line in numbered:
                line.toc = True


def _body(line: _Line) -> str:
    """The line without its clause number."""
    match = _NUMBER.match(line.text)
    return line.text[match.end():].strip(" .:-–—") if match else line.text.strip()


def _is_title(line: _Line) -> bool:
    """A short line that reads like a heading rather than a sentence."""
    text = line.text.strip()
    body = _body(line)
    if len(text) > 80 or text.endswith((".", ";", ":", ",")) or _VERB.search(body):
        return False
    words = [word.strip("()\"'“”&,/-") for word in body.split()]
    words = [word for word in words if word]
    if len(words) > 9:
        return False
    capitals = text.isupper() and sum(ch.isalpha() for ch in text) >= 4
    if not line.number and not capitals:
        return False
    return all(not word[0].isalpha() or word[0].isupper() or word.lower() in _MINOR
               for word in words)


def _segments(lines: list[_Line]) -> list[tuple[list[_Line], str]]:
    """Group lines into clauses, as ``(lines, rule)``."""
    segments: list[tuple[list[_Line], str]] = []
    current: list[_Line] = []
    size = 0

    def close(rule: str = "") -> None:
        nonlocal current, size
        if current:
            segments.append((current, rule))
        current, size = [], 0

    for index, line in enumerate(lines):
        if line.toc:
            close()
            segments.append(([line], RULE_TOC))
            continue
        previous = current[-1].text.strip() if current else ""
        ended = not previous or bool(_SENTENCE_END.search(previous))
        following = lines[index + 1] if index + 1 < len(lines) else None
        # A heading stands alone: nothing, or a new sentence, comes after it.
        heading = _is_title(line) and (line.number or ended) and (
            following is None or following.number or following.toc
            or following.text.lstrip()[:1] in "(\"'“" or following.text.lstrip()[:1].isupper())
        if heading:
            close()
            segments.append(([line], RULE_HEADING))
            continue
        if line.number:
            close()
        elif current:
            limit = NUMBERED_LIMIT if current[0].number else PLAIN_LIMIT
            if size > limit and ended or size > 2 * NUMBERED_LIMIT:
                close()
        current.append(line)
        size += len(line.text) + 1
    close()
    return segments


def _top(number: str) -> str:
    return number.split(".")[0] if number[:1].isdigit() else ""


def build_clauses(doc_id: str, pages: list[str], matches: list) -> list[Clause]:
    """The clauses that contain at least one of ``matches``, in document order."""
    segments = _segments(_lines(pages))

    clauses: list[Clause] = []
    spots: dict[int, list[tuple[int, int, int, int]]] = {}  # page -> line spans
    heading, heading_number, last_number = "", "", ""
    for lines, rule in segments:
        text = " ".join(line.text for line in lines)
        number = lines[0].number
        if rule == RULE_HEADING:
            heading, heading_number = text.strip(), number
        elif number and _top(number) and _top(heading_number) and _top(number) != _top(heading_number):
            heading, heading_number = "", ""
        label = number
        if not number and rule == "" and last_number:
            label = ""  # unnumbered text carries no clause number of its own
        last_number = number or last_number
        index = len(clauses)
        position = 0
        for line in lines:
            spots.setdefault(line.page, []).append(
                (line.offset, line.offset + len(line.text), index, position))
            position += len(line.text) + 1
        clauses.append(Clause(
            id="", doc_id=doc_id, number=label,
            heading="" if rule or heading == text.strip() else heading,
            page=lines[0].page, text=text, rule=rule))

    for match in matches:
        for begin, finish, index, position in spots.get(match.page_no, []):
            if begin <= match.offset < finish:
                clause = clauses[index]
                start = position + match.offset - begin
                end = min(len(clause.text), start + len(match.matched_form))
                if not clause.hits:
                    clause.page = match.page_no
                clause.hits.append(Hit(match.occurrence_id, match.keyword, start, end))
                break

    used = [clause for clause in clauses if clause.hits]
    for number, clause in enumerate(used, start=1):
        clause.id = f"{doc_id}~{number}"
    return used
