"""Rebuild the clauses of a contract and place each keyword hit in one.

Works on the cleaned page text (one line per PDF line). Clauses may run over a
page break. Wording is only ever sliced from that text, never rewritten.

Headings are recognised from evidence found in the document itself, in this
order of strength: its bookmarks or contents list, lines set in bold or larger
type, and only where the document marks nothing that way, the shape of the
line. A heading is then attached to a clause only when the numbering allows it.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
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
    r"|(?P<bare>\d{1,2})(?=\s+[A-Z][A-Z ,&/()\-]{3,}(?:\s.{0,30})?$)"
    r"|(?P<word>(?:ARTICLE|SECTION|CLAUSE|SCHEDULE|ANNEX(?:URE)?|EXHIBIT|APPENDIX|"
    r"Article|Section|Clause|Schedule|Annex(?:ure)?|Exhibit|Appendix|"
    r"ATTACHMENT|Attachment)"
    r"[\s\-‐–—]+(?:\d+[A-Z]?(?:\.\d+)*|[IVXL]+|[A-Z])\b)(?=$|\s*[-‐–—:.]|\s+[A-Z])"
    r")"
)
_LEADER = re.compile(r"(?:\.\s?){4,}\s*(?:\d+|[ivxl]+)$|…{2,}\s*(?:\d+|[ivxl]+)$")
_CONTENTS = re.compile(r"^(?:table of )?contents$|^index$", re.IGNORECASE)
_ENDS_IN_PAGE = re.compile(r"\s(?:\d{1,4}|[ivxl]{1,6})$")
_VERB = re.compile(
    r"\b(?:shall|will|may|must|should|is|are|be|been|agrees?|has|have|not)\b", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?][\"'”)\]]*$")
_ITEM = re.compile(r"^\(?([a-z]{1,2}|[ivx]{1,5}|[1-9]\d?)\)(?=\s)")
_BULLET = re.compile(r"^\s*([-•▪‣●◦○➢·])")
_DOTTED = re.compile(r"^\s*([a-z])\.\s+(?=[A-Z\"“(])")  # "a. The rating is..."
# A bullet drawn from a symbol font: it has no character of its own and shows as a box.
_SYMBOL_BULLET = re.compile(r"^(\s*)[\uf000-\uf0ff](?=\s|$)")
# Words that announce a list.
_ANNOUNCES = re.compile(r"\b(?:following|as follows|as below|as under|listed below)\b", re.IGNORECASE)
_LEAD_LIMIT = 240  # characters kept of each piece of introducing wording
# Bold text longer than this is emphasis inside a clause, not a heading.
_HEADING_LIMIT = 120
_MINOR = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or",
          "the", "to", "with", "upon", "under"}


@dataclass
class Hit:
    id: str
    keyword: str
    start: int  # position in the clause text
    end: int
    item: str = ""  # the list item it falls in, such as "b)"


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
    path: list[str] = field(default_factory=list)  # headings above it, outermost first
    section: str = ""  # number of the section or clause it sits in
    items: list[str] = field(default_factory=list)  # list items holding the hits
    # The wording that introduces the list holding the hits: ``lead`` is what lies
    # before this clause's text, ``lead_spans`` where the rest of it is inside.
    lead: str = ""
    lead_spans: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class _Line:
    page: int
    offset: int  # position in that page's text
    text: str
    number: str = ""
    word: bool = False  # numbered by a word, such as "Appendix 2"
    toc: bool = False
    marked: bool = False  # set in bold or larger type
    lead: str = ""  # bold opening words of an otherwise plain line
    heading: str = ""  # "line": all of it is a heading; "lead": its opening is
    title: str = ""
    item: str = ""


def _lines(pages: list[str]) -> list[_Line]:
    found: list[_Line] = []
    for page_no, page in enumerate(pages, start=1):
        here: list[_Line] = []
        offset = 0
        for text in page.split("\n"):
            if text.strip():
                # One character for one, so keyword positions stay true.
                here.append(_Line(page_no, offset, _SYMBOL_BULLET.sub(r"\1•", text)))
            offset += len(text) + 1
        _mark_contents(here, carried=bool(found) and found[-1].toc and found[-1].page == page_no - 1)
        for line in here:
            match = _NUMBER.match(line.text)
            if match:
                line.number = _number_text(match)
                line.word = bool(match.group("word"))
        found.extend(here)
    return found


def _number_text(match: re.Match) -> str:
    return (match.group("num") or match.group("bare") or match.group("word")).rstrip(".")


def _mark_contents(lines: list[_Line], carried: bool = False) -> None:
    """Flag table-of-contents lines on one page."""
    for line in lines:
        line.toc = bool(_LEADER.search(line.text.strip()))
    title = next((i for i, line in enumerate(lines[:4])
                  if _CONTENTS.match(line.text.strip())), -1 if carried else None)
    if title is None:
        return
    # A page titled "Contents" whose lines mostly end in a page number.
    numbered = [line for line in lines if _ENDS_IN_PAGE.search(line.text.strip())]
    if len(numbered) >= max(3, len(lines) // 2):
        for line in numbered:
            line.toc = True
        return
    # A list of short titles under that title, with no page numbers at all.
    run = []
    for line in lines[title + 1:]:
        text = line.text.strip()
        if len(text) > 90 or text.endswith((".", ";", ",", ":")):
            break
        run.append(line)
    if len(run) >= 5 or (carried and len(run) >= 2 and len(run) == len(lines)):
        if title >= 0:
            lines[title].toc = True
        for line in run:
            line.toc = True


def _body(line: _Line) -> str:
    """The line without its clause number."""
    match = _NUMBER.match(line.text)
    return line.text[match.end():].strip(" .:-–—") if match else line.text.strip()


def _key(text: str) -> str:
    """Letters and digits only, for comparing the same line read two ways."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).lower() if ch.isalnum())


