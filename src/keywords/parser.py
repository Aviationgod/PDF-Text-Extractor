"""Read ``input/keywords.txt`` into ``Keyword`` rules.

One rule per non-empty line; blank lines and ``#`` comments are skipped. The
line is read in this order:

    hydrogen                    exact      -- whole word, any case
    "hydrogen storage"          phrase     -- the words in this order
    %hydrogen                   substring  -- literal text, no word edges
    ~hydrogen                   fuzzy      -- rapidfuzz partial_ratio
    ~"hydrogen storage"         fuzzy      -- the same, over a phrase
    hydrogen ~5 storage         proximity  -- both terms within 5 words
    hydrogen | H2 | "fuel cell" any        -- whichever alternative matches
    /hydro[a-z]+/               regex      -- Python regex, NORMALIZED text
    !hydrogenated               exclusion  -- drop every page it matches
    !/hydro[a-z]+/              exclusion  -- drop pages its regex matches

Only double quotes (straight or curly) mark a phrase, so ``don't`` is an exact
keyword. A trailing `` # note`` is a comment on every form except a regex. An
alternative is `` | `` (spaces on both sides) and a proximity rule is
``term ~N term``: inside either, a word or a ``"phrase"`` is allowed.

A line starting with ``!`` is an EXCLUSION, not a keyword: a page that matches
it reports no hits from any other rule, and the document's warnings name the
rule that excluded the page. A malformed line is a config error and raises
``ValueError`` naming the file line -- unlike a bad PDF, it should be loud.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from src.keywords.normalize import normalize
from src.models import (
    MODE_ANY,
    MODE_EXACT,
    MODE_FUZZY,
    MODE_PHRASE,
    MODE_PROXIMITY,
    MODE_REGEX,
    MODE_SUBSTRING,
    Keyword,
)

# Opening quote -> matching closing quote. Only the double-quote family marks
# a phrase: \"...\" and the curly variants Word and PDFs produce.
_QUOTES = {
    '"': '"',
    "\u201c": "\u201d",  # “ ”
    "\u201e": "\u201d",  # „ ”
}

# ``term ~5 term``: one to four digits, with whitespace on both sides so a
# fuzzy rule (``~word``) can never be mistaken for a proximity rule. The end
# of the line is allowed so ``hydrogen ~5`` can be reported as incomplete.
_PROXIMITY = re.compile(r"\s+~\s*(\d{1,4})(?:\s+|$)")

# A ``~`` followed by a digit is almost certainly misplaced proximity syntax
# (``~5 hydrogen``), not a fuzzy keyword: say so instead of matching "5".
_TILDE_NUMBER = re.compile(r"^~\s*\d")

# A ``~`` between spaces is neither a fuzzy prefix nor ``~N``: a likely typo
# of ``~5``, which would otherwise become a keyword containing a tilde.
_LOOSE_TILDE = re.compile(r"\s~\s")


def _read_body(where: str, body: str, warnings: list[str]) -> tuple[str, bool]:
    """Return ``(inner_text, was_quoted)`` for a line's body."""
    body = body.strip()
    if len(body) >= 2 and body[0] in _QUOTES and body[-1] == _QUOTES[body[0]]:
        return body[1:-1], True
    if body and body[0] in _QUOTES:
        warnings.append(f"{where}: unbalanced quote, read as plain text ({body!r})")
        return body[1:], False
    return body, False


def _cut_comment(line: str) -> str:
    """Drop a trailing `` # comment`` that is outside double quotes."""
    quoted = False
    for index, char in enumerate(line):
        if char in _QUOTES:
            quoted = not quoted
        elif char == "#" and not quoted and (index == 0 or line[index - 1].isspace()):
            return line[:index]
    return line


def _is_separator(body: str, index: int) -> bool:
    """True when the pipe at ``index`` separates alternatives.

    Whitespace (or the edge of the line) on each side: ``a|b`` is one word,
    while ``a | b``, ``a |`` and ``| b`` are alternatives, so a forgotten
    part is an empty-alternative error rather than a literal pipe search.
    """
    before = index == 0 or body[index - 1].isspace()
    after = index == len(body) - 1 or body[index + 1].isspace()
    return before and after


