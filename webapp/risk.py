"""Risk Analysis for the web app.

The sheet and the contract are held in this process's memory only. The PDF is
written to a temporary folder for extraction and removed straight afterwards.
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

from src.classify.runner import Runner
from src.classify.service import Cache
from src.contract.review import load_limits
from src.pipeline import run_pipeline
from src.risk import report, review
from src.risk.document import pieces_of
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


def plan(payload: dict) -> dict:
    """Read both files and say what each method would cost. Sends nothing."""
    if not isinstance(payload, dict):
        raise ai.AiError(400, "expected a JSON object")
    try:
        sheet = read_sheet(_file(payload, "sheet", "the spreadsheet")[1])
    except SheetError as exc:
        raise ai.AiError(400, str(exc)) from None
    name, content = _file(payload, "contract", "the contract")
    pieces = pieces_of(_extract(content))
    if not pieces:
        raise ai.AiError(400, "no text was found in the PDF (a scan needs OCR first)")
    plan_id = secrets.token_urlsafe(12)
    with _lock:
        _plans[plan_id] = (sheet, pieces)
        while len(_plans) > MAX_PLANS:
            _plans.popitem(last=False)
    limit = load_limits().tokens_per_minute
    return {
        "plan_id": plan_id,
        "contract": name,
        "topics": len(sheet.parameters),
        "clauses": len(pieces),
        "estimates": {m: review.estimate(m, sheet.parameters, pieces, limit) for m in review.METHODS},
        "providers": [f"{p.name}/{p.model}" for p in ai.configured_providers()],
    }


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
    sheet, pieces = held

    def work(runner: Runner, job: ai.Job) -> dict:
        cache = Cache(ai.load_settings().output_dir / "cache" / "risk.json")
        result = review.analyse(method, sheet.parameters, pieces, runner, cache, job.progress)
        rows = report.rows(sheet, pieces, result.pop("findings"))
        return {**result, "method": method, "rows": rows, "table": report.table(sheet, rows)}

    return ai._start(providers, work)
