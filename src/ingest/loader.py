"""Open one PDF and hand back its raw page text -- or a clean error.

This is the only module that touches a PDF file handle, and it keeps one
promise: a corrupt, encrypted or empty document NEVER raises. It comes back as
a ``LoadedPdf`` with ``error`` set, so one bad file can never abort a run.
(The CLI decides the exit code; this module only reports.)

How a file is read:
  1. PyMuPDF (``pymupdf.open``), the primary path, with ``sort=True`` so the
     page strings arrive in reading order rather than in PDF object order. This
     is chosen here, not in ``text.py``, because this is the only place that
     holds the document object; the strings handed on are already sorted.
  2. If PyMuPDF cannot open it at all (an old/odd producer, or damage it will
     not repair), ``pypdf`` is retried on the same file.
  3. An empty password is tried once for both readers; genuine password
     protection is an error, not a crash.

What does NOT happen here: cleaning, normalizing, boilerplate removal and OCR
routing (all in ``src/extract/text.py``), and matching (``src/match/``).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pymupdf

from src.models import LineStyle, LoadedPdf

# A doc_id is also used as a file name (XLSX/CSV/JSON per document), so cut it
# down to characters that are safe on Windows, macOS and in a browser download.
_UNSAFE = re.compile(r"[^a-z0-9._-]+")
_ID_LIMIT = 80


def doc_id_for(path: str | Path, root: str | Path | None = None) -> str:
    """Build the stable, filesystem-safe id used in output file names.

    With ``root`` (the input folder) the path relative to it is used, so
    ``input/pdfs/finance/q3.pdf`` becomes ``finance-q3``. Without a root the
    file name alone is used. An id longer than 80 characters is shortened and
    given a short hash of the full path so two long names don't collide.
    """
    p = Path(path)
    base = p
    if root is not None:
        try:
            base = p.resolve().relative_to(Path(root).resolve())
        except (ValueError, OSError):
            base = p  # not under root (e.g. an absolute path given directly)

    stem = base.as_posix()
    if stem.lower().endswith(".pdf"):
        stem = stem[:-4]

    slug = _UNSAFE.sub("-", stem.lower()).strip("-._")
    if not slug:
        slug = "document"
    if len(slug) > _ID_LIMIT:
        digest = hashlib.sha1(str(p.resolve()).encode("utf-8")).hexdigest()[:8]
        slug = slug[: _ID_LIMIT - 9].rstrip("-._") + "-" + digest
    return slug


def _line_styles(page, clip=None) -> list[LineStyle]:
    """Each visual line of a page with its font size and how much is bold.

    Pieces that sit side by side (a clause number set apart from its title)
    count as one line, the way ``get_text("text", sort=True)`` reads them.
    ``clip`` limits this to one area of the page.
    """
    spans = [
        span
        for block in page.get_text("dict", clip=clip)["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
        if span["text"].strip()
    ]
    rows: list[list[dict]] = []
    middle = None
    for span in sorted(spans, key=lambda s: (s["bbox"][1] + s["bbox"][3]) / 2):
        centre = (span["bbox"][1] + span["bbox"][3]) / 2
        if middle is None or centre - middle > 3:
            rows.append([])
            middle = centre
        rows[-1].append(span)

    styles: list[LineStyle] = []
    for row in rows:
        row.sort(key=lambda s: s["bbox"][0])
        total = bold = 0
        sizes: dict[float, int] = {}
        lead: list[str] = []
        leading = True
        for span in row:
            letters = sum(ch.isalnum() for ch in span["text"])
            heavy = bool(span["flags"] & 16) or "bold" in span["font"].lower()
            total += letters
            bold += letters if heavy else 0
            size = round(span["size"], 1)
            sizes[size] = sizes.get(size, 0) + letters
            leading = leading and (heavy or not letters)
            if leading:
                lead.append(span["text"].strip())
        if total:
            styles.append(LineStyle(
                text=" ".join(span["text"].strip() for span in row),
                size=max(sizes, key=sizes.get),
                bold=bold / total,
                lead=" ".join(lead) if 0 < bold < total else "",
            ))
    return styles


def _read_native(path: Path, loaded: LoadedPdf) -> tuple[int, list[str]]:
    """Read with PyMuPDF. Raises only when the file cannot be opened at all."""
    warnings = loaded.warnings
    document = pymupdf.open(str(path))
    try:
        if document.needs_pass:
            if not document.authenticate(""):
                raise RuntimeError("PDF is password protected")
            warnings.append("PDF was unlocked with an empty password")

        if document.is_repaired:
            warnings.append("file was damaged; PyMuPDF repaired it in memory")

        pages: list[str] = []
        for number, page in enumerate(document, start=1):
            try:
                pages.append(page.get_text("text", sort=True))
            except Exception as exc:  # weird font/page: keep the page, keep going
                pages.append("")
                warnings.append(f"page {number}: text extraction failed ({exc})")
            try:
                loaded.styles.append(_line_styles(page))
            except Exception:  # formatting only helps find headings
                loaded.styles.append([])
        try:
            loaded.outline = [str(entry[1]) for entry in document.get_toc()]
        except Exception:
            loaded.outline = []
        return document.page_count, pages
    finally:
        document.close()


def _read_pypdf(path: Path, warnings: list[str]) -> tuple[int, list[str]]:
    """Second chance with pypdf. Raises when even it cannot read the file."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # a broken .venv must not crash the run here
        raise RuntimeError(
            "PyMuPDF could not read the file and pypdf is not installed"
        ) from exc

    reader = PdfReader(str(path))

    if reader.is_encrypted:
        try:
            unlocked = reader.decrypt("")
        except Exception:
            unlocked = 0
        if not unlocked:
            raise RuntimeError("PDF is password protected")
        warnings.append("PDF was unlocked with an empty password (pypdf)")

    pages: list[str] = []
    for number, page in enumerate(reader.pages, start=1):
        try:
            pages.append(page.extract_text() or "")
        except Exception as exc:
            pages.append("")
            warnings.append(f"page {number}: text extraction failed in pypdf ({exc})")

    return len(reader.pages), pages