def _split_alternatives(body: str) -> list[str]:
    """Split on `` | `` outside double quotes (a phrase may contain a pipe)."""
    parts: list[str] = []
    start = 0
    closing = ""
    index = 0
    while index < len(body):
        char = body[index]
        if closing:
            if char == closing:
                closing = ""
        elif char in _QUOTES:
            closing = _QUOTES[char]
        elif char == "|" and _is_separator(body, index):
            parts.append(body[start:index].strip())
            start = index + 1
        index += 1
    parts.append(body[start:].strip())
    return parts


def _parse_regex(body: str, where: str) -> Keyword:
    """A whole-body ``/pattern/`` rule, checked now so a run never meets it."""
    pattern = body[1:-1]
    if not pattern.strip():
        raise ValueError(f"{where}: empty regex pattern")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"{where}: invalid regex {pattern!r}: {exc}") from exc
    return Keyword(raw=body, normalized=pattern, mode=MODE_REGEX)


def _parse_simple(
    body: str,
    where: str,
    fuzzy_threshold: float,
    warnings: list[str],
) -> Keyword | None:
    """One rule with no ``|`` or ``~N`` of its own: regex, fuzzy, substring, word."""
    if len(body) >= 2 and body.startswith("/") and body.endswith("/"):
        return _parse_regex(body, where)

    if _TILDE_NUMBER.match(body):
        raise ValueError(
            f"{where}: {body.split()[0]!r} looks like proximity; write "
            "'term ~N term' with spaces around it"
        )

    body = _cut_comment(body).strip()
    if not body:
        return None

    if _LOOSE_TILDE.search(body):
        raise ValueError(
            f"{where}: a '~' inside a rule must be '~N' (proximity); "
            "put '~' at the start of the line for a fuzzy rule"
        )

    # --- %substring: literal text, deliberately no word boundaries ------
    if body.startswith("%"):
        inner, _ = _read_body(where, body[1:].strip(), warnings)
        if not inner.strip():
            raise ValueError(f"{where}: '%' needs text after it")
        normalized = normalize(inner)
        if not normalized:
            warnings.append(f"{where}: nothing left to match, ignored ({body!r})")
            return None
        return Keyword(raw=body, normalized=normalized, mode=MODE_SUBSTRING)

    # --- ~fuzzy ---------------------------------------------------------
    if body.startswith("~"):
        rest = body[1:].strip()
        if not rest:
            raise ValueError(f"{where}: '~' needs a word or a \"phrase\" after it")
        inner, _ = _read_body(where, rest, warnings)
        normalized = normalize(inner)
        if not normalized:
            warnings.append(f"{where}: nothing left to match, ignored ({body!r})")
            return None
        return Keyword(
            raw=body,
            normalized=normalized,
            mode=MODE_FUZZY,
            threshold=fuzzy_threshold,
        )

    # --- \"phrase\" and plain text ---------------------------------------
    inner, quoted = _read_body(where, body, warnings)
    if quoted and not inner.strip():
        raise ValueError(f"{where}: empty phrase")

    normalized = normalize(inner)
    if not normalized:
        warnings.append(f"{where}: nothing left to match, ignored ({body!r})")
        return None

    return Keyword(
        raw=body,
        normalized=normalized,
        mode=MODE_PHRASE if quoted else MODE_EXACT,
    )


def _parse_term(text: str, where: str, warnings: list[str]) -> Keyword:
    """One side of a proximity rule: a word or a ``"phrase"`` only."""
    term = _parse_simple(text, where, 0.0, warnings)
    if term is None:
        raise ValueError(f"{where}: proximity needs a term on both sides")
    if term.mode not in (MODE_EXACT, MODE_PHRASE):
        raise ValueError(
            f"{where}: a proximity term must be a word or a \"phrase\", "
            f"not {text!r}"
        )
    return term


