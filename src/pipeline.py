"""The one place the stages are chained together.

The CLI (``src/cli.py``) and the web UI (``webapp/server.py``) both call
``run_pipeline()``, so the order

    discover -> load -> extract -> parse keywords -> match -> collect

is defined exactly once. Nothing here extracts, cleans, matches or reports;
it only decides the order and turns any per-document failure into a
``DocResult`` with ``error`` set, so one bad PDF never ends a run.

This is the only module that imports several stages: it is the composition
root, which is why it lives outside every stage folder.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from src.config import Settings
from src.extract.text import extract_pages, page_char_counts
from src.ingest.discovery import discover_pdfs
from src.ingest.loader import load_all
from src.keywords.parser import load_keywords, parse_keywords
from src.match.engine import match_pages
from src.models import DocResult, Keyword, RunResult

TOOL_VERSION = "1.0.0"

# Only stable, JSON-friendly settings are recorded with a run.
SETTING_KEYS = (
    "recursive",
    "min_native_chars",
    "ocr_enabled",
    "fuzzy_threshold",
    "max_hits_per_page",
    "context_chars",
)


def _now() -> str:
    """UTC timestamp, second precision, ISO 8601."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _resolve_keywords(
    settings: Settings,
    keywords: list[Keyword] | None,
    keywords_text: str | None,
    keywords_path: str | Path | None,
) -> tuple[list[Keyword], list[str]]:
    """Rules from an explicit list, from typed text, or from the file.

    ``keywords.txt`` problems (missing file, malformed rule) raise on purpose:
    that is a configuration error, and running with no rules would silently
    report zero hits.
    """
    warnings: list[str] = []
    if keywords is not None:
        return list(keywords), warnings
    if keywords_text is not None:
        return parse_keywords(keywords_text, settings.fuzzy_threshold, warnings), warnings
    path = Path(keywords_path or settings.keywords_file)
    return load_keywords(path, settings.fuzzy_threshold, warnings), warnings


def _write_extracted(
    pages,
    doc_id: str,
    directory: str | Path,
    warnings: list[str],
) -> None:
    """Write the cleaned, normalized page text next to the reports.

    This is the file a hit's page and text can be checked against, so it is
    written even when nothing matched. A write failure is a warning only.
    """
    if not pages or not doc_id:
        return
    try:
        target_dir = Path(directory)
        target_dir.mkdir(parents=True, exist_ok=True)
        blocks = [
            f"--- page {page.page_no} ({page.source}, {page.char_count} chars) ---\n{page.text}"
            for page in pages
        ]
        (target_dir / f"{doc_id}.txt").write_text(
            "\n\n".join(blocks) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        warnings.append(f"could not write extracted text: {exc}")


def run_pipeline(
    settings: Settings,
    *,
    input_dir: str | Path | None = None,
    keywords: list[Keyword] | None = None,
    keywords_text: str | None = None,
    keywords_path: str | Path | None = None,
) -> RunResult:
    """Run every stage and return the finished ``RunResult``.

    ``input_dir`` defaults to the configured folder; keywords come from
    ``keywords`` first, then ``keywords_text``, then ``keywords_path``, then
    ``settings.keywords_file``.
    """
    started = _now()
    rules, keyword_warnings = _resolve_keywords(
        settings, keywords, keywords_text, keywords_path
    )

    targets = Path(input_dir or settings.input_dir)
    paths = discover_pdfs(targets, settings.recursive)

    run = RunResult(
        tool_version=TOOL_VERSION,
        input_dir=str(targets),
        started_at=started,
        finished_at=started,
        keywords=rules,
        docs=[],
        errors=list(keyword_warnings),
        settings={key: getattr(settings, key) for key in SETTING_KEYS},
    )

    for loaded in load_all(paths, root=targets):
        doc = DocResult(doc_id=loaded.doc_id, path=loaded.path)
        doc.warnings.extend(loaded.warnings)
        doc.page_count = loaded.page_count

        if loaded.error:
            doc.error = loaded.error
            run.errors.append(f"{loaded.doc_id}: {loaded.error}")
            run.docs.append(doc)
            continue

        try:
            pages = extract_pages(loaded, settings, doc.warnings)
            doc.page_char_counts = page_char_counts(pages)
            doc.page_texts = [page.original for page in pages]
            doc.line_styles, doc.outline = loaded.styles, loaded.outline
            if pages and rules:
                doc.matches = match_pages(
                    doc.doc_id, pages, rules, settings, doc.warnings
                )
            _write_extracted(pages, doc.doc_id, settings.extracted_dir, doc.warnings)
        except Exception as exc:  # last resort: one document cannot end the run
            doc.error = f"unexpected failure: {exc}"
            run.errors.append(f"{loaded.doc_id}: {doc.error}")

        run.docs.append(doc)

    run.finished_at = _now()
    return run
