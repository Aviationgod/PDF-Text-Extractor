"""Tests for the AI filter. Fake providers: no key and no network needed.

    .venv/Scripts/python.exe -m unittest discover -s tests -v
"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from src.classify import providers as provider_module
from src.classify.meanings import suggest
from src.classify.providers import Gemini, Groq, ProviderError, TokenBudget
from src.classify.runner import Runner
from src.classify.service import NOT_CLASSIFIED, Cache, Objective, Occurrence, classify
from src.match.scoring import passage_window
from webapp import ai, server


class Fake:
    min_interval = 0

    def __init__(self, name="fake", max_batch=25, errors=(), skip=(), meanings=False):
        self.name, self.model, self.max_batch = name, "m", max_batch
        self.errors, self.skip, self.meanings = list(errors), set(skip), meanings
        self.sizes: list[int] = []

    def complete_json(self, system, user, schema):
        data = json.loads(user)
        if "keywords" in schema["properties"]:
            return {"keywords": [
                {"keyword_number": k["keyword_number"], "meanings": [
                    {"label": "Fuel", "example_number": 1, "matches_topic": True}]}
                for k in data["keywords"]]}
        self.sizes.append(len(data["occurrences"]))
        if self.errors:
            raise self.errors.pop(0)
        return {"results": [
            {"id": o["id"], "classification": "IRRELEVANT", "confidence": 0.9, "reason": "r"}
            for o in data["occurrences"] if o["passage"] not in self.skip]}


def items(count):
    return [Occurrence(f"d#{n}", "gas", f"text {n} [[gas]]") for n in range(count)]


def runner(*fakes):
    return Runner(list(fakes), sleep=lambda seconds: None)


class ClassifyTests(unittest.TestCase):
    def test_batches_and_every_hit_answered(self):
        fake = Fake()
        out = classify(items(60), Objective("t"), runner(fake))
        self.assertEqual(fake.sizes, [25, 25, 10])
        self.assertEqual(len(out), 60)
        self.assertTrue(all(v["classification"] == "IRRELEVANT" for v in out.values()))

    def test_backup_takes_over_in_smaller_pieces(self):
        main = Fake("main", errors=[ProviderError("bad key", "fatal")])
        backup = Fake("backup", max_batch=10)
        out = classify(items(30), Objective("t"), runner(main, backup))
        self.assertEqual(main.sizes, [25])
        self.assertEqual(backup.sizes, [10, 10, 5, 5])  # 25 as 10+10+5, then 5
        self.assertTrue(all(v["model"] == "backup/m" for v in out.values()))

    def test_unanswered_is_not_called_irrelevant(self):
        fake = Fake(errors=[ProviderError("daily", "rate", 3600)])
        out = classify(items(3), Objective("t"), runner(fake))
        self.assertEqual({v["classification"] for v in out.values()}, {NOT_CLASSIFIED})

    def test_partial_reply(self):
        data = items(4)
        out = classify(data, Objective("t"), runner(Fake(skip={data[2].passage})))
        self.assertEqual(out["d#2"]["classification"], NOT_CLASSIFIED)
        self.assertEqual(out["d#1"]["classification"], "IRRELEVANT")

    def test_short_rate_limit_is_retried(self):
        fake = Fake(errors=[ProviderError("slow", "rate", 2)])
        out = classify(items(2), Objective("t"), runner(fake))
        self.assertEqual(out["d#0"]["classification"], "IRRELEVANT")

    def test_repeated_minute_limits_do_not_abandon_the_run(self):
        fake = Fake(errors=[ProviderError("slow", "rate", 20) for _ in range(6)])
        one = runner(fake)
        out = classify(items(2), Objective("t"), one)
        self.assertEqual(out["d#0"]["classification"], "IRRELEVANT")
        self.assertEqual(one.errors, [])

    def test_failed_batch_gets_a_second_pass(self):
        fake = Fake(max_batch=2, errors=[ProviderError("garbled")])
        out = classify(items(4), Objective("t"), runner(fake))
        self.assertEqual({v["classification"] for v in out.values()}, {"IRRELEVANT"})

    def test_token_budget_waits_until_a_request_fits(self):
        now = [0.0]
        budget = TokenBudget(8000, clock=lambda: now[0])
        self.assertEqual(budget.delay(4000), 0)
        budget.observe({"x-ratelimit-remaining-tokens": "1000", "x-ratelimit-limit-tokens": "8000"})
        self.assertAlmostEqual(budget.delay(4000), 22.5)
        now[0] = 22.5
        self.assertAlmostEqual(budget.delay(4000), 0)

    def test_cache_saves_requests_and_depends_on_topic(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "c.json"
            fake = Fake()
            classify(items(3), Objective("t"), runner(fake), Cache(path))
            again = classify(items(3), Objective("t"), runner(fake), Cache(path))
            self.assertEqual(len(fake.sizes), 1)
            self.assertTrue(again["d#0"]["cached"])
            classify(items(3), Objective("other"), runner(fake), Cache(path))
            self.assertEqual(len(fake.sizes), 2)
            self.assertNotIn("[[gas]]", path.read_text(encoding="utf-8"))

    def test_meanings(self):
        out = suggest(items(40), "t", runner(Fake()))
        self.assertEqual(out[0]["hits"], 40)
        self.assertEqual(out[0]["meanings"][0]["example"], "text 0 gas")

    def test_passage_marks_the_hit_and_keeps_neighbours_only(self):
        text = "One. Two. Three. The gas is here. Five. Six. Seven."
        start = text.index("gas")
        self.assertEqual(
            passage_window(text, start, start + 3),
            "Two. Three. The [[gas]] is here. Five. Six.")


class ProviderReplyTests(unittest.TestCase):
    def test_gemini_reply(self):
        reply = {"status": "completed", "steps": [
            {"type": "thought"},
            {"type": "model_output", "content": [{"type": "text", "text": '{"results": []}'}]}]}
        with mock.patch.object(provider_module, "_post", return_value=reply):
            self.assertEqual(Gemini("k", "m").complete_json("s", "u", {}), {"results": []})

    def test_groq_reply(self):
        reply = {"choices": [{"finish_reason": "stop", "message": {"content": '{"a": 1}'}}]}
        with mock.patch.object(provider_module, "_post", return_value=reply):
            self.assertEqual(Groq("k", "m").complete_json("s", "u", {}), {"a": 1})


class WebTests(unittest.TestCase):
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

    def wait(self, job):
        for _ in range(200):
            if job["state"] != "running":
                return job
            time.sleep(0.05)
            job = self.call("/api/job?id=" + job["job_id"])
        self.fail("job did not finish")

    def test_extract_suggest_filter(self):
        document = pymupdf.open()
        document.new_page().insert_text((72, 100), "The hydrogen tank is full. Hydrogen is a fuel.")
        pdf = base64.b64encode(document.tobytes()).decode()
        report = self.call("/api/run", {"keywords": "hydrogen", "files": [{"name": "a.pdf", "data": pdf}]})
        ids = [match["id"] for match in report["documents"][0]["matches"]]
        self.assertEqual(len(set(ids)), 2)
        self.assertNotIn("passage", report["documents"][0]["matches"][0])

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(ai, "configured_providers", return_value=[Fake()]), \
                mock.patch.object(ai, "load_settings") as settings:
            settings.return_value.output_dir = Path(folder)
            body = {"run_id": report["run_id"], "topic": "fuel"}
            found = self.wait(self.call("/api/suggest", body))
            self.assertEqual(found["result"]["keywords"][0]["meanings"][0]["label"], "Fuel")
            judged = self.wait(self.call("/api/classify", body))
            self.assertEqual(sorted(judged["result"]["verdicts"]), sorted(ids))

    def test_retry_sends_only_the_named_hits(self):
        document = pymupdf.open()
        document.new_page().insert_text((72, 100), "The hydrogen tank is full. Hydrogen is a fuel.")
        pdf = base64.b64encode(document.tobytes()).decode()
        report = self.call("/api/run", {"keywords": "hydrogen", "files": [{"name": "a.pdf", "data": pdf}]})
        second = report["documents"][0]["matches"][1]["id"]
        fake = Fake()

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(ai, "configured_providers", return_value=[fake]), \
                mock.patch.object(ai, "load_settings") as settings:
            settings.return_value.output_dir = Path(folder)
            body = {"run_id": report["run_id"], "topic": "fuel", "only": [second]}
            judged = self.wait(self.call("/api/classify", body))
            self.assertEqual(list(judged["result"]["verdicts"]), [second])
            self.assertEqual(fake.sizes, [1])
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.call("/api/classify", {**body, "only": []})
            self.assertEqual(caught.exception.code, 400)

    def test_errors(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.call("/api/classify", {"run_id": "nope", "topic": "x"})
        self.assertEqual(caught.exception.code, 404)
        with urllib.request.urlopen(self.base + "/ai.js", timeout=10) as response:
            self.assertEqual(response.status, 200)


if __name__ == "__main__":
    unittest.main()
