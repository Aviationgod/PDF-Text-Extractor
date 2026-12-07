"""Decide from the wording whether a keyword is used as a contract term.

Each keyword hit is judged in the sentence that holds it:

  1. What part does the keyword play there? A word that only appears in the
     title of a referenced document, or in an example, is not what the sentence
     is about.
  2. Does the sentence bind anyone? Drafting words such as "shall", "must not",
     "may" or "means" show that it does, and which kind of term it is.
  3. If not, does it sit in a list introduced by words that do?

A clause takes the best answer among its hits. Anything doubtful is shown to
the reader rather than set aside. Every answer says which words decided it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.contract import review
from src.contract.clauses import Clause

MODEL = "language rules"

_PARTY = (
    r"Supplier|Sub-?Supplier|Contractor|Sub-?Contractor|Vendor|Sub-?Vendor|Seller|Buyer|Purchaser|"
    r"Owner|Client|Company|Employer|Consultant|Engineer|Manufacturer|Licensor|Licensee|"
    r"Lessor|Lessee|Landlord|Tenant|Customer|Provider|Bidder|Distributor|Agent|Part(?:y|ies)"
)
# A party with the capitalised words that name it: "Package Supplier", "DEC".
_NAMED = re.compile(
    r"\b(?:(?:[A-Z][\w&-]*|either|neither|each|both)\s+){0,3}?(?i:%s)\b" % _PARTY)
_ACRONYM = re.compile(r"\b[A-Z]{3,6}\b")

# Strongest first: the first pattern found in a sentence names the term.
_BINDING = [(kind, re.compile(pattern, re.I)) for kind, pattern in (
    ("PROHIBITION", r"\b(?:shall|must|will|may|should|can)\s*(?:not|never)\b|\bcannot\b|"
                    r"\bin no event\b|\bunder no circumstances\b|\bprohibited\b|"
                    r"\bnot (?:be )?(?:permitted|allowed|acceptable|accepted)\b|"
                    r"\bno [\w-]+(?: [\w-]+){0,3}? (?:shall|may|will)\b"),
    ("RIGHT", r"\b(?:shall|will) (?:have the right|be entitled)\b|\b(?:is|are) entitled\b|"
              r"\b(?:has|have|reserves?) the right\b|\breserves? the right\b|\bat its (?:sole )?(?:option|discretion)\b"),
    ("DEFINITION", r"\bshall mean\b|\bmeans\b(?!\s+of\b)(?<!by means)|\b(?:is|are) defined as\b|"
                   r"\bhas the meaning\b|\bshall (?:be )?(?:construed|deemed|interpreted)\b"),
    ("OBLIGATION", r"\bshall\b|\bmust\b|\b(?:is|are) (?:required|obliged|bound|liable|responsible)\b|"
                   r"\b(?:agrees?|undertakes?) (?:to|that)\b|"
                   r"\b(?:warrants|represents|covenants|indemnifies|acknowledges|grants)\b|"
                   r"\b(?:is|are) to be\b|\bto be (?:provided|supplied|furnished|submitted|considered|"
                   r"included|ensured|followed|approved|installed|tested)\b"),
    ("OBLIGATION", r"\b(?:%s)\s+to\s+(?:also\s+)?(?:provide|supply|design|furnish|submit|ensure|"
                   r"include|consider|confirm|verify|perform|carry|prepare|check|install|test|"
                   r"co-?ordinate|obtain|select|indicate|maintain|deliver|review|approve|notify|"
                   r"comply|be responsible)\b" % _PARTY),
    ("DEFINITION", r"[\"”]\s*(?:represents?|refers? to|stands? for|denotes?)\b"),
    ("RIGHT", r"\bmay\b"),
    ("OBLIGATION", r"\b(?:will|should)\b|\b(?:is|are) required\b|\brequired to\b|\bmandatory\b|"
                   r"\bsubject to\b|\bprovided that\b"),
)]
_PAYMENT = re.compile(r"\b(?:pay|paid|payable|payments?|invoices?|price|fees?)\b", re.I)
_LIABILITY = re.compile(r"\b(?:liable|liability|liabilities|indemnif\w+|damages|penalt\w+)\b", re.I)
# "This document describes how..." talks about the paper, not about anyone's duty.
_ABOUT_ITSELF = re.compile(
    r"^\W*(?:this|the present) (?:document|specification|guide|section|standard|report)\b"
    r"[^.]{0,40}?\b(?:describes|explains|gives|outlines|summari[sz]es|is intended)\b", re.I)

_ITEM = r"(?:\(?(?:[a-z]{1,2}|[ivx]{1,5}|[1-9]\d?)\)|[\uf000-\uf0ff•▪‣●◦])"
# Sentences end at . ; or : before a new start, and every list item starts one.
_BREAK = re.compile(r"(?<=[.;])\s+(?=[A-Z\"“(\uf000-\uf0ff•▪])|\s+(?=%s\s)" % _ITEM)
_NOT_AN_END = re.compile(r"\b(?:e\.g|i\.e|etc|viz|no|nos|sr|fig|min|max|approx|incl|ref|dia|vs|cl)\.$", re.I)

_QUOTED = re.compile(r"[“\"‘]([^“”\"‘’]{4,200})[”\"’]")
_CODE = r"\(?\b[A-Z]{2,}(?:[-‐–/ ]\s?[A-Z0-9]{2,}){2,}\)?"
_REFERS = re.compile(r"\b(?:refer(?:red)?(?: to)?|see|as per|in accordance with|conform(?:ing)? to)\b", re.I)
_EXAMPLE = re.compile(r"(?:\be\.g\.?|\b(?:such as|for example|for instance)\b),?", re.I)
# The cells of a responsibility or applicability table.
_CELL = re.compile(r"(?<!\S)(?:R|NR|NA|N/A|YES|NO|X|Y|N)(?![\w/])")
_STARTS_ITEM = re.compile(r"\s*%s\s" % _ITEM)
_SMALL = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the",
          "to", "with", "&", "-", "–", "/"}


@dataclass
class _Sentence:
    start: int
    end: int
    text: str


def sentences(text: str) -> list[_Sentence]:
    found: list[_Sentence] = []
    start = 0
    for match in _BREAK.finditer(text):
        if _NOT_AN_END.search(text[start:match.start()]):
            continue
        found.append(_Sentence(start, match.start(), text[start:match.start()]))
        start = match.end()
    found.append(_Sentence(start, len(text), text[start:]))
    return found


def _looks_like_title(words: str) -> bool:
    significant = [w for w in re.split(r"\s+", words.strip()) if w.lower() not in _SMALL and w[:1].isalpha()]
    return len(significant) >= 2 and sum(w[0].isupper() for w in significant) >= 0.8 * len(significant)


def _in_title(sentence: str, start: int, end: int) -> bool:
    """Whether the hit is only part of the name of a document being referred to."""
    for match in _QUOTED.finditer(sentence):
        if match.start(1) <= start and end <= match.end(1) and _looks_like_title(match.group(1)):
            return True
    # An unquoted title: "refer Design Basis for Control Systems (ABC-ENG-SPC-001)".
    for refer in _REFERS.finditer(sentence):
        code = re.compile(_CODE).search(sentence, refer.end())
        if code and refer.end() <= start and end <= code.end() and code.start() - refer.end() <= 160:
            if _looks_like_title(sentence[refer.end():code.start()].strip(" “\"(,")):
                return True
    return False


def _in_example(sentence: str, start: int) -> bool:
    for match in _EXAMPLE.finditer(sentence):
        if match.end() > start:
            break
        between = sentence[match.end():start]
        opened = sentence[:match.start()].count("(") > sentence[:match.start()].count(")")
        if opened:  # "(e.g. ...)" ends with its bracket
            if ")" not in between:
                return True
        elif len(between) <= 120 and not re.search(r"[.;:)]\s|\b(?:shall|must|will|may)\b", between):
            return True
    return False


def _binding(sentence: str):
    if _ABOUT_ITSELF.search(sentence):
        return None
    for kind, pattern in _BINDING:
        match = pattern.search(sentence)
        if match:
            if kind in ("OBLIGATION", "PROHIBITION"):
                if _LIABILITY.search(sentence):
                    kind = "LIABILITY"
                elif kind == "OBLIGATION" and _PAYMENT.search(sentence):
                    kind = "PAYMENT"
            return kind, match
    return None


def _who(sentence: str, match: re.Match) -> str:
    """The party the binding words apply to, only when the sentence names one."""
    opens = _NAMED.match(match.group())
    before = sentence[:match.start() + (opens.end() if opens else 0)]
    # Drop an opening condition: "If the Buyer cancels, the Seller shall ...".
    if re.match(r"^\W*(?:%s\s+)?(?:if|in case|where|when|unless|upon|on|in the event)\b" % _ITEM,
                before, re.I) and "," in before:
        before = before[before.rindex(",") + 1:]
    named = list(_NAMED.finditer(before))
    if named:
        return _tidy(named[-1].group())
    by = re.search(r"\bby\s+(?:the\s+)?(%s|%s)" % (_NAMED.pattern, r"[A-Z]{3,6}\b"), sentence[match.end():])
    if by:
        return _tidy(by.group(1))
    last = before.rstrip().split(" ")[-1] if before.strip() else ""
    return last if _ACRONYM.fullmatch(last) and not before.isupper() else ""


def _tidy(name: str) -> str:
    # Whatever precedes "the" is not part of the name: "Coupling half The Seller".
    name = re.sub(r"^.*\bthe\s+|^(?:a|an|all|any)\s+", "", " ".join(name.split()), flags=re.I)
    shouted = name.isupper() and (" " in name or len(name) > 6)  # not "DEC"
    return name.title() if shouted else name[:1].upper() + name[1:]


def _lead_in(parts: list[_Sentence], index: int):
    """The words introducing the list that sentence ``index`` is part of."""
    if not _STARTS_ITEM.match(parts[index].text):
        return None
    for earlier in reversed(parts[:index]):
        text = earlier.text.strip()
        if text.endswith(":") or re.search(r"\b(?:following|as below|as under)\b", text, re.I):
            return _binding(text)
    return None


def _words(match: re.Match, sentence: str) -> str:
    """The deciding words with the one that follows, as in "shall provide"."""
    found = match.group()
    opens = _NAMED.match(found)
    if opens:
        found = found[opens.end():]
    after = re.match(r"\s+(?:be\s+|not\s+)*[\w-]+", sentence[match.end():])
    return " ".join((found + (after.group() if after and not opens else "")).split())


def _judge_hit(clause: Clause, parts: list[_Sentence], start: int, end: int) -> dict:
    index = next((n for n, part in enumerate(parts) if start < part.end), len(parts) - 1)
    sentence = parts[index].text
    at, to = start - parts[index].start, end - parts[index].start

    binding = _binding(sentence)
    if _in_title(sentence, at, to):
        if not binding:
            return _answer(review.MENTION, why="The keyword is only part of the name of a referenced document.")
        # Still a requirement: "shall match the “Piping Material Specification”".
        kind, match = binding
        answer = _answer(review.TERM, kind, _who(sentence, match),
                         f"“{_words(match, sentence)}” is a requirement; the keyword is in the name "
                         "of the document it points to.")
        return {**answer, "settled": True}  # plain enough that no AI need be asked
    if binding:
        kind, match = binding
        who = _who(sentence, match)
        words = _words(match, sentence)
        if _in_example(sentence, at):
            return _answer(review.UNCERTAIN, kind, who,
                           f"“{words}” binds this sentence, but the keyword appears only in an example.")
        why = f"“{words}” applies to {who}." if who else f"“{words}” makes this sentence binding."
        return _answer(review.TERM, kind, who, why)

    introduced = _lead_in(parts, index)
    if introduced:
        kind, match = introduced
        return _answer(review.TERM, kind, why=f"Listed under wording that says “{match.group()}”.")
    if _ABOUT_ITSELF.search(sentence):
        return _answer(review.MENTION, why="The sentence describes the document itself.")
    # A list entry takes its effect from the words introducing the list, which
    # may lie before this clause's text or earlier within it.
    introducing = [clause.lead] if clause.lead else []
    introducing += [clause.text[a:b] for a, b in clause.lead_spans if b <= start]
    if introducing:
        above = _binding(" ".join(introducing))
        if above:
            return _answer(review.TERM, above[0],
                           why=f"Listed under wording that says “{above[1].group()}”.")
        return _answer(review.UNCERTAIN,
                       why="A list entry: check the words that introduce the list.")
    if len(_CELL.findall(sentence)) >= 3:
        return _answer(review.UNCERTAIN, why="A table entry: its columns may set a requirement.")
    # A list item or continuation may borrow its force from words elsewhere.
    elsewhere = _binding(clause.text)
    if elsewhere and (_STARTS_ITEM.match(sentence) or not re.search(r"[.:]\s*$", sentence)):
        return _answer(review.UNCERTAIN, elsewhere[0],
                       why="This line has no binding word of its own, but others in the clause do.")
    if _STARTS_ITEM.match(sentence):
        return _answer(review.UNCERTAIN,
                       why="A list entry: check the words that introduce the list.")
    return _answer(review.MENTION, why="No binding wording in this sentence.")


def _answer(verdict: str, kind: str = "NONE", who: str = "", why: str = "") -> dict:
    return {"verdict": verdict, "type": kind, "binds": who, "summary": why, "model": MODEL}


_RANK = {review.TERM: 2, review.UNCERTAIN: 1, review.MENTION: 0}


def judge(clause: Clause) -> dict:
    parts = sentences(clause.text)
    answers = [_judge_hit(clause, parts, hit.start, hit.end) for hit in clause.hits]
    # A use of the keyword in its own right outranks one inside a document's name.
    best = max(answers, key=lambda a: (_RANK[a["verdict"]], not a.get("settled"), bool(a["binds"])))
    doubtful = [a for a in answers if a["verdict"] == review.UNCERTAIN]
    if best.get("settled") and doubtful:  # another use still needs a reader
        return {**doubtful[0], "points_to_document": True}
    return best


def analyse(clauses: list[Clause]) -> dict[str, dict]:
    """Verdicts for every clause that no earlier rule has already set aside."""
    return {clause.id: judge(clause) for clause in clauses if not clause.rule}


def binds(sentence: str) -> bool:
    """Whether a sentence has binding wording of its own."""
    return _binding(sentence) is not None


def named_parties(texts, limit: int = 6) -> list[str]:
    """The parties a contract names most often, as it writes them."""
    spellings: dict[str, dict[str, int]] = {}
    for text in texts:
        for found in _NAMED.finditer(text):
            name = _tidy(found.group())
            if not re.search(r"\bpart(?:y|ies)$", name, re.I):  # "the parties" names nobody
                seen = spellings.setdefault(name.lower(), {})
                seen[name] = seen.get(name, 0) + 1
    ranked = sorted(spellings.values(), key=lambda seen: -sum(seen.values()))
    # Spelled two ways ("Package Supplier", "Package supplier"): keep the commoner.
    return [max(seen, key=seen.get) for seen in ranked if sum(seen.values()) >= 2][:limit]