def _apply_styles(lines: list[_Line], styles: list) -> None:
    """Note which lines the PDF sets in bold or larger type than the body."""
    sizes: Counter[float] = Counter()
    bold = total = 0
    pages: list[dict] = []
    for rows in styles:
        found = {}
        for row in rows:
            key = _key(row.text)
            found.setdefault(key, row)
            sizes[row.size] += len(key)
            bold += row.bold * len(key)
            total += len(key)
        pages.append(found)
    if not total:
        return
    body = sizes.most_common(1)[0][0]
    bold_means_little = bold / total > 0.5  # the whole document is set in bold
    for line in lines:
        if line.page > len(pages):
            continue
        found, key = pages[line.page - 1], _key(line.text)
        row = found.get(key)
        if row is None and len(key) >= 12:
            row = next((r for k, r in found.items()
                        if len(k) >= 12 and (k.startswith(key) or key.startswith(k))), None)
        if row is None:
            continue
        line.marked = row.size >= body + 1.5 or (row.bold >= 0.85 and not bold_means_little)
        if not line.marked and not bold_means_little:
            line.lead = row.lead


def _listed(lines: list[_Line], outline: list[str]) -> dict[str, str]:
    """Section numbers and titles the document itself lists."""
    entries: dict[str, str] = {}
    texts = [_LEADER.sub("", line.text.strip()) for line in lines if line.toc]
    for text in texts + [" ".join(title.split()) for title in outline]:
        match = _NUMBER.match(text)
        if not match:
            continue
        number = _number_text(match)
        title = _key(re.sub(r"[\s.…]+(?:\d{1,4}|[ivxl]{1,6})?$", "", text[match.end():]))
        if title:
            entries[number] = title
    return entries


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


def _lead_title(line: _Line) -> str:
    """The bold heading a clause opens with, as in "9.1 Payment. The Buyer..."."""
    want = len(_key(line.lead))
    match = _NUMBER.match(line.text)
    if not match or want < len(_key(match.group())) + 3 or want > _HEADING_LIMIT:
        return ""
    seen = 0
    for position, ch in enumerate(line.text):
        seen += len(_key(ch))
        if seen >= want:
            return line.text[:position + 1].strip()
    return ""


