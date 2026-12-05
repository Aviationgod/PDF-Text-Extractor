"""Data contracts shared by every pipeline stage.

This module holds dataclasses ONLY. No stage may import another stage; each stage
imports from here instead, and passes these objects along.

Rules of the house:
  * No I/O, no parsing, no matching logic, no imports beyond ``dataclasses``.
  * Anything a later stage needs to know about an earlier stage's work is a field
    here, not an attribute chased off a live object (no PyMuPDF page handles, no
    open files, no regex objects).
"""

from __future__ import annotations

from dataclasses import dataclass, field

# --- constants shared by the stages (plain strings, not enums, so they survive
# --- JSON dumps and CSV round-trips unchanged) ----------------------------

# How a page's text was obtained.
SOURCE_NATIVE = "native"
SOURCE_OCR = "ocr"
SOURCE_EMPTY = "empty"

# Keyword matching modes produced by src/keywords/parser.py.
MODE_EXACT = "exact"          # bare word    -> word-boundary match
MODE_PHRASE = "phrase"        # "quoted text" -> flexible-whitespace phrase
MODE_FUZZY = "fuzzy"          # ~word        -> rapidfuzz partial_ratio
MODE_REGEX = "regex"          # /pattern/    -> compiled regex
MODE_SUBSTRING = "substring"  # %word        -> literal text, no word edges
MODE_ANY = "any"              # a | b | c    -> whichever alternative matches
MODE_PROXIMITY = "proximity"  # a ~N b       -> both terms, close together

MODES = (
    MODE_EXACT,
    MODE_PHRASE,
    MODE_FUZZY,
    MODE_REGEX,
    MODE_SUBSTRING,
    MODE_ANY,
    MODE_PROXIMITY,
)


@dataclass(frozen=True)
class Keyword:
    """One match rule, produced by ``parse_keywords`` and consumed by the engine.

    ``raw`` is exactly what the user typed (quote, tilde, ``%``, ``!`` and
    ``|`` markers included) so the report can echo the keywords file.
    ``normalized`` is ``normalize(raw)`` for every mode except regex, where it
    is the pattern source text as typed (regex syntax must not be normalized);
    for ``any`` it is the alternatives joined with `` | ``, and for
    ``proximity`` the two terms around ``~distance``. ``threshold`` is a
    rapidfuzz score in the 0-100 range; it is only meaningful for
    ``MODE_FUZZY``.

    ``exclude`` marks an EXCLUSION rule: instead of reporting hits it removes
    every page it matches from the whole run, and the document's warnings name
    the rule that dropped the page. ``alternatives`` holds the parts of
    ``a | b | c`` (each parsed as a rule of its own), ``left``/``right`` the
    two terms of ``a ~N b``, and ``distance`` the most words allowed between
    them.
    """

    raw: str
    normalized: str
    mode: str
    threshold: float = 0.0
    exclude: bool = False
    alternatives: tuple["Keyword", ...] = ()
    left: "Keyword | None" = None
    right: "Keyword | None" = None
    distance: int = 0


@dataclass
class PageText:
    """One page of normalized text ready for matching.

    ``doc_id`` is a stable, filesystem-safe id derived from the PDF path (used
    for JSON/CSV naming). ``page_no`` is 1-based. ``text`` is already cleaned
    and normalized with the SAME function used for keywords, so a substring
    search in ``text`` is a valid normalized-space search.
    """

    doc_id: str
    page_no: int
    text: str
    char_count: int
    source: str = SOURCE_NATIVE
    # The cleaned page text BEFORE normalization. ``Match.offset`` indexes
    # this string, and ``Match.context`` is cut from it, so a human reads
    # the same characters the PDF shows (ligatures intact), not the
    # lowered, de-hyphenated matching form.
    original: str = ""


@dataclass(frozen=True)
class LineStyle:
    """How one visual line of a page is set, as read from the PDF."""

    text: str
    size: float  # largest-share font size, in points
    bold: float  # share of the letters set in bold, 0 to 1
    lead: str = ""  # the bold words the line opens with, if only it opens bold


@dataclass
class LoadedPdf:
    """One PDF's raw pages, as read by ``src/ingest/loader.py``.

    ``pages`` are raw page strings in reading order, one per page, unmodified
    apart from what reading forced (``""`` for a page with no text layer).
    Cleaning, normalizing and OCR routing happen later, in
    ``src/extract/text.py``, which turns these into ``PageText`` objects.
    """

    doc_id: str
    path: str
    page_count: int = 0
    pages: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    # Per page, the formatting of each line; empty when it could not be read.
    styles: list[list[LineStyle]] = field(default_factory=list)
    outline: list[str] = field(default_factory=list)  # bookmark titles

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class Match:
    """A single hit.

    ``offset`` is a 0-based index into the ORIGINAL (pre-normalization) page
    text, so a human can locate it in the PDF. ``matched_form`` is the literal
    text that was found, ``score`` is 100.0 for exact/phrase/regex and the
    rapidfuzz score for fuzzy. ``context`` is the window of original text
    around the hit, built by the engine.
    """

    keyword: str
    doc_id: str
    page_no: int
    offset: int
    matched_form: str
    score: float
    context: str
    # Unique within a run; assigned by the engine. ``passage`` is the wider
    # text around the hit, with the hit itself wrapped in [[ ]], used by the
    # AI relevance filter in ``src/classify/``.
    occurrence_id: str = ""
    passage: str = ""


@dataclass
class DocResult:
    """Everything that happened to one PDF.

    A failed document is still a ``DocResult``: ``error`` is set and ``warnings``
    carries whatever the loader had to say. Nothing in the pipeline raises on a
    bad PDF; it always lands here.
    """

    doc_id: str
    path: str
    page_count: int = 0
    page_char_counts: list[int] = field(default_factory=list)
    matches: list[Match] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    # Cleaned page text, one string per page; AI Mode rebuilds clauses from it.
    page_texts: list[str] = field(default_factory=list)
    # Formatting and bookmarks, used to find the headings.
    line_styles: list[list[LineStyle]] = field(default_factory=list)
    outline: list[str] = field(default_factory=list)


@dataclass
class RunResult:
    """Everything that happened to one run."""

    tool_version: str
    input_dir: str
    started_at: str
    finished_at: str
    keywords: list[Keyword] = field(default_factory=list)
    docs: list[DocResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    settings: dict = field(default_factory=dict)
