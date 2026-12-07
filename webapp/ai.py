"""The AI side of the web UI: remembered runs and background jobs.

Passages stay in this process's memory (the last few runs only), so the user
can change the topic without uploading again. The browser only ever sends a
run id, never occurrence text.
"""

from __future__ import annotations

import secrets
import threading
from collections import OrderedDict

from src.classify.meanings import suggest
from src.classify.providers import configured_providers
from src.classify.runner import Cancelled, Runner
from src.classify.service import Cache, Objective, Occurrence, classify
from src.config import load_settings
from src.contract import review
from src.contract.clauses import Clause, build_clauses

MAX_RUNS = 5
MAX_JOBS = 20
MAX_TOPIC = 500
MAX_DETAILS = 4000

_lock = threading.Lock()
_runs: OrderedDict[str, list[Occurrence]] = OrderedDict()
_jobs: OrderedDict[str, "Job"] = OrderedDict()
_contracts: dict[str, list[Clause]] = {}  # same run ids as _runs


class AiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def remember(run) -> str:
    """Keep a finished run's occurrences and return the id to ask for them."""
    occurrences = [
        Occurrence(match.occurrence_id, match.keyword, match.passage)
        for doc in run.docs
        for match in doc.matches
    ]
    clauses = [
        clause
        for doc in run.docs
        for clause in build_clauses(
            doc.doc_id, doc.page_texts, doc.matches, doc.line_styles, doc.outline)
    ]
    run_id = secrets.token_urlsafe(12)
    with _lock:
        _runs[run_id] = occurrences
        _contracts[run_id] = clauses
        while len(_runs) > MAX_RUNS:
            _contracts.pop(_runs.popitem(last=False)[0], None)
    return run_id


class Job:
    def __init__(self) -> None:
        self.id = secrets.token_urlsafe(12)
        self.state = "running"
        self.done = 0
        self.total = 0
        self.message = ""
        self.result = None
        self.error = ""
        self.cancel = threading.Event()

    def progress(self, done: int, total: int) -> None:
        self.done, self.total = done, total

    def notify(self, message: str) -> None:
        self.message = message

    def to_dict(self) -> dict:
        return {
            "job_id": self.id,
            "state": self.state,
            "done": self.done,
            "total": self.total,
            "message": self.message,
            "result": self.result,
            "error": self.error,
        }


def _text(payload: dict, key: str, limit: int) -> str:
    value = payload.get(key, "")
    if not isinstance(value, str):
        raise AiError(400, f"{key} must be text")
    return value.strip()[:limit]


def _labels(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item[:120] for item in value if isinstance(item, str) and item.strip()][:10]


def _meanings(payload: dict) -> dict:
    chosen = {}
    entries = payload.get("meanings")
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("keyword"), str):
            chosen[entry["keyword"]] = (
                _labels(entry.get("wanted")),
                _labels(entry.get("unwanted")),
            )
    return chosen


def _prepare(payload: dict) -> tuple[list[Occurrence], str, list]:
    if not isinstance(payload, dict):
        raise AiError(400, "expected a JSON object")
    run_id = payload.get("run_id")
    with _lock:
        occurrences = _runs.get(run_id) if isinstance(run_id, str) else None
    if occurrences is None:
        raise AiError(404, "those results are no longer held: extract the keywords again")
    if not occurrences:
        raise AiError(400, "there are no hits to filter")
    topic = _text(payload, "topic", MAX_TOPIC)
    if not topic:
        raise AiError(400, "type a short line about your topic")
    providers = configured_providers()
    if not providers:
        raise AiError(400, "no API key found: add GEMINI_API_KEY or GROQ_API_KEY to the .env file")
    return occurrences, topic, providers


def _start(providers: list, work) -> dict:
    with _lock:
        if any(job.state == "running" for job in _jobs.values()):
            raise AiError(409, "another AI request is still running")
        job = Job()
        _jobs[job.id] = job
        while len(_jobs) > MAX_JOBS:
            _jobs.popitem(last=False)

    def target() -> None:
        runner = Runner(providers, cancelled=job.cancel.is_set, notify=job.notify)
        try:
            result = work(runner, job)
            result["requests"] = runner.requests
            result["problems"] = runner.errors[-8:]
            job.result = result
            job.state = "finished"
        except Cancelled:
            job.state = "cancelled"
        except Exception as exc:  # never leave a job running forever
            job.error = f"unexpected failure: {exc}"
            job.state = "failed"

    threading.Thread(target=target, daemon=True).start()
    return job.to_dict()


