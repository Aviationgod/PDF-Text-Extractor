"""Tests for AI Mode. Fake provider: no key and no network needed."""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from src.classify.providers import ProviderError
from src.classify.runner import Runner
from src.classify.service import Cache
from src.contract import review
from src.contract.clauses import RULE_HEADING, RULE_TOC, build_clauses
from src.ingest.loader import load_pdf
from src.models import Match
from webapp import ai, server

os.environ["USAGE_LOG"] = "off"  # tests keep no usage record

PAGES = [
    "Contents\n1. Definitions ........ 2\n2. Termination ........ 3",
    "1. DEFINITIONS\n1.1 \"Termination Date\" means the date on which termination takes effect.\n"
    "2. Termination\n2.1 Either party may end this Agreement. Notice of termination\n"
    "shall be given in writing and",
    "must state the date of termination.\n2.2 IN NO EVENT SHALL EITHER PARTY BE LIABLE\n"
    "FOR LOSS ARISING FROM TERMINATION.",
]


def hits(pages, word="termination"):
    found = []
    for page_no, page in enumerate(pages, start=1):
        at = page.lower().find(word)
        while at >= 0:
            found.append(Match(word, "d", page_no, at, page[at:at + len(word)], 100.0, "",
                               occurrence_id=f"d#{len(found) + 1}"))
            at = page.lower().find(word, at + 1)
    return found


class Fake:
    name, model, max_batch, min_interval = "fake", "m", 10, 0

    def __init__(self, errors=()):
        self.errors = list(errors)
        self.sizes: list[int] = []

    def complete_json(self, system, user, schema):
        clauses = json.loads(user)["clauses"]
        self.sizes.append(len(clauses))
        if self.errors:
            error = self.errors.pop(0)
            if error:
                raise error
        return {"results": [
            {"id": c["id"], "verdict": "CONTRACT_TERM", "type": "RIGHT",
             "binds": "Either party", "summary": "s"} for c in clauses]}


def runner(fake):
    return Runner([fake], sleep=lambda seconds: None)


class ClauseTests(unittest.TestCase):
    def setUp(self):
        self.matches = hits(PAGES)
        self.clauses = build_clauses("d", PAGES, self.matches)

    def test_every_hit_lands_in_one_clause_with_exact_wording(self):
        placed = [h for c in self.clauses for h in c.hits]
        self.assertEqual(sorted(h.id for h in placed), sorted(m.occurrence_id for m in self.matches))
        for clause in self.clauses:
            for hit in clause.hits:
                self.assertEqual(clause.text[hit.start:hit.end].lower(), "termination")

    def test_contents_and_headings_are_set_aside_by_rule(self):
        rules = [(c.rule, c.text) for c in self.clauses if c.rule]
        self.assertEqual([r for r, _ in rules], [RULE_TOC, RULE_HEADING])
        self.assertEqual(rules[1][1], "2. Termination")

    def test_clause_runs_over_a_page_break(self):
        clause = next(c for c in self.clauses if c.number == "2.1")
        self.assertTrue(clause.text.endswith("the date of termination."))
        self.assertEqual((clause.page, clause.heading, len(clause.hits)), (2, "2. Termination", 2))

    def test_shouted_clause_is_not_a_heading(self):
        clause = next(c for c in self.clauses if c.number == "2.2")
        self.assertEqual(clause.rule, "")
        self.assertIn("LIABLE FOR LOSS", clause.text)

    def test_long_clause_is_cut_but_keeps_opening_and_hit(self):
        page = "3.1 Opening words " + "filler " * 600 + "then termination applies " + "more " * 600
        clause = build_clauses("d", [page], hits([page]))[0]
        text, cut = review.excerpt(clause, 1200)
        self.assertTrue(cut)
        self.assertLess(len(text), 1300)
        self.assertIn("Opening words", text)
        self.assertIn("[[termination]]", text)


def styled_pdf(folder, rows):
    """Load a one-page PDF made of ``(text, bold)`` or ``(bold lead, rest)`` rows."""
    document = pymupdf.open()
    page = document.new_page()
    for number, (first, second) in enumerate(rows):
        at = pymupdf.Point(72, 80 + 22 * number)
        if isinstance(second, bool):
            page.insert_text(at, first, fontname="hebo" if second else "helv", fontsize=10)
        else:
            page.insert_text(at, first, fontname="hebo", fontsize=10)
            at.x += pymupdf.get_text_length(first + " ", "hebo", 10)
            page.insert_text(at, second, fontname="helv", fontsize=10)
    path = Path(folder) / "s.pdf"
    document.save(path)
    document.close()
    return load_pdf(path)