def _find_headings(lines: list[_Line], listed: dict[str, str]) -> bool:
    """Mark the heading lines. True when the document sets its headings apart."""
    styled = sum(1 for line in lines
                 if line.number and not line.toc and (line.marked or _lead_title(line))) >= 3
    # Without numbered headings, a bold line in ordinary capitals can be one;
    # with them it is more likely a table's column titles.
    numbered = styled or bool(listed)
    for index, line in enumerate(lines):
        if line.toc:
            continue
        previous = lines[index - 1].text.strip() if index else ""
        ended = not previous or bool(_SENTENCE_END.search(previous)) or lines[index - 1].marked
        following = lines[index + 1] if index + 1 < len(lines) else None
        text = line.text.strip()
        body = _key(_body(line))
        entry = listed.get(line.number, "") if line.number else ""
        in_list = bool(entry and body and (body.startswith(entry) or entry.startswith(body))
                       and len(body) <= len(entry) + 40)
        # A heading stands alone: nothing, or a new sentence or list, comes after it.
        shaped = _is_title(line) and (line.number or ended) and (
            following is None or following.number or following.toc
            or bool(_ITEM.match(following.text.lstrip()))
            or following.text.lstrip()[:1] in "(\"'“" or following.text.lstrip()[:1].isupper())
        short = len(text) <= _HEADING_LIMIT and not (
            _SENTENCE_END.search(text) and _VERB.search(_body(line)))
        if in_list and len(body) <= len(entry) + 8:
            line.heading = "line"
        elif line.number and line.marked and short and (not line.word or ended):
            line.heading = "line"
        elif line.number and _lead_title(line):
            line.heading, line.title = "lead", _lead_title(line)
        elif line.number and not styled and shaped:
            line.heading = "line"
        elif not line.number:
            capitals = text.isupper() and sum(ch.isalpha() for ch in text) >= 4
            if line.marked and short and not text.endswith((".", ";", ",")) \
                    and not _ITEM.match(text) and len(body) >= 4 \
                    and (capitals or (not numbered and ended and _is_capitalised(text))):
                line.heading = "line"
            elif not styled and shaped:
                line.heading = "line"
        if line.heading == "line":
            line.title = text
    return styled


def _is_capitalised(text: str) -> bool:
    words = [word for word in text.split() if word[0].isalpha()]
    return 0 < len(words) <= 9 and all(
        word[0].isupper() or word.lower() in _MINOR for word in words)


def _parts(number: str) -> tuple[int, ...]:
    return tuple(int(part) for part in number.split(".") if part.isdigit())


def _follows(new: tuple, last: tuple) -> bool:
    """Whether numbering can go from ``last`` to ``new``."""
    if not last:
        return True
    for depth in range(min(len(last), len(new))):
        if new[depth] != last[depth]:
            step = new[depth] - last[depth]
            return 0 < step <= 2 and all(part <= 1 for part in new[depth + 1:])
    return len(new) == len(last) + 1


def _drop_list_numbers(lines: list[_Line], styled: bool) -> None:
    """Unset numbers that belong to a list or a wrapped sentence, not a clause."""
    top_headed = styled and any(
        line.heading and not line.word and len(_parts(line.number)) == 1 and line.marked
        for line in lines)
    last: tuple[int, ...] = ()
    for index, line in enumerate(lines):
        if not line.number or line.toc:
            continue
        if line.word:
            wrapped = index and not _SENTENCE_END.search(lines[index - 1].text.strip())
            if not line.heading and wrapped:
                line.number = ""
            elif line.heading:
                last = ()
            continue
        new = _parts(line.number)
        if not line.heading:
            previous = lines[index - 1] if index else None
            ended = previous is None or bool(previous.heading)                 or previous.text.rstrip().endswith((".", ";", ":", "!", "?"))
            if len(new) == 1:
                fits = not top_headed and _follows(new, last)
            elif styled:
                fits = not last or new[0] == last[0] or _follows(new, last)
            else:
                # "6.2" after a finished sentence is a clause even if numbering
                # restarts; in mid-sentence it must at least be in order.
                fits = ended or _follows(new, last)
            if not fits:
                line.number = ""
                continue
        last = new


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

    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if line.toc:
            close()
            segments.append(([line], RULE_TOC))
            continue
        if line.heading == "line":
            close()
            heading = [line]
            # A long heading wraps onto a second line set the same way.
            while line.marked and len(heading[-1].text) >= 55 and index < len(lines):
                more = lines[index]
                if more.number or more.toc or not more.marked or len(more.text) > 80:
                    break
                heading.append(more)
                index += 1
            line.title = " ".join(part.text.strip() for part in heading)
            segments.append((heading, RULE_HEADING))
            continue
        ended = not current or bool(_SENTENCE_END.search(current[-1].text.strip()))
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


