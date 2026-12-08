"""Compare downloaded results with an answer key.

    python -m samples.score output/sample/answer_key.json results.csv [more.csv]

The key is a list of {"category", "status", "clauses"}. It can be written by
hand for a real contract; keep it, and the results, outside the repository.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

LABELS = {"Matches": "MATCHES", "Deviates": "DEVIATES", "Unclear, check manually": "UNCLEAR",
          "Not found, check manually": "NOT_FOUND", "Not analysed": "NOT_ANALYSED"}


def score(key: list[dict], rows: list[dict]) -> dict:
    by_category = {row["Category"]: row for row in rows}
    present = [entry for entry in key if entry["clauses"]]
    result = {"clauses_found": 0, "with_clauses": len(present), "status_right": 0,
              "topics": len(key), "false_alarms": 0, "wrong": []}
    for entry in key:
        row = by_category.get(entry["category"], {})
        status = LABELS.get(row.get("Status", ""), "")
        named = {n.strip() for n in row.get("Contract clause no.", "").split(";") if n.strip()}
        found = set(entry["clauses"]) & named
        result["clauses_found"] += bool(found)
        result["status_right"] += status == entry["status"]
        result["false_alarms"] += status == "DEVIATES" and entry["status"] != "DEVIATES"
        if status != entry["status"] or (entry["clauses"] and not found):
            result["wrong"].append(
                f'{entry["category"]}: expected {entry["status"]} {entry["clauses"]}, '
                f'got {status or "no row"} {sorted(named)}')
    return result


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    key = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    for name in argv[1:]:
        with open(name, encoding="utf-8-sig", newline="") as handle:
            result = score(key, list(csv.DictReader(handle)))
        print(f"\n{name}")
        print(f'  right clause found: {result["clauses_found"]} of {result["with_clauses"]}')
        print(f'  right status:       {result["status_right"]} of {result["topics"]}')
        print(f'  false alarms:       {result["false_alarms"]}')
        for line in result["wrong"]:
            print(f"    {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