class HeadingTests(unittest.TestCase):
    def build(self, rows):
        with tempfile.TemporaryDirectory() as folder:
            loaded = styled_pdf(folder, rows)
        return build_clauses("d", loaded.pages, hits(loaded.pages, "pump"),
                             loaded.styles, loaded.outline)

    def test_bold_headings_give_the_full_location(self):
        clauses = self.build([
            ("6. Technical Requirements", True),
            ("6.2. Conditions", True),
            ("6.2.3. Short Term Condition", True),
            ("The pump shall run for two days.", False),
            ("6.3. General Requirements", True),
            ("a) Each pump shall be approved.", False),
            ("b) Each motor shall be tagged.", False),
        ])
        first, second = clauses
        self.assertEqual(first.path, ["6. Technical Requirements", "6.2. Conditions",
                                      "6.2.3. Short Term Condition"])
        self.assertEqual(second.path, ["6. Technical Requirements", "6.3. General Requirements"])
        self.assertEqual((second.section, second.items), ("6.3", ["a)"]))

    def test_numbered_list_is_not_taken_for_sections(self):
        clauses = self.build([
            ("6. Site Data", True),
            ("6.1. Temperatures", True),
            ("6.2. Limits", True),
            ("Temperatures:", False),
            ("1. Maximum Recorded: 45", False),
            ("2. Pump Room Minimum: 5", False),
        ])
        self.assertEqual([(c.rule, c.section, c.path[-1]) for c in clauses],
                         [("", "6.2", "6.2. Limits")])

    def test_heading_that_opens_a_clause_in_bold(self):
        clause = self.build([
            ("1. Supply", True), ("2. Money", True), ("3. Other", True),
            ("3.1. Payment.", "The pump price shall be paid in full."),
        ])[0]
        self.assertEqual((clause.rule, clause.path), ("", ["3. Other", "3.1. Payment"]))

    def test_contents_list_settles_headings_without_any_bold(self):
        pages = ["Contents\n4. Delivery of goods ........ 2",
                 "4. Delivery of goods\nthe pump shall arrive on time."]
        clause = build_clauses("d", pages, hits(pages, "pump"))[0]
        self.assertEqual(clause.path, ["4. Delivery of goods"])

    def test_a_heading_never_covers_a_number_outside_it(self):
        pages = ["5.1. Short Term\nThe pump may stop.\n"
                 "5.2. all pumps must be listed.\nA pump shall be tagged.\n"
                 "7.4. The pump shall be painted."]
        for clause in build_clauses("d", pages, hits(pages, "pump")):
            if clause.section != "5.1":
                self.assertNotIn("5.1. Short Term", clause.path)


class ReviewTests(unittest.TestCase):
    def clauses(self, count):
        pages = ["\n".join(f"{n}.1 Clause {n} allows termination by notice." for n in range(1, count + 1))]
        return build_clauses("d", pages, hits(pages))

    def test_one_question_per_clause_in_small_requests(self):
        clauses = self.clauses(25)
        fake = Fake()
        verdicts, stopped = review.analyse(clauses, runner(fake), review.Limits())
        self.assertFalse(stopped)
        self.assertEqual(sum(fake.sizes), 25)
        self.assertLessEqual(max(fake.sizes), 10)
        self.assertEqual({v["verdict"] for v in verdicts.values()}, {review.TERM})
        limits = review.Limits()
        for batch in review.pack(clauses, limits):
            size = len(review.SYSTEM + json.dumps(review.SCHEMA) + review._user(batch, limits)) / 4
            self.assertLess(size + 600 + 110 * len(batch), limits.request_tokens * 1.05)

    def test_daily_limit_keeps_finished_work_and_resumes(self):
        clauses = self.clauses(25)
        limit = ProviderError("Rate limit reached on tokens per day (TPD)", "rate", 20)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "c.json"
            first = Fake(errors=[None, limit])
            verdicts, _ = review.analyse(clauses, runner(first), review.Limits(), Cache(path))
            done = sum(v["verdict"] == review.TERM for v in verdicts.values())
            self.assertEqual(len(first.sizes), 2)  # gave up at once
            self.assertEqual(done, first.sizes[0])
            self.assertEqual(sum(v["verdict"] == review.NOT_ANALYSED for v in verdicts.values()), 25 - done)
            cost = review.estimate(clauses, [Fake()], review.Limits(), Cache(path))
            self.assertEqual((cost["saved"], cost["to_analyse"]), (done, 25 - done))
            second = Fake()
            review.analyse(clauses, runner(second), review.Limits(), Cache(path))
            self.assertEqual(sum(second.sizes), 25 - done)
            self.assertNotIn("allows", path.read_text(encoding="utf-8"))

    def test_stop_returns_what_is_done(self):
        fake = Fake()
        one = Runner([fake], cancelled=lambda: bool(fake.sizes), sleep=lambda s: None)
        verdicts, stopped = review.analyse(self.clauses(25), one, review.Limits())
        self.assertTrue(stopped)
        self.assertEqual(sum(v["verdict"] == review.TERM for v in verdicts.values()), fake.sizes[0])

    def test_repeated_wording_is_asked_once(self):
        pages = ["1.1 This allows termination.\n1.1 This allows termination."]
        fake = Fake()
        verdicts, _ = review.analyse(build_clauses("d", pages, hits(pages)), runner(fake), review.Limits())
        self.assertEqual((fake.sizes, len(verdicts)), ([1], 2))


class ContractWebTests(unittest.TestCase):
    def setUp(self):
        self.server = server.make_server(port=0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data, {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read())

    def test_plan_sends_nothing_then_analyse(self):
        document = pymupdf.open()
        document.new_page().insert_text((72, 100), "1.1 The Buyer may claim termination of the order.")
        pdf = base64.b64encode(document.tobytes()).decode()
        report = self.call("/api/run", {"keywords": "termination", "files": [{"name": "a.pdf", "data": pdf}]})
        fake = Fake()
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(ai, "configured_providers", return_value=[fake]), \
                mock.patch.object(ai, "load_settings") as settings:
            settings.return_value.output_dir = Path(folder)
            body = {"run_id": report["run_id"]}
            plan = self.call("/api/contract/plan", body)
            self.assertEqual((plan["estimate"]["to_analyse"], fake.sizes), (1, []))
            job = self.call("/api/contract/analyse", body)
            for _ in range(200):
                if job["state"] != "running":
                    break
                time.sleep(0.05)
                job = self.call("/api/job?id=" + job["job_id"])
            clause = plan["clauses"][0]["id"]
            self.assertEqual(job["result"]["verdicts"][clause]["verdict"], review.TERM)
        with urllib.request.urlopen(self.base + "/contract.js", timeout=10) as response:
            self.assertEqual(response.status, 200)


if __name__ == "__main__":
    unittest.main()
