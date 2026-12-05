"""NLP Mode for the web app: judge a run's clauses with rules, on this computer."""

from __future__ import annotations

from src.nlp import rules
from webapp import ai


def analyse(payload: dict) -> dict:
    """Verdicts for the clauses of a run. Instant, and nothing leaves the machine."""
    return {"verdicts": rules.analyse(ai.run_clauses(payload))}
