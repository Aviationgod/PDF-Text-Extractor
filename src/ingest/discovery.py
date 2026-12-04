"""Find the PDFs to work on -- without opening a single one.

This module alone decides what counts as "an input PDF". Opening, reading and
error handling belong to ``src/ingest/loader.py``; keeping the walk separate
means the CLI can count and list the plan (how many files, which ones) before
any text is extracted, and tests can exercise the filter with plain files.

What is skipped, and why:
  * ``~$name.pdf`` / ``.~lock.name.pdf`` -- Office and LibreOffice writable
    lock files. They sit next to the real file, end in ``.pdf`` and are small
    binary junk; opening them yields nothing useful.
  * names starting with a dot -- hidden files and AppleDouble ``._name.pdf``
    metadata files.
  * hidden directories (and their contents) when walking recursively.
  * anything that is not a regular file, e.g. a *folder* called ``notes.pdf``.

Results are sorted by full path (case-insensitive) so two runs over the same
folder give the same order, and therefore the same report row order.
"""

from __future__ import annotations

import os
from pathlib import Path

PDF_SUFFIX = ".pdf"

# Prefixes of lock files written by Word / LibreOffice next to the real file.
LOCK_PREFIXES = ("~$", ".~lock.")


def is_candidate(path: Path) -> bool:
    """True when ``path`` is a regular PDF file this tool should read."""
    try:
        if not path.is_file():
            return False
    except OSError:
        return False

    if path.suffix.lower() != PDF_SUFFIX:
        return False

    name = path.name
    if name.startswith("."):
        return False
    if name.startswith(LOCK_PREFIXES):
        return False
    return True


def discover_pdfs(input_dir: str | Path, recursive: bool = True) -> list[Path]:
    """Return every input PDF under ``input_dir``, sorted by path.

    ``input_dir`` is expanded (``~``) and not required to exist yet -- a missing
    folder is an error, because silently finding nothing would look like success:

        FileNotFoundError: input directory not found: <path>
        NotADirectoryError: input directory is not a folder: <path>

    Sub-folders are searched only when ``recursive`` is true; the folder named
    in ``input_dir`` itself is always searched.
    """
    root = Path(input_dir).expanduser()
    if not root.exists():
        raise FileNotFoundError(f"input directory not found: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"input directory is not a folder: {root}")

    found: list[Path] = []

    if recursive:
        for dirpath, dirnames, filenames in os.walk(root):
            # Sorting the dirs in place makes the walk itself deterministic;
            # dropping the dots keeps .git, .ipynb_checkpoints and friends out.
            dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
            for name in filenames:
                candidate = Path(dirpath) / name
                if is_candidate(candidate):
                    found.append(candidate)
    else:
        for candidate in root.iterdir():
            if is_candidate(candidate):
                found.append(candidate)

    found.sort(key=lambda path: str(path).lower())
    return found
