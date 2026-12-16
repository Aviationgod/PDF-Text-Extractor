"""Tests for Risk Analysis. Invented data and a fake provider: no key, no network."""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from samples import make_sample, score
from src.classify.providers import ProviderError
from src.classify.runner import Runner
from src.classify.service import Cache
from src.contract.clauses import RULE_TOC, build_clauses
from src.risk import layout, pages, report, review
from src.risk.document import Piece, _cut
from src.risk.locate import locate
from src.risk.sheet import SheetError, read_sheet
from src.risk.shortlist import shortlist
from webapp import ai, risk

os.environ["USAGE_LOG"] = "off"  # tests keep no usage record


class Fake:
    """Says every topic deviates, pointing at the first clause it is shown."""

    name, model, min_interval = "fake", "fake-1", 0.0

    def __init__(self, fail_after: int | None = None) -> None:
        self.calls: list[dict] = []
        self.fail_after = fail_after

    def complete_json(self, system, user, schema):
        sent = json.loads(user)
        self.calls.append(sent)
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            raise ProviderError("down", "fatal")
        if "headings" in sent:
            return {"results": [{"t": t["t"], "ids": []} for t in sent["topics"]]}
        if review.PART in system or review.CHECK in system:
            return {"results": [{"t": t["t"], "ids": [], "status": review.NOT_FOUND, "reason": ""}
                                for t in sent["topics"]]}
        first = sent["clauses"][0]["id"]
        return {"results": [{"t": t["t"], "ids": [first], "status": review.DEVIATES, "reason": "r"}
                            for t in sent["topics"]]}


def sample():
    sheet = read_sheet(make_sample.sheet_bytes())
    pieces = risk.pieces_of(risk._extract(make_sample.contract_bytes()))
    return sheet, pieces


class RiskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sheet, cls.pieces = sample()

    def setUp(self):
        # Settings in the developer's own .env must not change what is tested.
        patch = mock.patch.dict("os.environ", {"RISK_REQUEST_TOKENS": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def test_sheet_reads_only_the_five_columns_of_visible_sheets(self):
        self.assertEqual([p.category for p in self.sheet.parameters],
                         [t[0] for t in make_sample.TOPICS])
        self.assertNotIn("not to be read", json.dumps([p.__dict__ for p in self.sheet.parameters]))
        with self.assertRaises(SheetError):
            read_sheet(b"not a spreadsheet")

    def test_every_clause_is_kept_with_its_number_and_page(self):
        numbers = [p.number for p in self.pieces]
        for _, clauses in make_sample.TERMS.items():
            for number, text in clauses:
                self.assertIn(number, numbers)
                piece = self.pieces[numbers.index(number)]
                self.assertIn(" ".join(text.split()[-4:]), piece.text)
                self.assertGreater(piece.page, 0)

    def test_long_text_is_split_without_loss(self):
        text = "The part shall be checked. " * 200
        parts = _cut(text.strip(), 500)
        self.assertTrue(all(len(p) <= 500 for p in parts))
        self.assertEqual(" ".join(parts), text.strip())

    def test_all_method_sends_each_clause_once_within_the_budget(self):
        requests = review.requests_for("all", self.sheet.parameters, self.pieces)
        self.assertGreater(len(requests), 1)
        self.assertEqual([p.id for r in requests for p in r.pieces], [p.id for p in self.pieces])
        self.assertTrue(all(r.tokens() <= review.request_tokens() for r in requests))

    def test_shortlist_is_smaller_and_leaves_out_filler(self):
        cost = {m: review.estimate(m, self.sheet.parameters, self.pieces) for m in review.METHODS}
        self.assertLess(cost["shortlist"]["tokens"], cost["all"]["tokens"])
        chosen = shortlist(self.sheet.parameters, self.pieces)
        arbitration = [t[0] for t in make_sample.TOPICS].index("Arbitration of Disputes")
        self.assertIn("9.2", [p.number for p in chosen[str(arbitration)]])

    def test_second_look_lists_every_clause_of_a_long_contract(self):
        long = [Piece(str(n), str(n), "", 1, "Plain wording about the goods. " * 4) for n in range(1, 600)]
        requests = review._look_requests(self.sheet.parameters, long, ["0", "1"])
        self.assertGreater(len(requests), 1)
        listed = [h["id"] for user, _ in requests for h in json.loads(user)["headings"]]
        self.assertEqual(listed, [review._label(p.id) for p in long])

    def test_failed_requests_are_not_reported_as_not_found(self):
        result = review.analyse("all", self.sheet.parameters, self.pieces,
                                Runner([Fake(fail_after=1)]), Cache())
        self.assertEqual({f["status"] for f in result["findings"]}, {review.NOT_ANALYSED})

    def test_unusable_or_missing_answers_are_not_reported_as_not_found(self):
        class Silent(Fake):
            def complete_json(self, system, user, schema):
                self.calls.append(json.loads(user))
                return {"results": []}

        class ByNumber(Fake):
            def complete_json(self, system, user, schema):
                sent = json.loads(user)
                return {"results": [{"t": t["t"], "ids": ["9.1"], "status": review.MATCHES,
                                     "reason": "r"} for t in sent["topics"]]}

        for provider in (Silent(), ByNumber()):
            result = review.analyse("all", self.sheet.parameters, self.pieces,
                                    Runner([provider]), Cache())
            self.assertEqual({f["status"] for f in result["findings"]}, {review.NOT_ANALYSED})

    def test_all_answered_and_nothing_found_means_not_found(self):
        result = review.analyse("all", self.sheet.parameters, self.pieces, Runner([Fake()]), Cache())
        self.assertEqual({f["status"] for f in result["findings"]}, {review.NOT_FOUND})

    def test_saved_answers_are_reused(self):
        cache = Cache()
        for expected in (False, True):
            provider = Fake()
            result = review.analyse("shortlist", self.sheet.parameters, self.pieces,
                                    Runner([provider]), cache)
            self.assertEqual(not provider.calls, expected)
        self.assertGreater(result["saved"], 0)

    def test_saved_answers_are_not_reused_at_another_thinking_level(self):
        cache = Cache()
        for effort in ("low", "medium"):
            provider = Fake()
            provider.reasoning_effort = effort
            review.analyse("all", self.sheet.parameters, self.pieces, Runner([provider]), cache)
            self.assertTrue(provider.calls)

    def test_what_only_the_closer_look_finds_is_left_unclear(self):
        class SecondTime(Fake):
            def complete_json(self, system, user, schema):
                reply = super().complete_json(system, user, schema)
                if review.CHECK in system:
                    first = self.calls[-1]["clauses"][0]["id"]
                    for entry in reply["results"]:
                        entry.update(ids=[first], status=review.DEVIATES, reason="later")
                return reply

        result = review.analyse("all", self.sheet.parameters, self.pieces,
                                Runner([SecondTime()]), Cache())
        self.assertIn((review.UNCLEAR, "Found only on a second search: check manually. later"),
                      {(f["status"], f["reason"]) for f in result["findings"]})

    def answered(self, first, second, fail_checks=False):
        """Run "all" with one status for every topic on the first reading and one
        on every later check. Returns the final statuses and the topics checked."""
        class Twice(Fake):
            def __init__(self):
                super().__init__()
                self.checked = []

            def complete_json(self, system, user, schema):
                again = review.CHECK in system or review.VERIFY in system
                if again and fail_checks:
                    raise ProviderError("down", "fatal")
                reply = super().complete_json(system, user, schema)
                if again:
                    self.checked.extend(entry["t"] for entry in reply["results"])
                named = self.calls[-1]["clauses"][0]["id"]
                status = second if again else first
                for entry in reply["results"]:
                    entry.update(ids=[] if status == review.NOT_FOUND else [named],
                                 status=status, reason="again" if again else "first")
                return reply

        provider = Twice()
        result = review.analyse("all", self.sheet.parameters, self.pieces,
                                Runner([provider]), Cache())
        return {f["status"] for f in result["findings"]}, provider.checked

    def test_a_deviation_is_not_judged_again(self):
        self.assertEqual(self.answered(review.DEVIATES, review.NOT_FOUND), ({review.DEVIATES}, []))

    def test_a_match_is_checked_again_and_can_only_become_less_certain(self):
        for second, expected in ((review.MATCHES, review.MATCHES), (review.DEVIATES, review.DEVIATES),
                                 (review.UNCLEAR, review.UNCLEAR), (review.NOT_FOUND, review.UNCLEAR)):
            statuses, checked = self.answered(review.MATCHES, second)
            self.assertEqual(statuses, {expected})
            self.assertTrue(checked)

    def test_a_match_that_could_not_be_checked_is_left_unclear(self):
        statuses, _ = self.answered(review.MATCHES, review.MATCHES, fail_checks=True)
        self.assertEqual(statuses, {review.UNCLEAR})

    def test_the_closer_look_can_only_turn_unclear_into_a_deviation(self):
        for second, expected in ((review.DEVIATES, review.DEVIATES), (review.MATCHES, review.UNCLEAR),
                                 (review.NOT_FOUND, review.UNCLEAR)):
            statuses, checked = self.answered(review.UNCLEAR, second)
            self.assertEqual(statuses, {expected})
            self.assertTrue(checked)

    def page_of(self, draw):
        """The layout and text of a one-page PDF drawn by ``draw``."""
        with pymupdf.open() as blank:
            draw(blank.new_page())
            content = blank.tobytes()
        with pymupdf.open(stream=content, filetype="pdf") as document:
            found = layout.find(document)
            page = document[0]
            plain = page.get_text("text", sort=True)
            parts = found.get(1)
            return parts, layout.text(page, parts, plain) if parts else plain

    def test_two_columns_are_read_one_after_the_other(self):
        def draw(page):
            page.insert_text((72, 60), "A heading that runs right across the top of this whole page", fontsize=14)
            for n in range(20):
                page.insert_text((50, 100 + n * 14), f"left line {n} of the first column of text", fontsize=10)
                page.insert_text((320, 100 + n * 14), f"right line {n} of the second column here", fontsize=10)

        parts, text = self.page_of(draw)
        self.assertIsNotNone(parts)
        self.assertLess(text.index("across the top"), text.index("left line 0"))
        self.assertLess(text.index("left line 19"), text.index("right line 0"))

    def test_short_values_side_by_side_are_not_taken_for_columns(self):
        def draw(page):
            for n in range(20):
                page.insert_text((50, 100 + n * 14), f"Item {n}", fontsize=10)
                page.insert_text((320, 100 + n * 14), f"{n * 5} mm", fontsize=10)

        self.assertIsNone(self.page_of(draw)[0])

    def test_wrapped_table_cells_are_read_one_by_one(self):
        cells = [[(50, 80, 250, 120), (250, 80, 450, 120)], [(50, 120, 250, 160), (250, 120, 450, 160)]]
        table = layout.Table((50, 80, 450, 160), cells)
        with pymupdf.open() as document:
            page = document.new_page()
            for x, y, words in ((55, 95, "first cell opens"), (255, 95, "second cell opens"),
                                (55, 135, "third cell opens"), (255, 135, "fourth cell opens")):
                page.insert_text((x, y), words, fontsize=10)
                page.insert_text((x, y + 14), "and then closes", fontsize=10)
            self.assertTrue(layout._jumbles(table, page.get_text("words", sort=True)))
            text = layout.text(page, [table], page.get_text("text", sort=True))
        self.assertIn("first cell opens and then closes | second cell opens and then closes", text)

    def test_clause_ids_cannot_be_read_as_clause_numbers(self):
        for number in (1, 6, 27, 675, 676, 2000):
            label = review._label(str(number))
            self.assertTrue(label.isalpha())
            self.assertEqual(review._plain(label), str(number))
        for other in ("6", "c6", "z", "aaa", "6.1"):
            self.assertEqual(review._plain(other), "")

    def test_the_risk_note_is_sent_with_its_position(self):
        sent = json.loads(review.requests_for("all", self.sheet.parameters, self.pieces)[0].user)
        for topic, parameter in zip(sent["topics"], self.sheet.parameters):
            self.assertEqual(topic.get("risk", ""), parameter.risk)
        self.assertTrue(any("risk" in topic for topic in sent["topics"]))

    def test_each_clause_is_found_on_its_page(self):
        with pymupdf.open(stream=make_sample.contract_bytes(), filetype="pdf") as document:
            # Every sixth clause, and one that carries on over a page: reading
            # the highlighted words back is slow.
            for piece in self.pieces[::6] + [p for p in self.pieces if p.number == "2.13"]:
                marked = locate(document, piece)
                self.assertIn(piece.page, marked)
                words = " ".join(
                    document[piece.page - 1].get_textbox(pymupdf.Rect(r))
                    for r in marked[piece.page]["rects"])
                self.assertIn(piece.text.split()[0], words)

    def test_a_contents_list_without_page_numbers_does_not_upset_numbering(self):
        pages = ["Contents\n1. Goods\n1.1 Parts\n1.2 Labels\n2. Money\n2.1 Invoices\n2.2 Dates to be agreed",
                 "1.1 Parts\nThe parts shall be new.\n1.2 Labels\nEach crate shall be labelled.\n3 PACKING AND CARRIAGE\nCrates shall be closed."]
        clauses = build_clauses("d", pages, [], every=True)
        self.assertTrue(all(c.rule == RULE_TOC for c in clauses if c.page == 1 and c.number))
        body = {(c.number or c.section, c.text) for c in clauses if c.page == 2 and not c.rule}
        self.assertIn(("1.1", "The parts shall be new."), {(n, t.split("Parts ")[-1]) for n, t in body})
        self.assertIn("3", {c.number for c in clauses if c.page == 2})

    def test_page_and_highlights_are_served_for_a_planned_contract(self):
        upload = lambda name, data: {"name": name, "data": base64.b64encode(data).decode()}
        planned = risk.plan({"sheet": upload("p.xlsx", make_sample.sheet_bytes()),
                             "contract": upload("c.pdf", make_sample.contract_bytes())})
        self.assertGreater(planned["pages"], 1)
        self.assertTrue(risk.page_image(planned["plan_id"], 1, 600).startswith(b"\x89PNG"))
        found = risk.marks(planned["plan_id"], "1")
        self.assertTrue(found["pages"][str(found["page"])]["rects"])
        for bad in (lambda: risk.page_image(planned["plan_id"], 999, 600),
                    lambda: risk.page_image("nobody", 1, 600),
                    lambda: risk.marks(planned["plan_id"], "none")):
            with self.assertRaises(ai.AiError):
                bad()

    def test_a_deviation_anywhere_wins(self):
        merged = review._merge([
            {"status": review.MATCHES, "ids": ["2"], "reason": "same"},
            {"status": review.DEVIATES, "ids": ["9"], "reason": "worse"}])
        self.assertEqual((merged["status"], merged["ids"], merged["reason"]),
                         (review.DEVIATES, ["2", "9"], "worse"))

    def test_findings_that_point_at_nothing_are_dropped(self):
        reply = {"results": [{"t": "0", "ids": ["c999"], "status": review.MATCHES, "reason": ""}]}
        self.assertEqual(review._valid(reply, {"0": None}, {"1"}), {})

    def test_rows_copy_the_document_and_score_against_the_key(self):
        piece = Piece("1", "9.1", "Law", 3, "Exact wording.")
        findings = [{"status": review.MATCHES, "ids": ["1"], "reason": "", "partial": False}]
        rows = report.rows(self.sheet, [piece], findings)
        table = report.table(self.sheet, rows)
        self.assertEqual(table[0][1], "Category")
        self.assertEqual(table[1][3], "Exact wording.")
        result = score.score(make_sample.answer_key()[:1], [dict(zip(table[0], table[1]))])
        self.assertEqual((result["clauses_found"], result["status_right"]), (1, 1))

    def test_web_plan_and_analysis(self):
        upload = lambda name, data: {"name": name, "data": base64.b64encode(data).decode()}
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(ai, "configured_providers", lambda: [Fake()]), \
                mock.patch.object(ai, "load_settings") as settings:
            from src.config import load_settings
            import dataclasses
            settings.return_value = dataclasses.replace(load_settings(), output_dir=Path(folder))
            planned = risk.plan({"sheet": upload("p.xlsx", make_sample.sheet_bytes()),
                                 "contract": upload("c.pdf", make_sample.contract_bytes())})
            self.assertEqual(planned["topics"], len(make_sample.TOPICS))
            job = risk.analyse({"plan_id": planned["plan_id"], "method": "shortlist"})
            for _ in range(200):
                job = ai.job_status(job["job_id"])
                if job["state"] != "running":
                    break
                time.sleep(0.05)
            self.assertEqual(job["state"], "finished", job["error"])
            self.assertEqual(len(job["result"]["rows"]), len(make_sample.TOPICS))

    def test_a_request_that_fails_whole_is_asked_again_in_smaller_parts(self):
        class Small(Fake):
            def complete_json(self, system, user, schema):
                if len(json.loads(user)["topics"]) > 5:
                    raise ProviderError("too large")
                return super().complete_json(system, user, schema)

        sheet, pieces = sample()
        result = review.analyse("all", sheet.parameters, pieces, Runner([Small()]), Cache())
        self.assertTrue(all(f["status"] != review.NOT_ANALYSED for f in result["findings"]))

    def test_usage_is_recorded_and_totalled_without_any_text(self):
        from src import usage
        with tempfile.TemporaryDirectory() as folder,                 mock.patch.object(usage, "PATH", Path(folder) / "u.jsonl"),                 mock.patch.dict("os.environ", {"USAGE_LOG": ""}):
            usage.record("groq", "m", "ok", "low", input=100, output=20, thinking=0, total=120)
            usage.record("groq", "m", "ok", "low", input=50, output=10, thinking=5, total=65)
            usage.record("groq", "m", "failed:rate", "low")
            usage.record("groq", "m", "saved", "low")
            usage.record("groq", "m", "blocked", "low")
            (row,) = usage.summary(usage.read())
            self.assertEqual((row["sent"], row["ok"], row["failed"], row["saved"], row["blocked"]),
                             (3, 2, 1, 1, 1))
            self.assertEqual((row["input"], row["output"], row["thinking"], row["total"]), (150, 30, 5, 185))
            self.assertEqual(set(usage.read()[0]), {"time", "provider", "model", "effort", "outcome",
                                                    "input", "output", "thinking", "total"})

    def test_pages_are_read_as_typed(self):
        self.assertIsNone(pages.parse("", 5))
        self.assertEqual(pages.parse("15-36, 40", 66), list(range(15, 37)) + [40])
        self.assertEqual(pages.parse(" 2 - 3 ,5", 5), [2, 3, 5])
        for bad in ("0", "3-1", "x", "9", "1-9", "1," + "2," * 200):
            with self.assertRaises(pages.PageError):
                pages.parse(bad, 5)
        self.assertEqual(pages.describe([1, 2, 3, 15, 16, 40]), "1-3, 15-16, 40")

    def test_only_the_chosen_pages_are_estimated_and_analysed(self):
        upload = lambda name, data: {"name": name, "data": base64.b64encode(data).decode()}
        with tempfile.TemporaryDirectory() as folder,                 mock.patch.object(ai, "configured_providers", lambda: [Fake()]),                 mock.patch.object(ai, "load_settings") as settings:
            from src.config import load_settings
            import dataclasses
            settings.return_value = dataclasses.replace(load_settings(), output_dir=Path(folder))
            planned = risk.plan({"sheet": upload("p.xlsx", make_sample.sheet_bytes()),
                                 "contract": upload("c.pdf", make_sample.contract_bytes())})
            shown = risk.estimate({"plan_id": planned["plan_id"], "pages": "2"})
            self.assertEqual(shown["pages"], "2")
            self.assertLess(shown["clauses"], planned["clauses"])
            self.assertLess(shown["estimates"]["all"]["tokens"], planned["estimates"]["all"]["tokens"])
            for bad in ("99", "x", "0"):
                with self.assertRaises(ai.AiError):
                    risk.estimate({"plan_id": planned["plan_id"], "pages": bad})
            job = risk.analyse({"plan_id": planned["plan_id"], "method": "all", "pages": "2"})
            for _ in range(200):
                job = ai.job_status(job["job_id"])
                if job["state"] != "running":
                    break
                time.sleep(0.05)
            self.assertEqual(job["state"], "finished", job["error"])
            cited = {c["page"] for row in job["result"]["rows"] for c in row["clauses"]}
            self.assertEqual(cited, {2})
            self.assertEqual(job["result"]["pages"], "2")


if __name__ == "__main__":
    unittest.main()
