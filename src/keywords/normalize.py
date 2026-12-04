"""The single normalization function used for BOTH PDF text and keywords.

If PDF text is normalized one way and keywords another, matches silently fail.
So both sides go through ``normalize()`` here, always.

What it does, in order:
  1. Unicode NFKC (full-width letters, typographic quotes, ligatures such as
     "fi" -> "fi" become ordinary letters).
  2. Ligature expansion table as a safety net for characters NFKC leaves alone.
  3. NBSP and other space-like characters become a plain space.
  4. Soft hyphens (U+00AD) and zero-width characters are deleted.
  5. Control characters are dropped (tabs/newlines become a space).
  6. De-hyphenation across line breaks: "co-\\noperate" -> "cooperate".
  7. Whitespace collapses to single spaces (so a phrase matches across lines).
  8. Lowercasing.

``normalize_for_index()`` additionally returns a map from each normalized
character to its index in the original string, so matches found in normalized
space can be reported back at the real PDF offset.
"""

from __future__ import annotations

import unicodedata

# Ligature and letter-like characters that should become ordinary ASCII letters.
# NFKC already handles most of these; the table exists so that behaviour is
# explicit and stable across Python versions.
_EXPANSIONS = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
    "\u0152": "OE",
    "\u0153": "oe",
    "\u00c6": "AE",
    "\u00e6": "ae",
    "\u00df": "ss",
    "\u0130": "I",   # dotted capital I: lowercase() would produce "i + combining dot"
    "\u0131": "i",   # dotless i
    "\u212b": "A",   # angstrom sign
}

# Characters that should read as a plain space rather than vanish.
_SPACES = {
    "\u00a0",  # no-break space
    "\u2007",  # figure space
    "\u202f",  # narrow no-break space
    "\u2009",  # thin space
    "\u200a",  # hair space
    "\u3000",  # ideographic space
}

# Invisible characters to delete outright.
_INVISIBLE = {
    "\u00ad",  # soft hyphen
    "\u200b",  # zero-width space
    "\u200c",  # zero-width non-joiner
    "\u200d",  # zero-width joiner
    "\ufeff",  # zero-width no-break space (BOM)
}


def _expand(ch: str) -> str:
    """Expand a single character into its ASCII-ish letters (may be several)."""
    replacement = _EXPANSIONS.get(ch)
    if replacement is not None:
        return replacement
    return unicodedata.normalize("NFKC", ch)


def normalize(text: str) -> str:
    """Return the canonical form used for matching (see module docstring)."""
    return normalize_for_index(text)[0]


def normalize_for_index(text: str) -> tuple[str, list[int]]:
    """Normalize ``text`` and keep a map back to original character offsets.

    Returns ``(normalized, index_map)`` where ``index_map[i]`` is the index in
    ``text`` of the character that produced ``normalized[i]``.
    """
    out: list[str] = []
    index_map: list[int] = []
    i, length = 0, len(text)

    def push_space(source: int) -> None:
        # Leading spaces are dropped; runs of spaces collapse to one.
        if out and out[-1] != " ":
            out.append(" ")
            index_map.append(source)

    while i < length:
        ch = text[i]
        start = i

        # --- soft hyphen: drop it, the two halves join --------------------
        if ch == "\u00ad":
            i += 1
            continue

        # --- line breaks: de-hyphenate, then emit a space -----------------
        if ch in "\r\n\t" or ch.isspace():
            next_i = i + 1
            if ch == "\r" and next_i < length and text[next_i] == "\n":
                next_i += 1

            if ch != "\t" and out and out[-1] == "-" and len(out) >= 2:
                # "co-\noperate" -> "cooperate" (only when a word is split).
                if out[-2].isalpha() and next_i < length and text[next_i].isalpha():
                    out.pop()
                    index_map.pop()
                    i = next_i
                    continue

            push_space(start)
            i = next_i
            continue

        # --- space-like characters become a space -------------------------
        if ch in _SPACES:
            push_space(start)
            i += 1
            continue

        # --- invisible characters are deleted ----------------------------
        if ch in _INVISIBLE:
            i += 1
            continue

        # --- other control characters are dropped ------------------------
        if unicodedata.category(ch) in ("Cc", "Cf"):
            i += 1
            continue

        # --- normal character: expand, lowercase, keep the mapping --------
        piece = _expand(ch)
        for sub in piece.lower():
            out.append(sub)
            index_map.append(start)
        i += 1

    # Trim a trailing space (leading spaces were never emitted).
    while out and out[-1] == " ":
        out.pop()
        index_map.pop()

    return "".join(out), index_map