class _Place:
    """Where in the document the reading has got to."""

    def __init__(self, keeps_titles: bool) -> None:
        self.part = ""  # an appendix, schedule or article
        self.open: list[tuple[tuple[int, ...], str]] = []  # numbered headings
        self.title = ""  # an unnumbered heading
        self.number = ""
        # Where headings carry no numbers, a new clause number keeps the title.
        self.keeps_titles = keeps_titles

    def _above(self, new: tuple) -> None:
        self.open = [(parts, title) for parts, title in self.open
                     if len(parts) < len(new) and new[:len(parts)] == parts]

    def enter(self, line: _Line) -> list[str]:
        """Move to ``line`` and return the headings above it."""
        if not line.number:
            if line.heading:
                above = self.path(title=False)
                self.title = line.title
                return above
            return self.path()
        self.number = line.number
        if line.word:
            self.part, self.open, self.title = "", [], ""
            if line.heading:
                self.part = line.title
                return []
            return self.path()
        new = _parts(line.number)
        self._above(new)
        if not self.keeps_titles:
            self.title = ""
        above = self.path()
        if line.heading:
            self.open.append((new, line.title))
        return above

    def path(self, title: bool = True) -> list[str]:
        found = [self.part] + [name for _, name in self.open]
        if self.keeps_titles:
            found.insert(1, self.title if title else "")
        elif title:
            found.append(self.title)
        return [name for name in found if name]


def _marker(line: _Line) -> tuple[str, str]:
    """The kind and value of the list marker a line opens with, or two blanks."""
    bullet = _BULLET.match(line.text)
    if bullet:
        return "bullet " + bullet.group(1), ""
    dotted = _DOTTED.match(line.text)
    if dotted:
        return "dotted", dotted.group(1)
    match = _ITEM.match(line.text.lstrip())
    if not match:
        return "", ""
    value = match.group(1)
    if value.isdigit():
        return "number", value
    return ("roman" if set(value) <= set("ivx") else "letter"), value


def _announces(text: str) -> bool:
    """Whether wording sets up a list to follow."""
    return bool(text.endswith((":", ",", "-", "–")) or _ANNOUNCES.search(text[-_LEAD_LIMIT:])
                # An unfinished sentence; a long run without a full stop is a table.
                or (len(text) <= _LEAD_LIMIT and _VERB.search(text)
                    and not text.endswith((".", "!", "?", ";"))))


def _sentence_start(lines: list[_Line], end: int) -> int:
    """The first line of the sentence that line ``end - 1`` belongs to."""
    start = end - 1
    while start and not _SENTENCE_END.search(lines[start - 1].text.strip()):
        start -= 1
    return start


def _opening(lines: list[_Line]) -> list[_Line]:
    """The words at the end of ``lines`` that announce a list, if any do."""
    if not lines:
        return []
    start = _sentence_start(lines, len(lines))
    # "...under the following conditions. Socket welds shall not be used." then
    # the list: the announcement is one sentence back.
    if start and not _ANNOUNCES.search(" ".join(line.text for line in lines[start:])):
        before = _sentence_start(lines, start)
        if _ANNOUNCES.search(" ".join(line.text for line in lines[before:start])):
            start = before
    found = lines[start:]
    last = lines[-1].text.strip()
    if len(" ".join(line.text for line in found)) > _LEAD_LIMIT and last.endswith(":") and last[:1].isupper():
        found = lines[-1:]  # "Notes:" under a table: the table is not part of it
    return found if _announces(" ".join(line.text for line in found).rstrip()) else []


def _introductions(lines: list[_Line]) -> list[list[list[_Line]]]:
    """For each line, the wording that introduces it, outermost first.

    A list can hang several deep: "The Supplier shall provide the following:",
    then "g) Other documents", then bullets. A list may also run over many
    pages, far from the words that give its entries their effect.
    """
    found: list[list[list[_Line]]] = []
    open_: list[tuple[str, str, list[_Line]]] = []  # (kind, value, its own words)
    prose: list[_Line] = []  # since the last number or heading, outside any list
    previous = ""
    for line in lines:
        if line.toc:
            found.append([])
            continue
        # "1." after a colon is a list entry, not the next clause.
        numbered_entry = bool(
            line.number and not line.heading and not line.word and len(_parts(line.number)) == 1
            and (any(kind == "point" for kind, _, _ in open_) or previous.endswith(":")))
        previous = line.text.rstrip()
        if line.heading or (line.number and not numbered_entry):
            open_ = []
            prose = [] if line.heading == "line" else [line]
            found.append([])
            continue
        kind, value = ("point", line.number) if numbered_entry else _marker(line)
        if not kind:
            if open_:
                found.append([words for _, _, words in open_[:-1]])
                open_[-1][2].append(line)
            else:
                prose.append(line)
                found.append([])
            continue
        if kind == "roman" and len(value) == 1 and any(   # "i)" after "h)" is a letter
                k == "letter" and len(v) == 1 and ord(v) + 1 == ord(value) for k, v, _ in open_):
            kind = "letter"
        kinds = [k for k, _, _ in open_]
        if kind in kinds:
            del open_[kinds.index(kind):]
        elif not open_:
            opening = _opening(prose)
            if opening:
                open_.append(("opening", "", list(opening)))
        found.append([words for _, _, words in open_])
        open_.append((kind, value, [line]))
        prose = []
    return found


