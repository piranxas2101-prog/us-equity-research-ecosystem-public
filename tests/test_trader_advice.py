"""Owner 2026-11-30: each trader follows a Sokratis proposal only once it proved right on his own ideas (pre-registered
test); rehearsal - written and measured, nothing reads it. Owner 2026-12-12 (docs/agent_reviews/2026-12-12/sokratis.md,
«κάνε και τα 2»): the test counts independent 5-session windows with one value per ticker, is judged once a month on
holds ended before the 1st, counts identical proposals once, and only avoid / prefer can be followed."""
from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import agent_learning_control_plane as learning
import market_intel_db
import trader_advice as ta
from jarvis_report import render

AVOID = {"lesson_id": "L1", "action": "avoid", "created": "2026-06-01", "text": "avoid very high volatility",
         "scope": {"agent": "periklis", "playbook": "pb", "direction": "long"}, "condition": {"volatility": "very_high"},
         "status": "candidate"}
START = date(2026, 7, 1)


def idea(day: str, vol: str, excess: float, agent: str = "periklis", same_day: float | None = None,
         beta: float | None | str = "same", same_day_beta: float | None | str = "same", ticker: str = "T",
         exit_date: str | None = None) -> dict:
    """``beta`` / ``same_day_beta``: the beta-adjusted figures (owner 2026-12-10); by default the same as the plain ones."""
    return {"record_id": f"{day}{vol}{excess}{agent}{ticker}", "session_date": day, "agent": agent, "playbook": "pb",
            "direction": "long", "ticker": ticker, "categories": {"volatility": vol}, "excess_pct": excess,
            "same_day_pct": same_day, "beta_excess_pct": excess if beta == "same" else beta,
            "same_day_beta_pct": same_day if same_day_beta == "same" else same_day_beta,
            "hold_exit_date": exit_date or (date.fromisoformat(day) + timedelta(days=4)).isoformat()}


def days(n: int) -> list[str]:
    return [(START + timedelta(days=i)).isoformat() for i in range(n)]


def market(n: int, flagged: float = -2.0, rest: float = 1.0, **kw) -> list[dict]:
    """Three very-high-volatility tickers and three normal ones every session, varying a little by session."""
    return [x for i, d in enumerate(days(n)) for k in range(3)
            for x in (idea(d, "very_high", flagged - (i + k) % 3, ticker=f"V{k}", **kw),
                      idea(d, "normal", rest + (i + k) % 2, ticker=f"N{k}", **kw))]


class WindowTests(unittest.TestCase):
    """The unit is a 5-session window with one value per ticker, not a session."""

    def test_the_same_basket_for_three_weeks_is_not_ten_independent_observations(self) -> None:
        rec = ta.track_record("periklis", [AVOID], market(15), set())["L1"]
        self.assertEqual((rec["windows"], rec["sessions"]), (3, 15))
        self.assertFalse(rec["proven"])
        self.assertIn("πενθήμερα", rec["reason"])

    def test_fifty_sessions_of_a_clear_effect_are_proven(self) -> None:
        rec = ta.track_record("periklis", [AVOID], market(50), set())["L1"]
        self.assertEqual(rec["windows"], 10)
        self.assertTrue(rec["proven"], rec)

    def test_a_ticker_repeated_inside_a_window_counts_once(self) -> None:
        ideas = [idea(d, "very_high", -10.0, ticker="A") for d in days(5)] + [idea(days(1)[0], "very_high", 0.0,
                                                                                    ticker="B")]
        ideas += [idea(d, "normal", 0.0, ticker="N") for d in days(5)]
        values, sessions = ta.window_effects("periklis", AVOID, ideas, set())
        self.assertEqual((values, sessions), ([-5.0], 5))  # A once (-10) and B once (0), not -50/6


