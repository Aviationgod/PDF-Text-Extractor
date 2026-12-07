"""Hybrid Mode for the web app: rules first, then the AI for what is left."""

from __future__ import annotations

from src.classify.runner import Runner
from src.classify.service import Cache
from src.contract import review
from src.hybrid import plan as work
from src.nlp import rules
from webapp import ai


def _cache() -> Cache:
    return Cache(ai.load_settings().output_dir / "cache" / "contract-hybrid.json")


def _setup(payload: dict):
    clauses = ai.run_clauses(payload)
    first = work.first_pass(clauses)
    profile = work.profile(first, rules.named_parties(clause.text for clause in clauses))
    return clauses, first, profile


def contract_plan(payload: dict) -> dict:
    """What the rules settled and what the AI would still be asked. Sends nothing."""
    clauses, first, profile = _setup(payload)
    providers = ai.configured_providers()
    limits = review.load_limits()
    decided = work.settled(clauses, first)
    estimate = review.estimate(work.to_ask(clauses, first), providers, limits, _cache(), profile)
    everything = review.estimate(clauses, providers, limits, Cache())  # AI Mode, nothing saved
    estimate.update(
        clauses=len(clauses),
        set_aside_by_rule=sum(1 for clause in clauses if clause.rule),
        set_aside_by_language=sum(1 for v in decided.values() if v["verdict"] == review.MENTION),
        tokens_ai_mode=everything["tokens"])
    return {"estimate": estimate, "settled": decided,
            "providers": [f"{p.name}/{p.model}" for p in providers]}


def contract_analyse(payload: dict) -> dict:
    """Start asking the AI about what the rules did not set aside."""
    clauses, first, profile = _setup(payload)
    ask = work.to_ask(clauses, first)
    if "only" in payload:
        ids = payload["only"]
        if not isinstance(ids, list):
            raise ai.AiError(400, "only must be a list of clause ids")
        wanted = {item for item in ids if isinstance(item, str)}
        ask = [clause for clause in ask if clause.id in wanted]
    decided = work.settled(clauses, first)
    if not ask and not decided:
        raise ai.AiError(400, "there are no clauses to analyse")
    providers = ai.configured_providers()
    if ask and not providers:
        raise ai.AiError(400, "no API key found: add GROQ_API_KEY to the .env file")

    def run(runner: Runner, job: ai.Job) -> dict:
        limits = review.load_limits()
        asked, stopped = review.analyse(ask, runner, limits, _cache(), job.progress, profile)
        merged = work.merge(first, asked)
        for clause in ask:
            if clause.id in merged:
                merged[clause.id]["partial"] = work.left_out(clause, limits.clause_chars)
        return {"verdicts": {**decided, **merged}, "stopped": stopped}

    return ai._start(providers, run)
