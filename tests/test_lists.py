"""A list entry must keep the words that introduce its list."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.contract import review
from src.contract.clauses import build_clauses
from src.hybrid import plan
from src.nlp import rules

LIMITS = review.Limits()
BULLET = "\uf0b7 "


def clauses(lines, word="gauge"):
    """Clauses built from one page of lines, with every ``word`` found."""
    page = "\n".join(lines)
    matches, at = [], page.find(word)
    while at >= 0:
        matches.append(SimpleNamespace(page_no=1, offset=at, matched_form=word,
                                       keyword=word, occurrence_id=f"h{at}"))
        at = page.find(word, at + 1)
    return build_clauses("d", [page], matches)


class IntroductionTests(unittest.TestCase):
    def far(self, *intro):
        """A list long enough that its last entry lands in a later piece."""
        filler = [BULLET + f"Drawing number {n} of the cooling system, in full." for n in range(60)]
        return clauses([*intro, *filler, BULLET + "Pressure gauge schedule."])[-1]

    def test_an_entry_cut_off_from_its_list_keeps_the_introduction(self):
        found = self.far("9.1 The Supplier shall provide the following documents:")
        self.assertNotIn("shall provide", found.text)
        self.assertIn("shall provide the following documents", found.lead)

    def test_every_level_of_a_nested_list_is_kept(self):
        found = self.far("9.1 The Supplier shall provide the following documents:", "g) Other documents")
        self.assertIn("shall provide", found.lead)
        self.assertIn("g) Other documents", found.lead)

    def test_the_introduction_is_sent_and_explained(self):
        found = self.far("9.1 The Supplier shall provide the following documents:")
        self.assertIn("shall provide", review.AI.item(found, LIMITS)["introduced_by"])
        self.assertIn("introduced_by", review._system([found], LIMITS, review.AI))

    def test_other_clauses_are_sent_as_before(self):
        plain = clauses(["1.1 The Supplier shall fit every gauge."])[0]
        self.assertNotIn("introduced_by", review.AI.item(plain, LIMITS))
        self.assertEqual(review._system([plain], LIMITS, review.AI), review.SYSTEM)

    def test_the_rules_do_not_set_a_listed_entry_aside(self):
        found = self.far("9.1 The Supplier shall provide the following documents:")
        self.assertEqual(rules.judge(found)["verdict"], review.TERM)

    def test_hybrid_does_not_trim_a_list(self):
        found = self.far("9.1 The Supplier shall provide the following documents:")
        self.assertEqual(plan.focus(found, 1200), review.excerpt(found, 1200)[0])
        self.assertIn("introduced_by", plan.profile({}, []).item(found, LIMITS))

    def test_a_sentence_without_its_own_binding_word_is_sent_with_its_neighbours(self):
        text = [BULLET + "Solenoid valves shall be provided.", BULLET + "Pressure gauge and filter."]
        found = clauses(["1.1 Valves.", *text, *["Unrelated remarks follow here. " * 3] * 4])[0]
        self.assertIn("shall be provided", plan.focus(found, 1200))

    def test_hybrid_sends_a_long_list_whole(self):
        found = clauses(["1.1 The Supplier shall provide the following:",
                         *[BULLET + f"Item {n} of the cooling system." for n in range(40)],
                         BULLET + "Pressure gauge."])[0]
        self.assertGreater(len(found.text), LIMITS.clause_chars)
        self.assertNotIn("Item 20 of", review.AI.item(found, LIMITS)["text"])
        self.assertIn("Item 20 of", plan.profile({}, []).item(found, LIMITS)["text"])
        self.assertFalse(plan.left_out(found, LIMITS.clause_chars))

    def test_symbol_font_bullets_become_real_bullets(self):
        found = clauses(["1.1 The Supplier shall fit:", BULLET + "a pressure gauge."])[0]
        self.assertIn("• a pressure gauge", found.text)
        self.assertNotIn("", found.text)
        self.assertEqual(found.text[found.hits[0].start:found.hits[0].end], "gauge")

    def test_dotted_letters_are_a_list(self):
        found = self.far("9.1 Welding is required under the following conditions. Sockets are not used.",
                         "a. The rating is high")
        self.assertIn("following conditions", found.lead)

    def test_a_long_clause_is_never_cut_before_its_introduction(self):
        lines = ["1.1 General matters are described here. " + "More words about nothing. " * 40,
                 "The Supplier shall provide the following:",
                 *[BULLET + f"Item {n} of the cooling system." for n in range(15)],
                 BULLET + "Pressure gauge."]
        found = clauses(lines)[0]
        self.assertGreater(len(found.text), LIMITS.clause_chars)
        self.assertIn("shall provide the following", review.excerpt(found, LIMITS.clause_chars)[0])


if __name__ == "__main__":
    unittest.main()