def load_pdf(
    path: str | Path,
    root: str | Path | None = None,
    doc_id: str | None = None,
) -> LoadedPdf:
    """Load one PDF. Never raises for a problem with the document itself.

    Every failure lands in ``LoadedPdf.error``: missing path, empty file, not a
    PDF, password protection, or both readers giving up. ``warnings`` holds
    everything that was survivable.
    """
    p = Path(path)
    loaded = LoadedPdf(doc_id=doc_id or doc_id_for(p, root), path=str(p))

    if not p.is_file():
        loaded.error = "file not found"
        return loaded

    try:
        if p.stat().st_size == 0:
            loaded.error = "file is empty (0 bytes)"
            return loaded
    except OSError as exc:
        loaded.error = f"cannot read file: {exc}"
        return loaded

    try:
        page_count, pages = _read_native(p, loaded)
    except Exception as native_error:
        loaded.styles, loaded.outline = [], []
        try:
            page_count, pages = _read_pypdf(p, loaded.warnings)
        except Exception as fallback_error:
            loaded.error = (
                f"could not open PDF: {native_error} "
                f"(pypdf retry failed too: {fallback_error})"
            )
            return loaded
        loaded.warnings.insert(
            0, f"PyMuPDF could not read the file ({native_error}); pypdf succeeded"
        )

    loaded.page_count = page_count
    loaded.pages = pages
    if page_count == 0:
        loaded.error = "PDF has no pages"
    return loaded


def load_all(paths: list[Path] | tuple[Path, ...], root: str | Path | None = None):
    """Yield one ``LoadedPdf`` per path, in order, and never stop early.

    ``load_pdf`` already contains its own failures; the ``try`` here is only a
    last-resort guard so an unforeseen bug in one document cannot end the run.
    """
    for path in paths:
        try:
            yield load_pdf(path, root=root)
        except Exception as exc:
            yield LoadedPdf(
                doc_id=doc_id_for(path, root),
                path=str(path),
                error=f"unexpected failure: {exc}",
            )
