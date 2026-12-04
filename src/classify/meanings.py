"""Find the different meanings of each keyword, for the user to tick."""

from __future__ import annotations

from src.classify import prompts
from src.classify.runner import Runner
from src.classify.service import Occurrence

SAMPLES_PER_KEYWORD = 12
KEYWORDS_PER_REQUEST = 6


def sample(items: list[Occurrence], count: int = SAMPLES_PER_KEYWORD) -> list[Occurrence]:
    """Up to ``count`` hits spread evenly through the documents."""
    if len(items) <= count:
        return list(items)
    return [items[index * len(items) // count] for index in range(count)]


def _snippet(passage: str, width: int) -> str:
    """The hit with about ``width`` characters either side, markers removed."""
    start = passage.find("[[")
    end = passage.find("]]", start) + 2
    if start < 0 or end < 2:
        return passage[: 2 * width]
    left, right = max(0, start - width), min(len(passage), end + width)
    text = passage[left:start] + passage[start + 2:end - 2] + passage[end:right]
    return ("..." if left else "") + text + ("..." if right < len(passage) else "")


def _trim(passage: str, width: int = 220) -> str:
    """A shorter sample for the request, keeping the hit and its markers."""
    start = passage.find("[[")
    end = passage.find("]]", start) + 2
    if start < 0 or end < 2:
        return passage[: 2 * width]
    return passage[max(0, start - width):end + width]


def suggest(occurrences: list[Occurrence], topic: str, runner: Runner, progress=None) -> list[dict]:
    """``[{keyword, hits, meanings: [{label, example, matches_topic}]}]``.

    Examples are cut from the extractor's own passages, never from model text.
    A keyword nobody answered for is returned with no meanings.
    """
    progress = progress or (lambda done, total: None)
    grouped: dict[str, list[Occurrence]] = {}
    for item in occurrences:
        grouped.setdefault(item.keyword, []).append(item)
    keywords = list(grouped)
    found: dict[str, list[dict]] = {}
    progress(0, len(keywords))

    for first in range(0, len(keywords), KEYWORDS_PER_REQUEST):
        chunk = keywords[first:first + KEYWORDS_PER_REQUEST]
        samples = {keyword: sample(grouped[keyword]) for keyword in chunk}
        for provider in runner.available():
            # Providers with smaller limits take fewer keywords at a time.
            step = KEYWORDS_PER_REQUEST if provider.max_batch >= 25 else 2
            missing = [keyword for keyword in chunk if keyword not in found]
            for start in range(0, len(missing), step):
                asked = missing[start:start + step]
                groups = [(k, [_trim(item.passage) for item in samples[k]]) for k in asked]
                reply = runner.call(
                    provider,
                    prompts.MEANINGS_SYSTEM,
                    prompts.meanings_user(topic, groups),
                    prompts.MEANINGS_SCHEMA,
                )
                if reply is not None:
                    found.update(_validate(reply, asked, samples))
            if all(keyword in found for keyword in chunk):
                break
        progress(first + len(chunk), len(keywords))

    return [
        {"keyword": k, "hits": len(grouped[k]), "meanings": found.get(k, [])}
        for k in keywords
    ]


def _number(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _validate(reply: dict, asked: list[str], samples: dict) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {}
    entries = reply.get("keywords")
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        number = _number(entry.get("keyword_number"))
        if not 1 <= number <= len(asked):
            continue
        keyword = asked[number - 1]
        meanings, labels = [], set()
        listed = entry.get("meanings")
        for meaning in listed if isinstance(listed, list) else []:
            if not isinstance(meaning, dict):
                continue
            label = " ".join(str(meaning.get("label") or "").split())[:120]
            if not label or label.lower() in labels:
                continue
            labels.add(label.lower())
            example = _number(meaning.get("example_number"))
            items = samples[keyword]
            meanings.append(
                {
                    "label": label,
                    "example": _snippet(items[example - 1].passage, 70)
                    if 1 <= example <= len(items) else "",
                    "matches_topic": meaning.get("matches_topic") is True,
                }
            )
        if meanings:
            found[keyword] = meanings[:6]
    return found
