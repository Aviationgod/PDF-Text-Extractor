"""Pick the clauses most likely to concern each topic, without any AI.

The words below are ordinary contract vocabulary. They are not taken from any
company's sheet or from any document, and must not be tuned to one.
"""

from __future__ import annotations

import math
import re

from src.risk.document import Piece
from src.risk.sheet import Parameter

PER_TOPIC = 5

# A word in a topic's title brings in other ways contracts say the same thing.
SYNONYMS = {
    "law": ["governing law", "applicable law", "governed by", "law of", "laws of", "jurisdiction"],
    "arbitration": ["arbitrat", "arbitral", "dispute", "tribunal"],
    "dispute": ["arbitrat", "dispute", "courts"],
    "liability": ["liability", "liable", "indemnif"],
    "consequential": ["consequential", "indirect", "loss of profit", "loss of use", "loss of production"],
    "damages": ["damages", "compensation"],
    "warranty": ["warrant", "guarantee period", "defect"],
    "guarantee": ["guarantee", "surety", "bond"],
    "delay": ["delay", "late delivery", "penalty", "price reduction", "per week"],
    "performance": ["performance", "guaranteed values", "shortfall"],
    "ld": ["liquidated", "penalty"],
    "termination": ["terminat", "cancel"],
    "convenience": ["convenience", "without cause", "any reason"],
    "default": ["default", "breach", "risk and cost", "fails to"],
    "suspension": ["suspend", "suspension"],
    "force": ["force majeure", "beyond the control", "beyond its control", "act of god"],
    "payment": ["payment", "paid", "invoice", "advance", "retention"],
    "incoterms": ["incoterms", "ex works", "delivery terms", "freight", "fob", "cif", "ddp"],
    "title": ["title", "ownership", "property in the goods"],
    "risk": ["risk of loss", "risk shall pass", "passing of risk"],
    "intellectual": ["intellectual property", "patent", "copyright", "drawings"],
    "ip": ["intellectual property", "patent", "copyright", "drawings"],
    "export": ["export", "embargo", "sanction"],
    "variation": ["variation", "change order", "amendment"],
    "general": ["entire agreement", "in writing", "order of precedence", "amendment"],
    "scope": ["scope of supply", "variation", "change order"],
    "confidentiality": ["confidential", "disclose"],
    "insurance": ["insurance", "insured"],
    "inspection": ["inspection", "testing", "acceptance"],
}
_COMMON = {"shall", "with", "from", "that", "this", "than", "such", "upon", "other",
           "period", "rights", "standard", "clause", "terms", "seller", "buyer",
           "contract", "value", "price", "order", "party", "parties", "each"}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 3 and w not in _COMMON]


def terms_for(parameter: Parameter) -> tuple[list[str], list[str]]:
    """``(main, supporting)`` search terms for one topic."""
    title = re.findall(r"[a-z]+", parameter.category.lower())
    main = [parameter.category.lower().strip()]
    for word in title:
        main += SYNONYMS.get(word, [word] if len(word) > 3 and word not in _COMMON else [])
    main = list(dict.fromkeys(main))
    supporting = [w for w in dict.fromkeys(_words(parameter.position)) if w not in main]
    return main, supporting


def _found(term: str, text: str) -> bool:
    return re.search(r"\b" + re.escape(term) + (r"\b" if len(term) < 4 else ""), text) is not None


def shortlist(parameters: list[Parameter], pieces: list[Piece],
              per_topic: int = PER_TOPIC) -> dict[str, list[Piece]]:
    """The likeliest pieces for each topic, keyed by its position in the list.

    A piece needs at least one main term; supporting words only change the order.
    """
    texts = [f"{p.heading} {p.text}".lower() for p in pieces]
    headings = [p.heading.lower() for p in pieces]
    chosen: dict[str, list[Piece]] = {}
    for number, parameter in enumerate(parameters):
        main, supporting = terms_for(parameter)
        scores = [0.0] * len(pieces)
        strong = [False] * len(pieces)
        for terms, weight, is_main in ((main, 3.0, True), (supporting, 1.0, False)):
            for term in terms:
                hits = [i for i, text in enumerate(texts) if _found(term, text)]
                if not hits:
                    continue
                rarity = math.log(1 + len(pieces) / len(hits))  # rare words say more
                for i in hits:
                    scores[i] += weight * rarity * (2 if _found(term, headings[i]) else 1)
                    strong[i] = strong[i] or is_main
        best = sorted((i for i in range(len(pieces)) if strong[i]), key=lambda i: -scores[i])
        chosen[str(number)] = [pieces[i] for i in sorted(best[:per_topic])]
    return chosen
