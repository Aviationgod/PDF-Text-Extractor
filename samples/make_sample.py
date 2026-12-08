"""Write an invented parameter sheet, contract and answer key.

    python -m samples.make_sample          # into output/sample/

Everything is fictional: a supplier of warehouse shelving and its customer. The
answer key is known because the contract was written to it. Several deviations
avoid the usual words, to show what a word search can miss.
"""

from __future__ import annotations

import io
import json
import textwrap
from pathlib import Path

import openpyxl
import pymupdf

TITLES = ["No.", "Category", "Our Clause No.", "Our Position", "What a Deviation Costs Us"]

# (category, our clause no., position, risk, expected status, contract clauses)
TOPICS = [
    ("Governing Law", "1", "The law of the Republic of Esterland governs the contract.",
     "Unfamiliar law", "MATCHES", ["9.1"]),
    ("Arbitration of Disputes", "2", "One arbitrator, seated in Port Ellery, Esterland.",
     "Costly proceedings abroad", "DEVIATES", ["9.2"]),
    ("Limit of Liability", "3", "Total liability is limited to 50% of the contract price.",
     "Exposure beyond the order", "DEVIATES", ["8.1"]),
    ("Indirect and Consequential Loss", "4", "Indirect and consequential losses are excluded.",
     "Open-ended claims", "MATCHES", ["8.2"]),
    ("Delay Damages", "5", "0.25% per week of delay, at most 3% of the late goods.",
     "Large deductions", "DEVIATES", ["4.3"]),
    ("Warranty Duration", "6", "9 months from installation.",
     "Longer service cost", "DEVIATES", ["6.1"]),
    ("Payment Terms", "7", "40% advance, balance within 15 days of dispatch.",
     "Cash flow", "DEVIATES", ["5.1", "5.2"]),
    ("Ownership and Title", "8", "Title passes only after full payment.",
     "Credit exposure", "DEVIATES", ["4.5"]),
    ("Cancellation for Convenience", "9", "The customer pays all work done and costs committed.",
     "Unrecovered cost", "MATCHES", ["7.1"]),
    ("Force Majeure", "10", "Time is extended; either party may withdraw after 60 days.",
     "Uncompensated delay", "MATCHES", ["7.3"]),
    ("Suspension", "11", "The customer pays storage and standing costs during suspension.",
     "Idle cost", "DEVIATES", ["7.2"]),
    ("Export Licences", "12", "The customer obtains any export licence.",
     "Regulatory exposure", "NOT_FOUND", []),
    ("Insurance", "13", "The supplier insures the goods only until dispatch.",
     "Premium and claim cost", "NOT_FOUND", []),
]

TERMS = {
    "4 DELIVERY": [
        ("4.1", "The Supplier shall deliver the racking to the Purchaser's depot on the dates in the delivery schedule."),
        ("4.2", "Each consignment shall be accompanied by a packing list showing the quantity and mass of every bundle."),
        ("4.3", "For every seven days by which any part arrives after its scheduled date, the amount due for the whole order shall be reduced by one percent, up to twelve percent."),
        ("4.4", "Partial deliveries are permitted if the Purchaser agrees beforehand."),
        ("4.5", "The goods become the property of the Purchaser when they leave the Supplier's works, whether or not any money has been received."),
    ],
    "5 PRICE AND PAYMENT": [
        ("5.1", "No sum shall be due before the racking has been erected and accepted."),
        ("5.2", "The Purchaser shall settle each correct invoice ninety days after acceptance."),
    ],
    "6 AFTER ACCEPTANCE": [
        ("6.1", "The Supplier shall make good any fault that appears within thirty-six months of the date of acceptance."),
    ],
    "7 INTERRUPTION AND ENDING": [
        ("7.1", "The Purchaser may end this order at any time for any reason, and shall then pay for all work performed and every cost the Supplier has committed."),
        ("7.2", "The Purchaser may order the work to stop for as long as it wishes. The Supplier shall bear all expense arising from any such stoppage."),
        ("7.3", "Time for performance is extended while events beyond a party's control prevent it. If they last more than sixty days, either party may withdraw."),
    ],
    "8 RESPONSIBILITY": [
        ("8.1", "Nothing in this order places any ceiling on the sums the Purchaser may recover from the Supplier."),
        ("8.2", "Neither party shall be liable for loss of profit or for any indirect or consequential loss."),
    ],
    "9 LAW AND DISAGREEMENTS": [
        ("9.1", "This order is governed by the law of the Republic of Esterland."),
        ("9.2", "Any disagreement not settled by discussion shall be decided by three arbitrators sitting in Calder City, Westmark."),
    ],
}

PARTS = ["upright frame", "beam connector", "base plate", "bracing member", "shelf panel",
         "row spacer", "column guard", "floor anchor", "safety pin", "end barrier"]
CHECKS = ["dimensions", "coating thickness", "weld quality", "straightness", "marking",
          "hole spacing", "surface finish", "material grade"]


def technical(count: int = 80) -> list[tuple[str, str]]:
    """Filler clauses about the goods that concern none of the topics."""
    found = []
    for n in range(count):
        part, check = PARTS[n % len(PARTS)], CHECKS[(n // len(PARTS) + n) % len(CHECKS)]
        found.append((f"2.{n + 1}", (
            f"Every {part} in lot {n + 1} shall be checked for {check} before painting. "
            f"The measured values shall be written on record sheet R-{100 + n} and kept with the lot. "
            f"A {part} outside the drawing tolerance of {1 + n % 4} millimetres shall be set apart "
            f"and replaced from the same batch of steel, and the lot shall be checked again.")))
    return found


def sheet_bytes() -> bytes:
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Positions"
    ws.append(["Sample positions (invented)"])
    ws.append(TITLES + ["Score"])  # a column the app must not read
    for number, (category, reference, position, risk, _, _) in enumerate(TOPICS, start=1):
        ws.append([number, category, reference, position, risk, "not to be read"])
    hidden = book.create_sheet("Notes", 0)
    hidden.append(["Category", "Standard Position"])
    hidden.append(["Hidden", "A hidden sheet must not be read."])
    hidden.sheet_state = "hidden"
    book.active = 1
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def contract_bytes() -> bytes:
    lines: list[str] = ["PURCHASE ORDER FOR WAREHOUSE RACKING (SAMPLE, INVENTED)", ""]
    sections = {"2 INSPECTION OF PARTS": technical(), **TERMS}
    for title, clauses in sections.items():
        lines.append(title)
        for number, text in clauses:
            lines += textwrap.wrap(f"{number} {text}", 88)
        lines.append("")
    document = pymupdf.open()
    for start in range(0, len(lines), 52):
        page = document.new_page()
        for row, line in enumerate(lines[start:start + 52]):
            page.insert_text((54, 60 + row * 14), line, fontsize=10)
    return document.tobytes()


def answer_key() -> list[dict]:
    return [{"category": t[0], "status": t[4], "clauses": t[5]} for t in TOPICS]


def main() -> None:
    folder = Path("output") / "sample"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "parameters.xlsx").write_bytes(sheet_bytes())
    (folder / "contract.pdf").write_bytes(contract_bytes())
    (folder / "answer_key.json").write_text(json.dumps(answer_key(), indent=2), encoding="utf-8")
    print(f"written to {folder.resolve()}")


if __name__ == "__main__":
    main()