class BetaTests(unittest.TestCase):
    """Owner 2026-12-10: a proposal is proven only if it is also right beta-adjusted (stock minus beta x SPY)."""

    def test_a_proposal_right_only_through_beta_is_not_followed(self) -> None:
        ideas = [x for i, d in enumerate(days(60)) for k in range(2)
                 for x in (idea(d, "very_high", -2.0 - (i + k) % 3, beta=0.5 + (i + k) % 2, ticker=f"V{k}"),
                           idea(d, "normal", 1.0, beta=0.5, ticker=f"N{k}"))]
        rec = ta.track_record("periklis", [AVOID], ideas, set())["L1"]
        self.assertFalse(rec["proven"])
        self.assertIn("beta", rec["reason"])
        self.assertEqual(rec["beta_windows"], 12)

    def test_with_beta_unknown_a_proposal_cannot_be_proven(self) -> None:
        rec = ta.track_record("periklis", [AVOID], market(60, beta=None), set())["L1"]
        self.assertEqual((rec["proven"], rec["beta_windows"]), (False, 0))


class FollowableTests(unittest.TestCase):
    """Owner 2026-12-12: hold and one-slot proposals are measured, never followed."""

    def test_a_hold_proposal_that_passes_is_still_not_followed(self) -> None:
        hold = {**AVOID, "lesson_id": "H1", "action": "hold_week", "condition": {"volatility": "calm"}}
        right = [idea(d, "calm", 2.0 + (i + k) % 3, same_day=0.0, ticker=f"C{k}")
                 for i, d in enumerate(days(60)) for k in range(2)]
        rec = ta.track_record("periklis", [hold], right, set())["H1"]
        self.assertEqual((rec["passes_test"], rec["followable"], rec["proven"]), (True, False, False))
        self.assertIn("δεν ακολουθείται", rec["reason"])

    def test_an_sma5_hold_is_judged_on_the_sma5_exit(self) -> None:
        # code review 2026-12-11: the fixed week is no better than the same day; the SMA5 exit is
        hold = {**AVOID, "lesson_id": "S1", "action": "hold_week", "hold_rule": "sma5", "condition": {}}
        ideas = [{**idea(d, "calm", 0.0, same_day=0.0, ticker=f"C{k}"),
                  "week_holds": {"sma5": {"excess_pct": 2.0 + (i + k) % 3, "beta_excess_pct": 2.0 + (i + k) % 3}}}
                 for i, d in enumerate(days(60)) for k in range(2)]
        self.assertTrue(ta.track_record("periklis", [hold], ideas, set())["S1"]["passes_test"])
        self.assertEqual(ta.track_record("periklis", [{**hold, "hold_rule": "fixed"}], ideas, set())["S1"]["mean_pct"],
                         0.0)
        self.assertIn("μέσο 5 ημερών", ta.effect_label(hold))


class TrackRecordTests(unittest.TestCase):
    def test_the_same_proposal_is_not_proven_for_another_trader(self) -> None:
        # character: Yankos's ideas tell a different story, so he does not follow it
        yankos = {**AVOID, "scope": {**AVOID["scope"], "agent": "yankos"}}
        rec = ta.track_record("yankos", [yankos], market(60), set())
        self.assertFalse(rec["L1"]["proven"])
        self.assertIn("λίγο δείγμα", rec["L1"]["reason"])

    def test_wrong_direction_and_out_of_sample_only(self) -> None:
        wrong = market(60, flagged=3.0)
        rec = ta.track_record("periklis", [AVOID], wrong, set())["L1"]
        self.assertEqual((rec["proven"], rec["reason"]), (False, "δεν βγαίνει σωστή για μένα"))
        late = {**AVOID, "created": "2026-12-01"}  # created after these sessions: they are in sample, not counted
        self.assertEqual(ta.track_record("periklis", [late], wrong, set())["L1"]["windows"], 0)

    def test_unknown_categories_are_in_neither_group(self) -> None:
        ideas = [idea(d, "unknown", -9.0) for d in days(60)]
        self.assertEqual(ta.track_record("periklis", [AVOID], ideas, set())["L1"]["windows"], 0)

    def test_identical_proposals_are_one_test(self) -> None:
        twin = {**AVOID, "lesson_id": "L2", "text": "the same finding from another lesson"}
        rows = ta.track_record("periklis", [AVOID, twin], market(60), set())
        self.assertEqual((rows["L1"]["same_test_as"], rows["L2"]["proven"]), (2, rows["L1"]["proven"]))
        self.assertEqual(rows["L1"]["p_holm"], round(rows["L1"]["p"], 6))  # a family of one, not two

    def test_only_holds_ended_before_the_date_are_read(self) -> None:
        ideas = market(60)
        before = days(60)[-1]
        late = ta.track_record("periklis", [AVOID], ideas, set(), before=before)["L1"]["sessions"]
        self.assertEqual(late, 55)  # the last 4 sessions' holds end on or after the date
        unknown_exit = [{**i, "hold_exit_date": None} for i in ideas]
        self.assertEqual(ta.track_record("periklis", [AVOID], unknown_exit, set(), before=before)["L1"]["windows"], 0)