def _joined(lines: list[_Line]) -> str:
    text = " ".join(" ".join(_BULLET.sub("", line.text).split()) for line in lines)
    return text if len(text) <= _LEAD_LIMIT else "…" + text[-_LEAD_LIMIT:]


def build_clauses(doc_id: str, pages: list[str], matches: list,
                  styles: list | None = None, outline: list[str] | None = None,
                  every: bool = False) -> list[Clause]:
    """The clauses that contain at least one of ``matches``, in document order.

    With ``every``, all clauses are returned, whether or not they have a match.

    ``styles`` (each page's line formatting) and ``outline`` (bookmark titles)
    make the headings far more reliable; without them only line shape is used.
    """
    lines = _lines(pages)
    _apply_styles(lines, styles or [])
    listed = _listed(lines, outline or [])
    styled = _find_headings(lines, listed)
    _drop_list_numbers(lines, styled)

    place = _Place(keeps_titles=not any(
        line.heading and line.number and not line.word for line in lines))
    clauses: list[Clause] = []
    spots: dict[int, list[tuple[int, int, int, int, str]]] = {}  # page -> line spans
    item = ""
    introduced = _introductions(lines)
    where = {id(line): number for number, line in enumerate(lines)}
    begins: list[int] = []  # each clause's first line
    positions: dict[int, int] = {}  # line number -> where it sits in its clause
    for segment, rule in _segments(lines):
        text = " ".join(line.text for line in segment)
        first = segment[0]
        if rule == RULE_TOC:
            path = []
        else:
            path = place.enter(first)
            if first.number or first.heading:
                item = ""
            if first.heading == "lead":
                path = path + [first.title]
        index = len(clauses)
        begins.append(where[id(first)])
        position = 0
        for line in segment:
            marker = _ITEM.match(line.text)
            if marker:
                item = marker.group(1) + ")"
            spots.setdefault(line.page, []).append(
                (line.offset, line.offset + len(line.text), index, position,
                 "" if rule else item, where[id(line)]))
            positions[where[id(line)]] = position
            position += len(line.text) + 1
        clauses.append(Clause(
            id="", doc_id=doc_id, number=first.number,
            heading=path[-1] if path else "", path=path,
            section="" if rule == RULE_TOC else place.number,
            page=first.page, text=text, rule=rule))

    leads: dict[int, dict[int, list[_Line]]] = {}  # clause -> first line -> words
    for match in matches:
        for begin, finish, index, position, item, at in spots.get(match.page_no, []):
            if begin <= match.offset < finish:
                clause = clauses[index]
                start = position + match.offset - begin
                end = min(len(clause.text), start + len(match.matched_form))
                if not clause.hits:
                    clause.page = match.page_no
                clause.hits.append(Hit(match.occurrence_id, match.keyword, start, end, item))
                if item and item not in clause.items:
                    clause.items.append(item)
                for words in introduced[at]:
                    leads.setdefault(index, {})[where[id(words[0])]] = words
                break
    for index, wanted in leads.items():
        clause = clauses[index]
        if clause.rule:
            continue
        outside = []
        for start, words in sorted(wanted.items()):
            if start < begins[index]:
                outside.append(_joined(words))
            else:
                end = where[id(words[-1])]
                clause.lead_spans.append(
                    (positions[start], min(len(clause.text), positions.get(end, positions[start])
                                           + len(words[-1].text))))
        clause.lead = " › ".join(outside)

    used = [clause for clause in clauses if every or clause.hits]
    for number, clause in enumerate(used, start=1):
        clause.id = f"{doc_id}~{number}"
    return used
