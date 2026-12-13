"""The short key-lessons section of Sokratis's report (owner 2026-12-04): what stands out for each trader."""
from __future__ import annotations

import unittest

from sokratis_strategy_teacher import build_key_lessons, render_key_lessons, render_markdown

PAPER = {"status": "ok", "traders": {
    "periklis": {
        "waiting_lessons": [{"lesson_id": "w1", "proposed_change": "After results 10..25%, prefer long."},
                            {"lesson_id": "w2", "proposed_change": "Something else."}],
        "shadow_lessons": [{"lesson_id": "s1", "proposed_change": "One slot a day.", "verdict": "confirmed",
                            "shadow_since": "2026-11-05", "sessions_after": 19},
                           {"lesson_id": "s2", "proposed_change": "Avoid normal volatility.",
                            "verdict": "not_confirmed"}]},
    "yankos": {"waiting_lessons": [{"lesson_id": "w3", "proposed_change": "x"}], "shadow_lessons": []}}}
BACKDROP = {"status": "ok", "state": "up_volatile", "traders": {"periklis": {"strategies": [
    {"strategy_side": "momentum_12_1 long", "edge_vs_random_pct_points": -2.7, "signals": 864,
     "verdict": "weak_in_state"},
    {"strategy_side": "volatility_compression_breakout long", "edge_vs_random_pct_points": 4.1, "signals": 77,
     "verdict": "too_few_signals"}]}}}
ADVICE = {"session_date": "2026-12-03", "mode": "rehearsal", "proven": {"yankos": [], "periklis": ["w1"]}}


class KeyLessonsTest(unittest.TestCase):
    def test_proven_confirmed_and_clear_market_state_stand_out(self):
        view = build_key_lessons(BACKDROP, PAPER, ADVICE)["traders"]["periklis"]
        self.assertEqual(view["proven_for_him"], [{"lesson_id": "w1", "text": "After results 10..25%, prefer long."}])
        self.assertEqual([item["lesson_id"] for item in view["confirmed_in_shadow"]], ["s1"])
        # too few lab signals is not clear: left out
        self.assertEqual([item["strategy_side"] for item in view["market_state"]], ["momentum_12_1 long"])
        self.assertEqual(view["not_standing_out"], {"waiting": 2, "shadow_not_confirmed": 1})

    def test_a_proven_lesson_missing_from_the_paper_lists_keeps_the_words_the_trader_read(self):
        advice = {**ADVICE, "proven": {"yankos": ["s9"], "periklis": []},
                  "decisions": [{"agent": "yankos", "decisions": [{"lesson_id": "s9", "text": "Prefer gaps up."}]}]}
        view = build_key_lessons(BACKDROP, PAPER, advice)["traders"]["yankos"]
        self.assertEqual(view["proven_for_him"], [{"lesson_id": "s9", "text": "Prefer gaps up."}])

    def test_no_advice_file_leaves_proven_unknown_not_empty(self):
        key = build_key_lessons(BACKDROP, PAPER, {})
        self.assertIsNone(key["traders"]["yankos"]["proven_for_him"])
        self.assertIn("unknown", "\n".join(render_key_lessons(key)))

    def test_no_paper_lessons_leaves_the_counts_unknown_not_zero(self):
        key = build_key_lessons(BACKDROP, {}, ADVICE)
        self.assertIsNone(key["traders"]["periklis"]["not_standing_out"])
        self.assertIn("Not standing out: unknown", "\n".join(render_key_lessons(key)))

    def test_none_proven_says_none_yet(self):
        key = build_key_lessons(BACKDROP, PAPER, ADVICE)
        self.assertEqual(key["traders"]["yankos"]["proven_for_him"], [])
        self.assertIn("none yet", "\n".join(render_key_lessons(key)))

    def test_section_sits_above_the_long_lists_and_static_parts_are_marked(self):
        payload = {"key_lessons": build_key_lessons(BACKDROP, PAPER, ADVICE),
                   "static_sections": {"since": "2026-04-30"}, "skill_proposals": [], "change_proposals": []}
        text = render_markdown(payload)
        self.assertLess(text.index("## Key Lessons"), text.index("## Workflow"))
        self.assertIn("Proven on his own ideas (trader advice test): After results 10..25%, prefer long.", text)
        self.assertEqual(text.count("Fixed in code since 2026-04-30"), 2)

    def test_a_jarvis_rule_confirmed_on_trades_says_trades_not_na_sessions(self):
        # code review 2026-12-13 K9a: a loss rule from Jarvis has no session count, only its trades
        paper = {"status": "ok", "traders": {"yankos": {"shadow_lessons": [
            {"lesson_id": "j1", "proposed_change": "Avoid rsi2 longs.", "verdict": "confirmed",
             "shadow_since": "2026-12-01", "sessions_after": None, "trades_after": 10}]}}}
        text = "\n".join(render_key_lessons(build_key_lessons(BACKDROP, paper, ADVICE)))
        self.assertIn("Confirmed in shadow after 10 trades since 2026-12-01: Avoid rsi2 longs.", text)
        self.assertNotIn("N/A sessions", text)

    def test_a_shadow_lesson_with_unknown_sessions_says_unknown_not_none(self):
        # code review 2026-12-13 (A12 remainder): the per-trader line printed "after None sessions"
        paper = {"status": "ok", "traders": {"yankos": {"shadow_lessons": [
            {"lesson_id": "s7", "proposed_change": "Hold the week.", "verdict": "pending",
             "shadow_since": "2026-12-07", "sessions_after": None}]}}}
        text = render_markdown({"paper_trade_lesson": paper, "skill_proposals": [], "change_proposals": []})
        self.assertIn("yankos | shadow lesson | Hold the week. | pending after unknown sessions since 2026-12-07", text)
        self.assertNotIn("None sessions", text)

    def test_advisory_only(self):
        self.assertTrue(build_key_lessons({}, {}, {})["authority"].startswith("advisory_only"))


if __name__ == "__main__":
    unittest.main()
