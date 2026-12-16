"""Risk Analysis for the web app.

The sheet and the contract are held in this process's memory only. The PDF is
written to a temporary folder for extraction and removed straight afterwards;
its bytes stay in memory so the page can be shown beside the findings.
Saved answers (ids, statuses and short reasons) go under ``output/``, which is
never committed.
"""

from __future__ import annotations

import base64
import binascii
import dataclasses
import secrets
import shutil
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

import pymupdf

from src.classify.runner import Runner
from src.classify.service import Cache
from src.contract.review import load_limits
from src.pipeline import run_pipeline
from src.risk import layout as page_layout
from src.risk import pages as page_range
from src.risk import report, review
from src.risk.document import pieces_of
from src.risk.locate import locate
from src.risk.sheet import SheetError, read_sheet
from webapp import ai

MAX_PLANS = 3

_lock = threading.Lock()
_plans: OrderedDict[str, tuple] = OrderedDict()


def _file(payload: dict, key: str, what: str) -> tuple[str, bytes]:
    entry = payload.get(key)
    if not isinstance(entry, dict) or not isinstance(entry.get("data"), str) or not entry["data"]:
        raise ai.AiError(400, f"choose {what}")
    try:
        content = base64.b64decode(entry["data"], validate=True)
    except (binascii.Error, ValueError):
        raise ai.AiError(400, f"{what} could not be read") from None
    return Path(str(entry.get("name") or "file")).name, content


def _extract(content: bytes):
    work = Path(tempfile.mkdtemp(prefix="pdfx-risk-"))
    try:
        (work / "contract.pdf").write_bytes(content)
        settings = dataclasses.replace(
            ai.load_settings(), input_dir=work, extracted_dir=work / "extracted",
            results_dir=work / "results", recursive=False)
        run = run_pipeline(settings, input_dir=work, keywords=[])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if not run.docs or run.docs[0].error:
        raise ai.AiError(400, "the PDF could not be read")
    return run.docs[0]


def _read(content: bytes) -> tuple[list, dict]:
    """The contract's clauses, and the page layouts they were read with."""
    doc = _extract(content)
    with pymupdf.open(stream=content, filetype="pdf") as document:
        layout = page_layout.find(document)
        for number, parts in layout.items():
            if number > len(doc.page_texts):
                continue
            page = document[number - 1]
            doc.page_texts[number - 1] = page_layout.text(page, parts, doc.page_texts[number - 1])
            if number <= len(doc.line_styles):
                doc.line_styles[number - 1] = page_layout.styles(page, parts)
    return pieces_of(doc), layout


def plan(payload: dict) -> dict:
    """Read both files and say what each method would cost. Sends nothing."""
    if not isinstance(payload, dict):
        raise ai.AiError(400, "expected a JSON object")
    try:
        sheet = read_sheet(_file(payload, "sheet", "the spreadsheet")[1])
    except SheetError as exc:
        raise ai.AiError(400, str(exc)) from None
    name, content = _file(payload, "contract", "the contract")
    pieces, layout = _read(content)
    if not pieces:
        raise ai.AiError(400, "no text was found in the PDF (a scan needs OCR first)")
    plan_id = secrets.token_urlsafe(12)
    with _lock:
        _plans[plan_id] = (sheet, pieces, content, layout)
        while len(_plans) > MAX_PLANS:
            _plans.popitem(last=False)
    limit = load_limits().tokens_per_minute
    sizes = _page_sizes(content)
    return {
        "plan_id": plan_id,
        "contract": name,
        "topics": len(sheet.parameters),
        "clauses": len(pieces),
        "pages": len(sizes),
        "sizes": sizes,
        "estimates": {m: review.estimate(m, sheet.parameters, pieces, limit) for m in review.METHODS},
        "providers": [f"{p.name}/{p.model}" for p in ai.configured_providers()],
    }


def _chosen(held: tuple, text) -> tuple[list, str]:
    """The clauses on the pages asked for, and those pages written out. Every
    clause when no pages were named."""
    _, pieces, content, _ = held
    try:
        with pymupdf.open(stream=content, filetype="pdf") as document:
            count = document.page_count
        named = page_range.parse(text if isinstance(text, str) else "", count)
    except page_range.PageError as exc:
        raise ai.AiError(400, str(exc)) from None
    if named is None:
        return pieces, ""
    wanted = set(named)
    chosen = [p for p in pieces if p.page in wanted]
    if not chosen:
        raise ai.AiError(400, "no clauses were found on those pages")
    return chosen, page_range.describe(named)


def estimate(payload: dict) -> dict:
    """What a run would cost on the pages asked for. Sends nothing."""
    if not isinstance(payload, dict):
        raise ai.AiError(400, "expected a JSON object")
    held = _held(payload.get("plan_id"))
    chosen, label = _chosen(held, payload.get("pages"))
    limit = load_limits().tokens_per_minute
    return {"clauses": len(chosen), "pages": label,
            "estimates": {m: review.estimate(m, held[0].parameters, chosen, limit) for m in review.METHODS}}


def analyse(payload: dict) -> dict:
    """Start one method on a planned contract."""
    if not isinstance(payload, dict):
        raise ai.AiError(400, "expected a JSON object")
    method = payload.get("method")
    if method not in review.METHODS:
        raise ai.AiError(400, "choose a method")
    with _lock:
        held = _plans.get(payload.get("plan_id")) if isinstance(payload.get("plan_id"), str) else None
    if held is None:
        raise ai.AiError(404, "those files are no longer held: choose them again")
    providers = ai.configured_providers()
    if not providers:
        raise ai.AiError(400, "no API key found: add GROQ_API_KEY to the .env file")
    sheet = held[0]
    pieces, label = _chosen(held, payload.get("pages"))

    def work(runner: Runner, job: ai.Job) -> dict:
        cache = Cache(ai.load_settings().output_dir / "cache" / "risk.json")
        result = review.analyse(method, sheet.parameters, pieces, runner, cache, job.progress)
        rows = report.rows(sheet, pieces, result.pop("findings"))
        return {**result, "method": method, "pages": label, "rows": rows, "table": report.table(sheet, rows)}

    return ai._start(providers, work)


def _held(plan_id) -> tuple:
    with _lock:
        held = _plans.get(plan_id) if isinstance(plan_id, str) else None
    if held is None:
        raise ai.AiError(404, "those files are no longer held: choose them again")
    return held


def _page_sizes(content: bytes) -> list[list[float]]:
    """Each page's width and height, so the panel can lay them out unloaded."""
    with pymupdf.open(stream=content, filetype="pdf") as document:
        return [[page.rect.width, page.rect.height] for page in document]


def page_image(plan_id: str, number: int, width: int) -> bytes:
    """One page of the contract as a PNG, ``width`` pixels across."""
    content = _held(plan_id)[2]
    width = max(300, min(width, 2000))
    with pymupdf.open(stream=content, filetype="pdf") as document:
        if not 1 <= number <= document.page_count:
            raise ai.AiError(404, "there is no such page")
        page = document[number - 1]
        zoom = width / page.rect.width
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")


def marks(plan_id: str, clause_id: str) -> dict:
    """Where a clause is printed: rectangles per page, in the page's own units."""
    _, pieces, content, layout = _held(plan_id)
    piece = next((p for p in pieces if p.id == clause_id), None)
    if piece is None:
        raise ai.AiError(404, "there is no such clause")
    with pymupdf.open(stream=content, filetype="pdf") as document:
        return {"page": piece.page, "pages": {str(n): v for n, v in locate(document, piece, layout).items()}}
