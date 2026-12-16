"""Tests for Hybrid Mode: the rules/AI split, the trimmed text and the merge."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.classify.runner import Runner
from src.contract import review
from src.contract.clauses import Clause, Hit
from src.hybrid import plan
from src.nlp import rules

os.environ["USAGE_LOG"] = "off"  # tests keep no usage record

LIMITS = review.Limits()


def clause(text, word="pump", number=1):
    hits, at = [], text.lower().find(word)
    while at >= 0:
        hits.append(Hit(f"h{at}", word, at, at + len(word)))
        at = text.lower().find(word, at + 1)
    return Clause(f"c{number}", "d", "", "", 1, text, hits=hits)


class Answering:
    """A provider that gives one fixed verdict to every clause and records what it was sent."""

    name, model, max_batch, min_interval = "fake", "m", 10, 0

    def __init__(self, verdict):
        self.verdict = verdict
        self.requests = []

    def complete_json(self, system, user, schema):
        self.requests.append((system, json.loads(user)))
        return {"results": [
            {"id": c["id"], "verdict": self.verdict, "type": "OTHER", "binds": "", "summary": "because"}
            for c in json.loads(user)["clauses"]]}


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.clauses = [
            clause("The Seller shall supply every pump.", number=1),            # the rules are sure
            clause("This note describes the pump for background.", number=2),   # no binding wording
            clause("(a) pump", number=3),                                        # a bare list entry
        ]
        self.first = plan.first_pass(self.clauses)

    def test_rules_set_aside_what_has_no_binding_wording(self):
        aside = plan.settled(self.clauses, self.first)
        self.assertEqual(list(aside), ["c2"])
        self.assertEqual(aside["c2"]["source"], "rules")

    def test_the_ai_is_asked_about_everything_else(self):
        self.assertEqual([c.id for c in plan.to_ask(self.clauses, self.first)], ["c1", "c3"])

    def test_the_ai_is_told_what_the_rules_made_of_a_clause(self):
        sent = plan.profile(self.first, ["Seller"]).item(self.clauses[0], LIMITS)
        self.assertEqual(sent["rules"], {"verdict": review.TERM, "type": "OBLIGATION", "party": "Seller"})

    def test_parties_named_often_are_offered_to_the_ai(self):
        parties = rules.named_parties(["The Seller shall pay.", "The Seller may stop.", "The Owner decides."])
        self.assertEqual(parties, ["Seller"])  # the Owner is named once only
        self.assertIn("Seller", plan.profile({}, parties).system)

    def test_the_default_profile_is_what_ai_mode_sends(self):
        sent = review.AI.item(self.clauses[0], LIMITS)
        self.assertEqual(set(sent), {"keywords", "heading", "text"})
        self.assertIs(review.AI.system, review.SYSTEM)


class DocumentNameTests(unittest.TestCase):
    NAMED = "Gaskets shall match the project “Pump Material Specification”."

    def test_a_requirement_naming_a_document_is_shown_without_asking_the_ai(self):
        clauses = [clause(self.NAMED)]
        first = plan.first_pass(clauses)
        self.assertEqual(plan.settled(clauses, first)["c1"]["verdict"], review.TERM)
        self.assertEqual(plan.to_ask(clauses, first), [])

    def test_the_ai_is_still_asked_if_the_keyword_is_also_used_in_its_own_right(self):
        clauses = [clause(self.NAMED + " Each pump shall be painted.")]
        self.assertEqual(len(plan.to_ask(clauses, plan.first_pass(clauses))), 1)

    def test_a_doubtful_use_beside_it_is_asked_but_never_set_aside(self):
        clauses = [clause(self.NAMED + " List all spares, e.g. pump seals, which shall be new.")]
        first = plan.first_pass(clauses)
        self.assertEqual(len(plan.to_ask(clauses, first)), 1)
        answer = {"verdict": review.MENTION, "type": "NONE", "binds": "", "summary": "x", "model": "m"}
        self.assertEqual(plan.merge(first, {"c1": answer})["c1"]["verdict"], review.UNCERTAIN)

    def test_a_bare_reference_stays_set_aside(self):
        clauses = [clause("See the “Pump Material Specification” for background.")]
        self.assertEqual(plan.first_pass(clauses)["c1"]["verdict"], review.MENTION)


class FocusTests(unittest.TestCase):
    LONG = ("The Supplier shall deliver on time. " + "Unrelated filler sentence about weather. " * 12
            + "The pump shall be painted blue before it leaves the factory gate. " + "More unrelated filler about lunch. " * 12)

    def test_only_the_sentence_with_the_keyword_is_sent(self):
        text = plan.focus(clause(self.LONG), 1200)
        self.assertIn("[[pump]] shall be painted blue before it leaves", text)
        self.assertNotIn("weather", text)
        self.assertLess(len(text), len(self.LONG) / 3)

    def test_a_list_entry_brings_the_sentence_that_introduces_its_list(self):
        text = plan.focus(clause("Intro. The Seller shall supply the following: (a) a pump; (b) a valve. "
                                 + "Filler text goes here. " * 12), 1200)
        self.assertIn("The Seller shall supply the following:", text)
        self.assertIn("[[pump]]", text)

    def test_a_short_clause_is_sent_whole(self):
        short = "The Seller shall supply every pump."
        self.assertEqual(plan.focus(clause(short), 1200), "The Seller shall supply every [[pump]].")

    def test_a_clause_sent_whole_is_not_reported_as_cut(self):
        self.assertFalse(plan.left_out(clause("The Seller shall supply every pump."), 1200))
        self.assertTrue(plan.left_out(clause(self.LONG), 1200))

    def test_every_keyword_stays_marked(self):
        text = plan.focus(clause(self.LONG + " The pump shall also be tested."), 1200)
        self.assertEqual(text.count("[["), 2)


class MergeTests(unittest.TestCase):
    def rule(self, verdict, binds=""):
        return {"verdict": verdict, "type": "OBLIGATION", "binds": binds, "summary": "r", "model": rules.MODEL}

    def asked(self, verdict, binds="", summary="s"):
        return {"verdict": verdict, "type": "OTHER", "binds": binds, "summary": summary, "model": "x/y", "cached": False}

    def test_agreement_keeps_the_term_and_takes_the_ais_party_and_summary(self):
        out = plan.merge({"a": self.rule(review.TERM, "Seller")}, {"a": self.asked(review.TERM, "Supplier")})["a"]
        self.assertEqual((out["verdict"], out["binds"], out["summary"]), (review.TERM, "Supplier", "s"))
        self.assertEqual(out["type"], "OBLIGATION")  # the rules' reading of the wording

    def test_a_party_the_ai_could_not_name_falls_back_to_the_rules(self):
        out = plan.merge({"a": self.rule(review.TERM, "Seller")}, {"a": self.asked(review.TERM)})["a"]
        self.assertEqual(out["binds"], "Seller")

    def test_disagreement_is_shown_for_checking_never_hidden(self):
        out = plan.merge({"a": self.rule(review.TERM)}, {"a": self.asked(review.MENTION, summary="Only a title.")})["a"]
        self.assertEqual(out["verdict"], review.UNCERTAIN)
        self.assertIn("rules read this as a requirement", out["summary"])
        self.assertIn("Only a title.", out["summary"])

    def test_when_the_rules_are_unsure_the_ai_decides(self):
        out = plan.merge({"a": self.rule(review.UNCERTAIN)}, {"a": self.asked(review.MENTION)})["a"]
        self.assertEqual(out["verdict"], review.MENTION)

    def test_a_clause_the_ai_never_answered_stays_unchecked(self):
        out = plan.merge({"a": self.rule(review.TERM)}, {"a": self.asked(review.NOT_ANALYSED)})["a"]
        self.assertEqual(out["verdict"], review.NOT_ANALYSED)


class RunTests(unittest.TestCase):
    def test_end_to_end_with_a_fake_provider(self):
        clauses = [clause("The Seller shall supply every pump.", number=1),
                   clause("This note describes the pump for background.", number=2)]
        first = plan.first_pass(clauses)
        ask = plan.to_ask(clauses, first)
        provider = Answering(review.MENTION)
        runner = Runner([provider], sleep=lambda seconds: None)
        asked, stopped = review.analyse(ask, runner, LIMITS, profile=plan.profile(first, []))
        verdicts = {**plan.settled(clauses, first), **plan.merge(first, asked)}
        self.assertFalse(stopped)
        self.assertEqual(len(provider.requests), 1)
        sent = provider.requests[0][1]["clauses"]
        self.assertEqual(len(sent), 1)  # the set-aside clause cost nothing
        self.assertEqual(sent[0]["rules"]["verdict"], review.TERM)
        self.assertEqual(verdicts["c1"]["verdict"], review.UNCERTAIN)  # rules and AI disagree
        self.assertEqual(verdicts["c2"]["verdict"], review.MENTION)
        self.assertEqual(verdicts["c2"]["source"], "rules")


if __name__ == "__main__":
    unittest.main()