def _parse_body(
    body: str,
    where: str,
    fuzzy_threshold: float,
    warnings: list[str],
) -> Keyword | None:
    """Read a full line body: regex, alternatives, proximity, or one rule."""
    if len(body) >= 2 and body.startswith("/") and body.endswith("/"):
        return _parse_regex(body, where)

    # A whole "quoted phrase" is one rule whatever it contains.
    if len(body) >= 2 and body[0] in _QUOTES and body[-1] == _QUOTES[body[0]]:
        return _parse_simple(body, where, fuzzy_threshold, warnings)

    parts = _split_alternatives(body)
    if len(parts) > 1:
        alternatives: list[Keyword] = []
        for part in parts:
            if not part:
                raise ValueError(f"{where}: empty alternative around ' | '")
            rule = _parse_simple(part, where, fuzzy_threshold, warnings)
            if rule is None:
                return None
            alternatives.append(rule)
        return Keyword(
            raw=body,
            normalized=" | ".join(rule.normalized for rule in alternatives),
            mode=MODE_ANY,
            alternatives=tuple(alternatives),
        )

    body = _cut_comment(body).strip()
    if not body:
        return None

    found = _PROXIMITY.search(body)
    if found:
        left_text = body[: found.start()].strip()
        right_text = body[found.end() :].strip()
        distance = int(found.group(1))
        if not left_text or not right_text:
            raise ValueError(
                f"{where}: proximity needs a term on each side of ~{distance}"
            )
        left = _parse_term(left_text, where, warnings)
        right = _parse_term(right_text, where, warnings)
        return Keyword(
            raw=body,
            normalized=f"{left.normalized} ~{distance} {right.normalized}",
            mode=MODE_PROXIMITY,
            left=left,
            right=right,
            distance=distance,
        )

    return _parse_simple(body, where, fuzzy_threshold, warnings)


def parse_line(
    line: str,
    fuzzy_threshold: float = 85.0,
    number: int = 0,
    warnings: list[str] | None = None,
) -> Keyword | None:
    """Parse one line into a ``Keyword``, or ``None`` for blank/comment lines.

    ``number`` is only used to name the line in errors and warnings.
    """
    if warnings is None:
        warnings = []
    where = f"keywords.txt line {number}" if number else "keyword"

    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None

    exclude = stripped.startswith("!")
    body = stripped[1:].strip() if exclude else stripped
    if not body:
        raise ValueError(f"{where}: '!' needs a rule after it")

    rule = _parse_body(body, where, fuzzy_threshold, warnings)
    if rule is None:
        return None
    if not exclude:
        return rule
    # The report echoes the whole line, marker included; the parts keep their
    # own text, so only the rule itself is marked as an exclusion.
    return replace(rule, exclude=True, raw=stripped)


def parse_keywords(
    text: str,
    fuzzy_threshold: float = 85.0,
    warnings: list[str] | None = None,
) -> list[Keyword]:
    """Parse a whole keywords file. Duplicates are kept once, with a warning."""
    if warnings is None:
        warnings = []
    rules: list[Keyword] = []
    seen: dict[tuple[str, str], int] = {}

    for number, line in enumerate(text.splitlines(), start=1):
        rule = parse_line(line, fuzzy_threshold, number, warnings)
        if rule is None:
            continue
        key = (rule.mode, rule.normalized, rule.exclude)
        if key in seen:
            warnings.append(
                f"keywords.txt line {number}: duplicate of line {seen[key]}, "
                f"ignored ({rule.raw!r})"
            )
            continue
        seen[key] = number
        rules.append(rule)

    return rules


def load_keywords(
    path: str | Path,
    fuzzy_threshold: float = 85.0,
    warnings: list[str] | None = None,
) -> list[Keyword]:
    """Read and parse ``input/keywords.txt``.

    ``utf-8-sig`` is used on purpose: Notepad writes a byte-order mark, and
    it would otherwise turn the first keyword into an unmatchable one.
    """
    keywords_path = Path(path)
    if not keywords_path.is_file():
        raise FileNotFoundError(f"keywords file not found: {keywords_path}")
    return parse_keywords(
        keywords_path.read_text(encoding="utf-8-sig"),
        fuzzy_threshold,
        warnings,
    )
