"""Tests for NLP Mode: language rules only, no key and no network."""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from src.contract import review
from src.contract.clauses import Clause, Hit
from src.nlp import rules
from webapp import server

os.environ["USAGE_LOG"] = "off"  # tests keep no usage record


def judge(text, word="pump"):
    at = text.lower().index(word)
    hit = Hit("h", word, at, at + len(word))
    return rules.judge(Clause("c", "d", "", "", 1, text, hits=[hit]))


class RuleTests(unittest.TestCase):
    def check(self, text, verdict, kind=None, binds=None, word="pump"):
        got = judge(text, word)
        self.assertEqual(got["verdict"], verdict, got)
        if kind:
            self.assertEqual(got["type"], kind, got)
        if binds is not None:
            self.assertEqual(got["binds"], binds, got)

    def test_binding_words_name_the_kind_and_the_party(self):
        self.check("The Package Supplier shall provide one spare pump.", review.TERM, "OBLIGATION", "Package Supplier")
        self.check("The Buyer may reject any pump.", review.TERM, "RIGHT", "Buyer")
        self.check("The Contractor shall not move the pump.", review.TERM, "PROHIBITION", "Contractor")
        self.check('"Equipment" means the pump and driver.', review.TERM, "DEFINITION")
        self.check("The Supplier to design the pump base.", review.TERM, "OBLIGATION", "Supplier")
        self.check("If the Buyer cancels, the Seller shall remove the pump.", review.TERM, binds="Seller")
        self.check("All items for the pump shall be tagged by DEC.", review.TERM, binds="DEC")

    def test_no_binding_wording_is_a_passing_mention(self):
        self.check("The pump house is painted blue.", review.MENTION, "NONE")
        self.check("This specification describes the duty of each pump and what it shall do.", review.MENTION)

    def test_keyword_in_a_document_title(self):
        # A requirement is shown even if the keyword is only in the document's name.
        self.check("The Supplier shall refer \u201cStandard Specification for Pump Sets\u201d.", review.TERM)
        self.check("The Supplier shall see Design Basis for Pump Systems (ABC-ENG-SPC-001).", review.TERM)
        self.check("See \u201cStandard Specification for Pump Sets\u201d.", review.MENTION)
        self.check("Refer Design Basis for Pump Systems (ABC-ENG-SPC-001).", review.MENTION)

    def test_doubtful_cases_are_shown_not_hidden(self):
        self.check("The Supplier shall list all spares, e.g. pump seals.", review.UNCERTAIN)
        self.check("b) Pump mounting details", review.UNCERTAIN)
        self.check("Pump seal plan R NA NA R", review.UNCERTAIN)

    def test_list_entry_takes_its_force_from_the_introduction(self):
        self.check("The Supplier shall provide the following: a) pump curves b) drawings", review.TERM)

    def test_abbreviations_do_not_end_a_sentence(self):
        parts = rules.sentences("Use approved types, e.g. Ball valves. Test each one.")
        self.assertEqual(len(parts), 2)


class WebTests(unittest.TestCase):
    def test_route_judges_without_any_service(self):
        running = server.make_server(port=0)
        threading.Thread(target=running.serve_forever, daemon=True).start()
        self.addCleanup(running.server_close)
        self.addCleanup(running.shutdown)
        base = "http://127.0.0.1:%d" % running.server_address[1]

        def call(path, body):
            request = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read())

        document = pymupdf.open()
        document.new_page().insert_text((72, 100), "1.1 The Seller shall test each pump.")
        pdf = base64.b64encode(document.tobytes()).decode()
        report = call("/api/run", {"keywords": "pump", "files": [{"name": "a.pdf", "data": pdf}]})
        verdicts = call("/api/nlp/analyse", {"run_id": report["run_id"]})["verdicts"]
        self.assertEqual([(v["verdict"], v["binds"]) for v in verdicts.values()], [(review.TERM, "Seller")])


if __name__ == "__main__":
    unittest.main()
