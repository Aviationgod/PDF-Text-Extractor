"""A local record of what each AI provider is asked and what it costs.

One line per call goes to ``output/usage/usage.jsonl``: when, which provider
and model, the outcome and the token counts. Never any contract or sheet text.
Run ``python -m src.usage`` for totals per day.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

from src.config import PROJECT_ROOT

PATH = PROJECT_ROOT / "output" / "usage" / "usage.jsonl"
FIELDS = ("input", "output", "thinking", "total")


def record(provider: str, model: str, outcome: str, effort: str = "", **tokens: int) -> None:
    """Add one line. ``outcome`` is ok, saved (answer reused, nothing sent),
    blocked (stopped before sending) or failed:<kind>."""
    if os.environ.get("USAGE_LOG") == "off":
        return
    line = {"time": datetime.now().isoformat(timespec="seconds"), "provider": provider,
            "model": model, "effort": effort, "outcome": outcome,
            **{k: int(v) for k, v in tokens.items() if k in FIELDS and isinstance(v, int)}}
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        with PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")
    except OSError:
        pass  # keeping the record must never stop an analysis


def read(path: Path | None = None) -> list[dict]:
    try:
        text = (path or PATH).read_text(encoding="utf-8")
    except OSError:
        return []
    lines = []
    for raw in text.splitlines():
        try:
            lines.append(json.loads(raw))
        except ValueError:
            continue
    return lines


def summary(lines: list[dict]) -> list[dict]:
    """Totals for each day, provider and model."""
    groups: dict[tuple, dict] = {}
    for line in lines:
        key = (line["time"][:10], line["provider"], line["model"], line.get("effort", ""))
        row = groups.setdefault(key, {
            "day": key[0], "provider": key[1], "model": key[2], "effort": key[3],
            "sent": 0, "ok": 0, "failed": 0, "blocked": 0, "saved": 0,
            "input": 0, "output": 0, "thinking": 0, "total": 0})
        outcome = line["outcome"]
        if outcome == "saved":
            row["saved"] += 1
            continue
        if outcome == "blocked":
            row["blocked"] += 1
            continue
        row["sent"] += 1
        row["ok" if outcome == "ok" else "failed"] += 1
        for name in FIELDS:
            row[name] += line.get(name, 0)
    return sorted(groups.values(), key=lambda r: (r["day"], r["provider"]))


def main() -> None:
    rows = summary(read())
    if not rows:
        print("nothing recorded yet")
        return
    print(f"{'day':10} {'provider':7} {'model':24} {'think':5} {'sent':>4} {'ok':>3} {'failed':>6} "
          f"{'saved':>5} {'blocked':>7} {'input':>8} {'output':>8} {'thinking':>8} {'total':>8}")
    for r in rows:
        print(f"{r['day']:10} {r['provider']:7} {r['model'][:24]:24} {r['effort'][:5]:5} {r['sent']:>4} "
              f"{r['ok']:>3} {r['failed']:>6} {r['saved']:>5} {r['blocked']:>7} {r['input']:>8} "
              f"{r['output']:>8} {r['thinking']:>8} {r['total']:>8}")


if __name__ == "__main__":
    sys.exit(main())
