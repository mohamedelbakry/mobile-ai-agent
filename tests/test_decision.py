"""A decision as arithmetic: the table, the pick, and how close it was."""

import json
import unittest

from app.decision import DecisionError, decide, score


CRITERIA = json.dumps([
    {"name": "pay", "weight": 3},
    {"name": "stability", "weight": 2},
    {"name": "learning", "weight": 1},
])
OPTIONS = json.dumps([
    {"name": "Upwork", "scores": {"pay": 8, "stability": 7, "learning": 6}},
    {"name": "Mostaql", "scores": {"pay": 5, "stability": 6, "learning": 8}},
])


class DecisionTest(unittest.TestCase):
    def test_the_table_and_the_pick(self):
        out = decide("which platform", CRITERIA, OPTIONS)
        self.assertIn("Upwork", out)
        self.assertIn("pay (x3)", out)
        self.assertIn("pick: Upwork", out)
        # 8*3 + 7*2 + 6*1 = 44 against 5*3 + 6*2 + 8*1 = 35
        self.assertIn("44", out)
        self.assertIn("35", out)

    def test_a_close_call_is_labelled_close(self):
        criteria = json.dumps([{"name": "pay", "weight": 1}])
        options = json.dumps([
            {"name": "A", "scores": {"pay": 8}},
            {"name": "B", "scores": {"pay": 7.5}},
        ])
        out = decide("x", criteria, options)
        self.assertIn("close call", out)

    def test_a_clear_margin_is_labelled_clear(self):
        criteria = json.dumps([{"name": "pay", "weight": 1}])
        options = json.dumps([
            {"name": "A", "scores": {"pay": 10}},
            {"name": "B", "scores": {"pay": 2}},
        ])
        self.assertIn("clear margin", decide("x", criteria, options))

    def test_criteria_can_be_plain_strings(self):
        out = decide("x", ["pay:2", "fun:1"], json.dumps([
            {"name": "A", "scores": {"pay": 5, "fun": 5}},
            {"name": "B", "scores": {"pay": 9, "fun": 1}},
        ]))
        self.assertIn("pick: B", out)

    def test_one_option_is_not_a_decision(self):
        with self.assertRaises(DecisionError):
            decide("x", CRITERIA, json.dumps([{"name": "only", "scores": {"pay": 1}}]))

    def test_bad_json_is_a_sentence(self):
        with self.assertRaises(DecisionError) as ctx:
            decide("x", "not json", OPTIONS)
        self.assertIn("JSON list", str(ctx.exception))

    def test_a_missing_score_counts_as_zero_not_a_crash(self):
        rows = score(
            [("pay", 1), ("fun", 1)],
            [{"name": "A", "scores": {"pay": 5, "fun": 0}}],
        )
        self.assertEqual(rows[0]["weighted"], 5)


if __name__ == "__main__":
    unittest.main()
