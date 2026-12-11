"""Owner 2026-11-30: each trader follows a Sokratis proposal only once it proved right on his own ideas (pre-registered
test); rehearsal until 2026-12-18 - written and measured, nothing reads it."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import agent_learning_control_plane as learning
import market_intel_db
import trader_advice as ta
from jarvis_report import render

AVOID = {"lesson_id": "L1", "action": "avoid", "created": "2026-10-01", "text": "avoid very high volatility",
         "scope": {"agent": "periklis", "playbook": "pb", "direction": "long"}, "condition": {"volatility": "very_high"},
         "status": "candidate"}


def idea(day: str, vol: str, excess: float, agent: str = "periklis", same_day: float | None = None,
         beta: float | None | str = "same", same_day_beta: float | None | str = "same") -> dict:
    """``beta`` / ``same_day_beta``: the beta-adjusted figures (owner 2026-12-10); by default the same as the plain ones."""
    return {"record_id": f"{day}{vol}{excess}{agent}", "session_date": day, "agent": agent, "playbook": "pb",
            "direction": "long", "ticker": "T", "categories": {"volatility": vol}, "excess_pct": excess,
            "same_day_pct": same_day, "beta_excess_pct": excess if beta == "same" else beta,
            "same_day_beta_pct": same_day if same_day_beta == "same" else same_day_beta}


def days(n: int) -> list[str]:
    return [f"2026-11-{d:02d}" for d in range(1, n + 1)]


class BetaTests(unittest.TestCase):
    """Owner 2026-12-10: a proposal is proven only if it is also right beta-adjusted (stock minus beta x SPY)."""

    def test_a_proposal_right_only_through_beta_is_not_followed(self) -> None:
        # avoid very high volatility: right against SPY in a falling market, but not once beta is taken out
        ideas = [x for i, d in enumerate(days(14)) for x in (idea(d, "very_high", -2.0 - i % 3, beta=0.5 + i % 2),
                                                               idea(d, "normal", 1.0, beta=0.5))]
        rec = ta.track_record("periklis", [AVOID], ideas, set())["L1"]
        self.assertFalse(rec["proven"])
        self.assertIn("beta", rec["reason"])
        self.assertEqual(rec["beta_sessions"], 14)

    def test_hold_week_is_judged_on_the_beta_adjusted_gain_too(self) -> None:
        hold = {**AVOID, "lesson_id": "H1", "action": "hold_week", "condition": {"volatility": "calm"}}
        right = [idea(d, "calm", 2.0 + i % 3, same_day=0.0) for i, d in enumerate(days(14))]
        self.assertTrue(ta.track_record("periklis", [hold], right, set())["H1"]["proven"])
        beta_only = [idea(d, "calm", 2.0 + i % 3, same_day=0.0, beta=0.1 * (i % 3), same_day_beta=0.0)
                     for i, d in enumerate(days(14))]
        self.assertFalse(ta.track_record("periklis", [hold], beta_only, set())["H1"]["proven"])

    def test_with_beta_unknown_a_proposal_cannot_be_proven(self) -> None:
        ideas = [x for i, d in enumerate(days(14)) for x in (idea(d, "very_high", -2.0 - i % 3, beta=None),
                                                               idea(d, "normal", 1.0, beta=None))]
        rec = ta.track_record("periklis", [AVOID], ideas, set())["L1"]
        self.assertEqual((rec["proven"], rec["beta_sessions"]), (False, 0))


class TrackRecordTests(unittest.TestCase):
    def test_a_proposal_proven_on_this_traders_ideas_is_followed(self) -> None:
        ideas = [x for i, d in enumerate(days(14)) for x in (idea(d, "very_high", -2.0 - i % 3), idea(d, "normal", 1.0))]
        rec = ta.track_record("periklis", [AVOID], ideas, set())
        self.assertTrue(rec["L1"]["proven"], rec["L1"])
        self.assertEqual(rec["L1"]["sessions"], 14)

    def test_the_same_proposal_is_not_proven_for_another_trader(self) -> None:
        # character: Yankos's ideas tell a different story, so he does not follow it
        ideas = [x for i, d in enumerate(days(14)) for x in (idea(d, "very_high", -2.0 - i % 3), idea(d, "normal", 1.0))]
        yankos = {**AVOID, "scope": {**AVOID["scope"], "agent": "yankos"}}
        rec = ta.track_record("yankos", [yankos], ideas, set())
        self.assertFalse(rec["L1"]["proven"])
        self.assertIn("λίγο δείγμα", rec["L1"]["reason"])

    def test_too_few_sessions_wrong_direction_and_out_of_sample_only(self) -> None:
        few = [x for i, d in enumerate(days(6)) for x in (idea(d, "very_high", -3.0 - i % 2), idea(d, "normal", 1.0))]
        self.assertFalse(ta.track_record("periklis", [AVOID], few, set())["L1"]["proven"])
        wrong = [x for i, d in enumerate(days(14)) for x in (idea(d, "very_high", 3.0 + i % 3), idea(d, "normal", 1.0))]
        rec = ta.track_record("periklis", [AVOID], wrong, set())["L1"]
        self.assertEqual((rec["proven"], rec["reason"]), (False, "δεν βγαίνει σωστή για μένα"))
        late = {**AVOID, "created": "2026-11-30"}  # created after these sessions: they are in sample, not counted
        self.assertEqual(ta.track_record("periklis", [late], wrong, set())["L1"]["sessions"], 0)

    def test_unknown_categories_are_in_neither_group(self) -> None:
        ideas = [idea(d, "unknown", -9.0) for d in days(14)]
        self.assertEqual(ta.track_record("periklis", [AVOID], ideas, set())["L1"]["sessions"], 0)


class DecideAndEvaluateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()
        (self.root / "output" / "sokratis").mkdir(parents=True)
        with closing(market_intel_db.connect(self.root / "data" / "market_intel.db")) as conn:
            learning.init_schema(conn)
            learning.upsert_lesson_candidate(conn, target_agent="koulis", task_id="paper_trading", rubric_version="r",
                                             criterion_id="category:avoid:periklis:pb:long:volatility=very_high",
                                             support_count=1, proposal={"proposed_change": "avoid very high"}, evidence={})
            conn.execute("UPDATE agent_lesson_candidates SET created_at='2026-10-01T00:00:00+00:00'")
            conn.commit()
            self.lesson = conn.execute("SELECT lesson_id FROM agent_lesson_candidates").fetchone()[0]
        with closing(sqlite3.connect(self.root / "data" / "paper_learning.db")) as conn:
            conn.execute("CREATE TABLE paper_trade_ledger (record_id TEXT, session_date TEXT, kind TEXT, complete INT,"
                         " record_json TEXT, recorded_at TEXT)")
            conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT, holding_class TEXT, rule TEXT,"
                         " excess_pct REAL, beta_excess_pct REAL)")  # beta-adjusted the same (owner 2026-12-10)
            k = 0
            for i, d in enumerate(days(16)):
                for vol, excess in (("very_high", -2.0 - i % 3), ("normal", 1.0)):
                    k += 1
                    rec = {"record_id": f"r{k}", "agent": "periklis", "playbook": "pb", "direction": "long",
                           "ticker": f"T{k}", "categories": {"volatility": vol}}
                    conn.execute("INSERT INTO paper_trade_ledger VALUES (?,?,?,?,?,?)",
                                 (f"r{k}", d, "shadow_candidate", 1, json.dumps(rec), "t"))
                    conn.execute("INSERT INTO paper_holding_shadows VALUES (?,?,?,?,?)",
                                 (f"r{k}", "week", "fixed", excess, excess))
            conn.commit()
        proposals = {"session_date": "2026-11-15", "rows": [
            {"agent": "periklis", "ticker": "T29", "playbook": "pb", "direction": "long",
             "suggestions": [{"lesson_id": self.lesson, "action": "avoid", "status": "candidate", "text": "avoid"}]}]}
        (self.root / "output" / "sokratis" / "suggestions_2026-11-15.json").write_text(json.dumps(proposals),
                                                                                         encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_decide_writes_follow_with_reason_in_rehearsal(self) -> None:
        result = ta.decide(self.root, date(2026, 11, 15))
        self.assertEqual(result["mode"], "rehearsal")
        self.assertEqual(result["proven"]["periklis"], [self.lesson])  # 14 sessions before 11/15
        (row,) = result["decisions"]
        self.assertEqual((row["decisions"][0]["decision"], row["would_change"]), ("follow", ["δεν μπαίνει"]))
        self.assertTrue(result["authority"].startswith("rehearsal"))
        self.assertEqual(ta.decide(self.root, date(2026, 12, 21))["mode"], "rehearsal_until_wired")

    def test_evaluate_applies_what_was_accepted_before_the_session_to_that_days_ideas(self) -> None:
        ta.decide(self.root, date(2026, 11, 15))
        result = ta.evaluate(self.root)
        avoid = result["traders"]["periklis"]["avoid"]
        self.assertEqual(avoid["sessions"], 1)
        self.assertLess(avoid["acted_minus_rest_pct"], 0)  # the skipped idea did worse: right
        self.assertEqual(result["traders"]["yankos"]["avoid"]["sessions"], 0)

    def test_the_report_shows_each_traders_acceptances(self) -> None:
        section = {"traders_today": {"mode": "rehearsal", "followed": 3, "proven": {"yankos": 0, "periklis": 1}},
                   "traders_measured": {"periklis": {"avoid": {"sessions": 4, "acted_minus_rest_pct": -0.8},
                                                     "hold": {"sessions": 0, "gain_pct": None}}}}
        md, _ = render({"day": "2026-12-01", "sections": {"sokratis": section}})
        self.assertIn("πρόβα ως τις 18/12", md)
        self.assertIn("yankos 0, periklis 1", md)
        self.assertIn("periklis, οι δικές του αποφάσεις στην πρόβα: όσα θα απέφευγε -0.8", md)


class HoldRuleTests(unittest.TestCase):
    """Code review 2026-12-11: an SMA5 hold lesson is judged on the SMA5 exit, not on the fixed week."""

    def test_an_sma5_hold_is_judged_on_the_sma5_exit(self) -> None:
        hold = {**AVOID, "lesson_id": "S1", "action": "hold_week", "hold_rule": "sma5", "condition": {}}
        # the fixed week is no better than the same day; the SMA5 exit is
        ideas = [{**idea(d, "calm", 0.0, same_day=0.0), "week_holds": {"sma5": {"excess_pct": 2.0 + i % 3,
                                                                                  "beta_excess_pct": 2.0 + i % 3}}}
                 for i, d in enumerate(days(14))]
        rec = ta.track_record("periklis", [hold], ideas, set())["S1"]
        self.assertTrue(rec["proven"], rec)
        self.assertEqual(ta.track_record("periklis", [{**hold, "hold_rule": "fixed"}], ideas, set())["S1"]["mean_pct"],
                         0.0)
        self.assertIn("μέσο 5 ημερών", ta.effect_label(hold))


if __name__ == "__main__":
    unittest.main()