class ResultsWeekTests(unittest.TestCase):
    """Owner 2026-12-28 («Ναι, διόρθωσέ τη»): a lesson about a company's results is compared only with the other
    companies that also announced that week, not with those that announced nothing."""

    LESSON = {**AVOID, "lesson_id": "R1", "condition": {"results_gross_margin": "worsening", "results_this_week": "yes"}}

    @staticmethod
    def week(n: int, bad: float, good: float, none: float) -> list[dict]:
        out = []
        for i, d in enumerate(days(n)):
            for k, (week, margin, base) in enumerate((("yes", "worsening", bad), ("yes", "improving", good),
                                                      ("no", "worsening", none), ("unknown", "improving", 50.0))):
                out.append({**idea(d, "normal", base + i % 2, ticker=f"T{k}"),
                            "categories": {"results_this_week": week, "results_gross_margin": margin}})
        return out

    def test_only_ideas_with_results_that_week_are_compared(self) -> None:
        values, _ = ta.window_effects("periklis", self.LESSON, self.week(5, 1.0, 2.0, -3.0), set())
        self.assertEqual(values, [-1.0])  # 1 against 2; not against the -3 without results or the unknown

    def test_a_results_week_that_only_lifts_everyone_proves_nothing(self) -> None:
        lesson = {**self.LESSON, "action": "prefer"}
        rec = ta.track_record("periklis", [lesson], self.week(60, 3.0, 3.0, 0.0), set())["R1"]
        self.assertEqual((rec["windows"], rec["mean_pct"], rec["proven"]), (12, 0.0, False))

    def test_a_lesson_about_having_results_at_all_still_reads_everyone(self) -> None:
        lesson = {**self.LESSON, "condition": {"results_this_week": "yes"}}
        values, _ = ta.window_effects("periklis", lesson, self.week(5, 1.0, 3.0, 0.0), set())
        self.assertEqual(values, [2.0])

    def test_the_test_is_a_new_version_so_the_months_judgement_is_made_again(self) -> None:
        self.assertEqual(ta.TEST["version"], 3)
        self.assertEqual((ta.TEST["min_windows"], ta.TEST["margin_pct"], ta.TEST["alpha"]), (10, 0.5, 0.05))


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
            conn.execute("UPDATE agent_lesson_candidates SET created_at='2026-06-01T00:00:00+00:00'")
            conn.commit()
            self.lesson = conn.execute("SELECT lesson_id FROM agent_lesson_candidates").fetchone()[0]
        with closing(sqlite3.connect(self.root / "data" / "paper_learning.db")) as conn:
            conn.execute("CREATE TABLE paper_trade_ledger (record_id TEXT, session_date TEXT, kind TEXT, complete INT,"
                         " record_json TEXT, recorded_at TEXT)")
            conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT, holding_class TEXT, rule TEXT,"
                         " excess_pct REAL, beta_excess_pct REAL, exit_date TEXT)")
            n = 0
            for i, d in enumerate(days(120)):
                for k in range(3):
                    for vol, excess in (("very_high", -2.0 - (i + k) % 3), ("normal", 1.0 + (i + k) % 2)):
                        n += 1
                        rec = {"record_id": f"r{n}", "agent": "periklis", "playbook": "pb", "direction": "long",
                               "ticker": f"{vol[0]}{k}", "categories": {"volatility": vol}}
                        exit_date = (date.fromisoformat(d) + timedelta(days=4)).isoformat()
                        conn.execute("INSERT INTO paper_trade_ledger VALUES (?,?,?,?,?,?)",
                                     (f"r{n}", d, "shadow_candidate", 1, json.dumps(rec), "t"))
                        conn.execute("INSERT INTO paper_holding_shadows VALUES (?,?,?,?,?,?)",
                                     (f"r{n}", "week", "fixed", excess, excess, exit_date))
            conn.commit()
        self.day = date(2026, 10, 28)  # a Wednesday; judged on holds ended before 2026-10-01
        proposals = {"session_date": self.day.isoformat(), "rows": [
            {"agent": "periklis", "ticker": "v0", "playbook": "pb", "direction": "long",
             "suggestions": [{"lesson_id": self.lesson, "action": "avoid", "status": "candidate", "text": "avoid"}]}]}
        (self.root / "output" / "sokratis" / f"suggestions_{self.day.isoformat()}.json").write_text(
            json.dumps(proposals), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_decide_writes_follow_with_reason_in_rehearsal(self) -> None:
        result = ta.decide(self.root, self.day)
        self.assertEqual((result["mode"], result["judged_on"]), ("rehearsal", "2026-10-01"))
        self.assertEqual(result["proven"]["periklis"], [self.lesson])
        (row,) = result["decisions"]
        self.assertEqual((row["decisions"][0]["decision"], row["would_change"]), ("follow", ["δεν μπαίνει"]))
        self.assertGreaterEqual(row["decisions"][0]["windows"], 10)
        self.assertTrue(result["authority"].startswith("rehearsal"))
        self.assertEqual(ta.decide(self.root, date(2026, 12, 21))["mode"], "rehearsal_until_wired")

    def test_the_months_judgement_is_kept_not_retested_every_morning(self) -> None:
        ta.decide(self.root, self.day)
        path = self.root / ta.OUT / "judgement_2026-10.json"
        stored = json.loads(path.read_text(encoding="utf-8"))
        stored["proven"]["periklis"] = []  # a later morning of the month reads the stored judgement as it is
        path.write_text(json.dumps(stored), encoding="utf-8")
        self.assertEqual(ta.decide(self.root, date(2026, 10, 29))["proven"]["periklis"], [])
        stored["test"] = {**ta.TEST, "version": 1}  # made under another test: judged again
        path.write_text(json.dumps(stored), encoding="utf-8")
        self.assertEqual(ta.decide(self.root, date(2026, 10, 29))["proven"]["periklis"], [self.lesson])

    def test_a_failed_load_does_not_freeze_the_months_judgement(self) -> None:
        # code review 2026-12-13 R2: a locked or empty ledger on the 1st must not be kept as the month's judgement
        good = self.root / "data" / "paper_learning.db"
        hidden = self.root / "data" / "paper_learning.db.away"
        good.rename(hidden)
        result = ta.judgement(self.root, self.day)
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["proven"]["periklis"], [])
        self.assertFalse((self.root / ta.OUT / "judgement_2026-10.json").exists())
        hidden.rename(good)  # the next morning reads the data and keeps that judgement
        self.assertEqual(ta.judgement(self.root, self.day)["proven"]["periklis"], [self.lesson])
        self.assertTrue((self.root / ta.OUT / "judgement_2026-10.json").exists())

    def test_evaluate_applies_what_was_accepted_before_the_session_to_that_days_ideas(self) -> None:
        ta.decide(self.root, self.day)
        result = ta.evaluate(self.root)
        avoid = result["traders"]["periklis"]["avoid"]
        self.assertEqual(avoid["sessions"], 1)
        self.assertLess(avoid["acted_minus_rest_pct"], 0)  # the skipped idea did worse: right
        self.assertEqual(result["traders"]["yankos"]["avoid"]["sessions"], 0)

    def test_evaluate_skips_weekend_decisions(self) -> None:
        saturday = date(2026, 10, 31)
        proposals = json.loads((self.root / "output" / "sokratis" / f"suggestions_{self.day.isoformat()}.json")
                               .read_text(encoding="utf-8"))
        (self.root / "output" / "sokratis" / f"suggestions_{saturday.isoformat()}.json").write_text(
            json.dumps({**proposals, "session_date": saturday.isoformat()}), encoding="utf-8")
        ta.decide(self.root, saturday)
        self.assertEqual(ta.evaluate(self.root)["rehearsal_days"], 0)

    def test_the_report_shows_each_traders_acceptances(self) -> None:
        section = {"traders_today": {"mode": "rehearsal", "followed": 3, "proven": {"yankos": 0, "periklis": 1}},
                   "traders_measured": {"periklis": {"avoid": {"sessions": 4, "acted_minus_rest_pct": -0.8},
                                                     "hold": {"sessions": 0, "gain_pct": None}}}}
        md, _ = render({"day": "2026-12-01", "sections": {"sokratis": section}})
        self.assertIn("yankos 0, periklis 1", md)
        self.assertIn("periklis, οι δικές του αποφάσεις στην πρόβα: όσα θα απέφευγε -0.8", md)


