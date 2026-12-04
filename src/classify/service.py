"""Judge each occurrence against the user's research topic.

Occurrences go out in batches. Whatever one provider fails to answer goes to
the next; anything nobody answers stays ``NOT_CLASSIFIED`` -- it is never
silently treated as irrelevant.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from src.classify import prompts
from src.classify.runner import Runner

NOT_CLASSIFIED = "NOT_CLASSIFIED"


@dataclass(frozen=True)
class Occurrence:
    id: str
    keyword: str
    passage: str


@dataclass
class Objective:
    """What the user wants. ``meanings`` maps a keyword to (wanted, unwanted)."""

    topic: str
    details: str = ""
    meanings: dict[str, tuple[list[str], list[str]]] = field(default_factory=dict)


class Cache:
    """Earlier verdicts, keyed by a hash, so reruns do not spend quota.

    Only hashes, verdicts and the model's reasons are stored, not passages.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.data: dict[str, dict] = {}
        if self.path and self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data = loaded
            except (OSError, ValueError):
                pass  # a damaged cache only costs some requests

    def save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(dict(self.data)), encoding="utf-8")
            temporary.replace(self.path)
        except OSError:
            pass


def _key(provider, objective: Objective, item: Occurrence) -> str:
    parts = [
        provider.name,
        provider.model,
        prompts.CLASSIFY_SYSTEM,
        objective.topic,
        objective.details,
        json.dumps(objective.meanings.get(item.keyword), ensure_ascii=False),
        item.keyword,
        item.passage,
    ]
    return hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()


def _validate(reply: dict, batch: list[Occurrence]) -> dict[str, dict]:
    """Usable verdicts by occurrence id; unknown, repeated or broken ones drop."""
    numbers = {str(number): item for number, item in enumerate(batch, start=1)}
    seen: dict[str, list] = {}
    results = reply.get("results")
    for entry in results if isinstance(results, list) else []:
        if isinstance(entry, dict):
            seen.setdefault(str(entry.get("id")), []).append(entry)

    verdicts: dict[str, dict] = {}
    for number, entries in seen.items():
        if number not in numbers or len(entries) != 1:
            continue
        entry = entries[0]
        label = entry.get("classification")
        confidence = entry.get("confidence")
        if label not in prompts.LABELS:
            continue
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            continue
        if not 0 <= confidence <= 1:
            continue
        verdicts[numbers[number].id] = {
            "classification": label,
            "confidence": round(float(confidence), 2),
            "reason": str(entry.get("reason") or "").strip()[:400],
        }
    return verdicts


def classify(
    occurrences: list[Occurrence],
    objective: Objective,
    runner: Runner,
    cache: Cache | None = None,
    progress=None,
) -> dict[str, dict]:
    """Return a verdict for every occurrence, keyed by its id."""
    cache = cache or Cache()
    progress = progress or (lambda done, total: None)
    results: dict[str, dict] = {}

    pending: list[Occurrence] = []
    for item in occurrences:
        for provider in runner.providers:
            stored = cache.data.get(_key(provider, objective, item))
            if stored:
                results[item.id] = {**stored, "cached": True}
                break
        else:
            pending.append(item)
    total = len(occurrences)
    progress(len(results), total)

    def judge(provider, batch: list[Occurrence]) -> list[Occurrence] | None:
        """Ask one provider about a batch.

        Returns what is still unanswered, or ``None`` if the request failed.
        """
        reply = runner.call(
            provider,
            prompts.CLASSIFY_SYSTEM,
            prompts.classify_user(objective, batch),
            prompts.CLASSIFY_SCHEMA,
        )
        if reply is None:
            return None
        verdicts = _validate(reply, batch)
        for item in batch:
            if item.id in verdicts:
                verdict = {**verdicts[item.id], "model": f"{provider.name}/{provider.model}"}
                cache.data[_key(provider, objective, item)] = verdict
                results[item.id] = {**verdict, "cached": False}
        cache.save()
        progress(len(results), total)
        return [item for item in batch if item.id not in verdicts]

    # A second pass picks up anything a one-off failure left behind.
    for _ in range(2):
        pending = [item for item in pending if item.id not in results]
        queue = pending
        while queue and runner.available():
            size = runner.available()[0].max_batch
            batch, queue = queue[:size], queue[size:]
            left = batch
            for provider in runner.available():
                # A backup with smaller limits gets the batch in smaller pieces.
                step = provider.max_batch
                pieces = [left[i:i + step] for i in range(0, len(left), step)]
                left = []
                for piece in pieces:
                    missing = judge(provider, piece)
                    if missing and len(missing) < len(piece):
                        again = judge(provider, missing)  # partial reply: ask again
                        missing = missing if again is None else again
                    left.extend(piece if missing is None else missing)
                if not left:
                    break

    for item in occurrences:
        results.setdefault(
            item.id,
            {
                "classification": NOT_CLASSIFIED,
                "confidence": None,
                "reason": "No AI service returned a usable answer for this hit.",
                "model": "",
                "cached": False,
            },
        )
    return results