def start_suggest(payload: dict) -> dict:
    occurrences, topic, providers = _prepare(payload)

    def work(runner: Runner, job: Job) -> dict:
        return {"keywords": suggest(occurrences, topic, runner, job.progress)}

    return _start(providers, work)


def _only(payload: dict, occurrences: list[Occurrence]) -> list[Occurrence]:
    """Narrow to the hits named in ``only`` (used to retry unjudged ones)."""
    if "only" not in payload:
        return occurrences
    ids = payload["only"]
    if not isinstance(ids, list):
        raise AiError(400, "only must be a list of hit ids")
    wanted = {item for item in ids if isinstance(item, str)}
    chosen = [item for item in occurrences if item.id in wanted]
    if not chosen:
        raise AiError(400, "none of the requested hits are in these results")
    return chosen


def start_classify(payload: dict) -> dict:
    occurrences, topic, providers = _prepare(payload)
    occurrences = _only(payload, occurrences)
    objective = Objective(topic, _text(payload, "details", MAX_DETAILS), _meanings(payload))

    def work(runner: Runner, job: Job) -> dict:
        cache = Cache(load_settings().output_dir / "cache" / "classifications.json")
        return {"verdicts": classify(occurrences, objective, runner, cache, job.progress)}

    return _start(providers, work)


def run_clauses(payload: dict) -> list[Clause]:
    if not isinstance(payload, dict):
        raise AiError(400, "expected a JSON object")
    run_id = payload.get("run_id")
    with _lock:
        clauses = _contracts.get(run_id) if isinstance(run_id, str) else None
    if clauses is None:
        raise AiError(404, "those results are no longer held: extract the keywords again")
    return clauses


def _contract_cache() -> Cache:
    return Cache(load_settings().output_dir / "cache" / "contract.json")


def contract_plan(payload: dict) -> dict:
    """The clauses found and what analysing them would cost. Sends nothing."""
    clauses = run_clauses(payload)
    providers = configured_providers()
    limits = review.load_limits()
    return {
        "clauses": [
            {
                "id": c.id, "doc_id": c.doc_id, "number": c.number, "heading": c.heading,
                "path": c.path, "section": c.section, "items": c.items,
                "page": c.page, "text": c.text, "rule": c.rule, "lead": c.lead,
                "trimmed": not c.rule and review.excerpt(c, limits.clause_chars)[1],
                "hits": [
                    {"id": h.id, "keyword": h.keyword, "start": h.start, "end": h.end}
                    for h in c.hits
                ],
            }
            for c in clauses
        ],
        "estimate": review.estimate(clauses, providers, limits, _contract_cache()),
        "providers": [f"{p.name}/{p.model}" for p in providers],
    }


def contract_analyse(payload: dict) -> dict:
    """Start analysing, either everything or just the clause ids in ``only``."""
    clauses = run_clauses(payload)
    if "only" in payload:
        ids = payload["only"]
        if not isinstance(ids, list):
            raise AiError(400, "only must be a list of clause ids")
        wanted = {item for item in ids if isinstance(item, str)}
        clauses = [c for c in clauses if c.id in wanted]
    if not any(not c.rule for c in clauses):
        raise AiError(400, "there are no clauses to analyse")
    providers = configured_providers()
    if not providers:
        raise AiError(400, "no API key found: add GROQ_API_KEY to the .env file")

    def work(runner: Runner, job: Job) -> dict:
        verdicts, stopped = review.analyse(
            clauses, runner, review.load_limits(), _contract_cache(), job.progress)
        return {"verdicts": verdicts, "stopped": stopped}

    return _start(providers, work)


def _job(job_id) -> Job:
    with _lock:
        job = _jobs.get(job_id) if isinstance(job_id, str) else None
    if job is None:
        raise AiError(404, "no such request")
    return job


def job_status(job_id) -> dict:
    return _job(job_id).to_dict()


def cancel_job(payload: dict) -> dict:
    job = _job(payload.get("job_id") if isinstance(payload, dict) else None)
    job.cancel.set()
    return job.to_dict()


def status() -> dict:
    return {"providers": [f"{p.name}/{p.model}" for p in configured_providers()]}