class OneSlotTests(unittest.TestCase):
    """Owner 2026-12-13: one slot is measured as following it would act - the ideas after the strategy's strongest
    that day (they would be dropped) against the strongest (it is kept)."""

    ONE = {**AVOID, "lesson_id": "O1", "action": "one_slot", "condition": {}}

    def test_the_extra_ideas_against_the_first(self) -> None:
        ideas = [{**idea(d, "x", 2.0 + i % 3 if k == 0 else -1.0 - (i + k) % 2, ticker=f"T{k}"), "signal_score": 9 - k}
                 for i, d in enumerate(days(50)) for k in range(3)]
        rec = ta.track_record("periklis", [self.ONE], ideas, set())["O1"]
        self.assertEqual(rec["windows"], 10)
        self.assertLess(rec["mean_pct"], -2.5)  # the dropped ideas did worse than the kept one: right
        self.assertEqual((rec["passes_test"], rec["proven"]), (True, False))  # measured, never followed

    def test_a_session_with_an_unknown_score_or_one_idea_is_left_out(self) -> None:
        d1, d2 = days(2)
        ideas = [{**idea(d1, "x", 1.0, ticker="A"), "signal_score": None},
                 {**idea(d1, "x", 0.0, ticker="B"), "signal_score": 5},
                 {**idea(d2, "x", 1.0, ticker="A"), "signal_score": 5}]
        self.assertEqual(ta.window_effects("periklis", self.ONE, ideas, set()), ([], 0))


class HoldVersusTests(unittest.TestCase):
    def test_a_week_vs_month_lesson_waits_for_the_month_to_end_before_the_date(self) -> None:
        hold = {**AVOID, "lesson_id": "M1", "action": "hold_week", "condition": {}, "versus": "month"}
        ideas = [{**idea(d, "x", 1.0, ticker=f"T{k}"),
                  "class_holds": {"month": {"fixed": {"excess_pct": 0.0, "beta_excess_pct": 0.0,
                                                      "exit_date": (date.fromisoformat(d) + timedelta(days=28))
                                                      .isoformat()}}}}
                 for d in days(60) for k in range(2)]
        before = days(60)[-1]
        values, sessions = ta.window_effects("periklis", hold, ideas, set(), before=before)
        self.assertEqual(sessions, 31)  # only months ended before the date, not the week alone
        self.assertTrue(all(v == 1.0 for v in values))


if __name__ == "__main__":
    unittest.main()
