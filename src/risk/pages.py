"""Which pages of a contract to analyse, as the user types them."""

from __future__ import annotations

import re

LONGEST = 200  # characters a list of pages may take


class PageError(ValueError):
    """The pages could not be understood. The message says why."""


def parse(text: str | None, count: int) -> list[int] | None:
    """The pages named by ``text`` such as ``"1-3, 15-36, 40"``, in order, or
    ``None`` when none were named (every page)."""
    text = (text or "").strip()
    if not text:
        return None
    if len(text) > LONGEST:
        raise PageError("that list of pages is too long")
    text = re.sub(r"\s*[-–—]\s*", "-", text)
    pages: set[int] = set()
    for part in filter(None, re.split(r"[,;\s]+", text)):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if match is None:
            raise PageError(f'"{part}" is not a page or a range such as 15-36')
        first, last = int(match.group(1)), int(match.group(2) or match.group(1))
        if first < 1 or last < first:
            raise PageError(f'"{part}" is not a page or a range such as 15-36')
        if last > count:
            raise PageError(f"the contract has only {count} pages")
        pages.update(range(first, last + 1))
    return sorted(pages)


def describe(pages: list[int]) -> str:
    """The pages written the short way: ``"1-3, 15-36, 40"``."""
    runs: list[list[int]] = []
    for page in pages:
        if runs and page == runs[-1][1] + 1:
            runs[-1][1] = page
        else:
            runs.append([page, page])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)
