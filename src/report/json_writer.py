"""The JSON report: one file for the whole run.

The web UI returns the same structure (``run_to_dict``), so the JSON file and
the browser show exactly the same data -- one definition, two readers.

Key names are stable and snake_case, and offsets are in the page's ORIGINAL
text, so a hit can be located in the PDF by hand.
"""

from __future__ import annotations

import json
from pathlib import Path

from src.models import MODE_PROXIMITY, DocResult, Keyword, Match, RunResult


def keyword_to_dict(keyword: Keyword) -> dict:
    """One keyword rule, as typed plus how it was understood.

    ``exclude`` marks an exclusion rule, and ``parts`` lists the alternatives
    of ``a | b`` or the two terms of ``a ~N b`` (with ``distance``), so the
    report can show how a compound rule was understood.
    """
    data = {
        "raw": keyword.raw,
        "mode": keyword.mode,
        "normalized": keyword.normalized,
        "threshold": round(keyword.threshold, 2),
        "exclude": keyword.exclude,
    }

    parts = list(keyword.alternatives)
    if keyword.left is not None and keyword.right is not None:
        parts = [keyword.left, keyword.right]
    if parts:
        data["parts"] = [part.raw for part in parts]
    if keyword.mode == MODE_PROXIMITY:
        data["distance"] = keyword.distance
    return data


def match_to_dict(match: Match) -> dict:
    """One hit. ``page`` is 1-based; ``offset`` indexes the original text."""
    return {
        "id": match.occurrence_id,
        "keyword": match.keyword,
        "page": match.page_no,
        "offset": match.offset,
        "matched_form": match.matched_form,
        "score": round(match.score, 2),
        "context": match.context,
    }


def doc_to_dict(doc: DocResult) -> dict:
    """One document, including why it failed if it did."""
    return {
        "doc_id": doc.doc_id,
        "path": doc.path,
        "page_count": doc.page_count,
        "page_char_counts": list(doc.page_char_counts),
        "error": doc.error,
        "warnings": list(doc.warnings),
        "matches": [match_to_dict(match) for match in doc.matches],
    }


def totals(run: RunResult) -> dict:
    """Counts for the summary line, the XLSX sheet and the web UI."""
    return {
        "documents": len(run.docs),
        "failed": sum(1 for doc in run.docs if doc.error),
        "pages": sum(doc.page_count for doc in run.docs),
        "matches": sum(len(doc.matches) for doc in run.docs),
    }


def run_to_dict(run: RunResult) -> dict:
    """The whole run as plain JSON-ready data."""
    return {
        "tool_version": run.tool_version,
        "input_dir": run.input_dir,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "settings": dict(run.settings),
        "totals": totals(run),
        "keywords": [keyword_to_dict(keyword) for keyword in run.keywords],
        "errors": list(run.errors),
        "documents": [doc_to_dict(doc) for doc in run.docs],
    }


def write_json(run: RunResult, path: str | Path) -> Path:
    """Write the run as indented UTF-8 JSON; returns the file written."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(run_to_dict(run), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return target
