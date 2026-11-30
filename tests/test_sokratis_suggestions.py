"""Owner 2026-11-30: Sokratis proposes to the traders without approval and changing nothing; his proposals are
measured out of sample on one yardstick."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import date

import agent_learning_control_plane as learning
import market_intel_db
import sokratis_suggestions as ss
from jarvis_report import render


def lesson(criterion: str, agent: str = "koulis", status: str = "candidate", created: str = "2026-11-10") -> dict:
    return {"lesson_id": criterion, "target_agent": agent, "criterion_id": criterion, "status": status,
            "created_at": created, "proposed_change": criterion}


class ParseTests(unittest.TestCase):
    def test_lesson_kinds(self) -> None:
        cat = ss.parse(lesson("category:avoid:yankos:support_bounce_swing:long:market_cap=mega"))
        self.assertEqual((cat["action"], cat["scope"]["playbook"], cat["condition"]),
                         ("avoid", "support_bounce_swing", {"market_cap": "mega"}))
        entry = ss.parse(lesson("results_entry:drift5:growth_bucket=<-10%:worse", agent="periklis"))
        self.assertEqual((entry["action"], entry["scope"], entry["condition"]),
                         ("avoid", {"agent": "periklis", "direction": "long"},
                          {"results_growth_bucket": "<-10%", "results_this_week": "yes"}))
        self.assertEqual(ss.parse(lesson("results_entry:drift5:pr_profit=loss:worse", agent="yankos"))["condition"],
                         {"pr_profit": "loss", "results_this_week": "yes"})
        hold = ss.parse(lesson("holding_by_category:week:sector=Materials:avoid", agent="yankos"))
        self.assertEqual((hold["action"], hold["condition"]), ("close_same_day", {"sector": "Materials"}))
        rule = ss.parse(lesson("jarvis_loss_rule:direction=long|playbook=rsi2_mean_reversion", agent="sokratis"))
        self.assertEqual((rule["action"], rule["scope"], rule["condition"]),
                         ("avoid", {"direction": "long", "playbook": "rsi2_mean_reversion"}, {}))
        self.assertEqual(ss.parse(lesson("hold_compare:yankos:support_bounce_swing:long:week_vs_month"))["action"],
                         "hold_week")
        self.assertIsNone(ss.parse(lesson("results:drift5:growth_bucket=<-10%:worse", agent="giannis")))  # not a trader's
        self.assertIsNone(ss.parse(lesson("thesis_exit:yankos:x:long:week", agent="position_monitor")))

    def test_unknown_stays_unknown_and_a_swing_long_never_gets_close_same_day(self) -> None:
        avoid = ss.parse(lesson("category:avoid:yankos:pb:long:market_cap=mega"))
        idea = {"agent": "yankos", "playbook": "pb", "direction": "long", "categories": {"market_cap": "unknown"}}
        self.assertEqual(ss.condition_state(idea, avoid), "unknown")
        idea["categories"]["market_cap"] = "mid"
        self.assertEqual(ss.condition_state(idea, avoid), "not_met")
        close = ss.parse(lesson("holding_by_category:week:sector=Energy:avoid", agent="yankos"))
        self.assertFalse(ss.in_scope(idea, close, {"pb"}))  # owner 2026-11-05
        self.assertTrue(ss.in_scope(idea, close, set()))


class RunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()
        (self.root / "output").mkdir()
        with closing(market_intel_db.connect(self.root / "data" / "market_intel.db")) as conn:
            learning.init_schema(conn)
            for criterion, agent in (("category:avoid:yankos:pb:long:volatility=very_high", "koulis"),
                                     ("category:prefer:yankos:pb:long:volatility=calm", "koulis")):
                learning.upsert_lesson_candidate(conn, target_agent=agent, task_id="paper_trading", rubric_version="r",
                                                 criterion_id=criterion, support_count=1,
                                                 proposal={"proposed_change": criterion}, evidence={})
            conn.execute("UPDATE agent_lesson_candidates SET created_at='2026-11-10T00:00:00+00:00'")
            conn.commit()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_morning_suggestions_use_what_the_board_tells_and_change_nothing(self) -> None:
        (self.root / "output" / "yankos_strategy_latest.json").write_text(json.dumps({"results": [
            {"ticker": "AAA", "playbook_name": "pb", "trade_direction": "long", "post_gate_verdict": "candidate",
             "atr_14_pct": 7.0},
            {"ticker": "BBB", "playbook_name": "pb", "trade_direction": "long", "post_gate_verdict": "candidate",
             "atr_14_pct": 3.0},
            {"ticker": "CCC", "playbook_name": "pb", "trade_direction": "long", "post_gate_verdict": "watch",
             "atr_14_pct": 7.0}]}), encoding="utf-8")
        result = ss.suggest(self.root, date(2026, 11, 30))
        self.assertEqual((result["candidates"], result["with_suggestions"]), (2, 1))
        self.assertEqual([(r["ticker"], r["suggestions"][0]["action"]) for r in result["rows"]], [("AAA", "avoid")])
        self.assertTrue(result["authority"].startswith("proposal only"))
        self.assertTrue((self.root / "output" / "sokratis" / "suggestions_latest.md").exists())

    def test_measured_out_of_sample_one_observation_per_session(self) -> None:
        db = self.root / "data" / "paper_learning.db"
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("CREATE TABLE paper_trade_ledger (record_id TEXT, session_date TEXT, kind TEXT, complete INT,"
                         " record_json TEXT, recorded_at TEXT)")
            conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT, holding_class TEXT, rule TEXT,"
                         " excess_pct REAL)")
            k = 0
            for day in ("2026-11-05", "2026-11-12", "2026-11-13"):
                for vol, excess in (("very_high", -3.0), ("normal", 1.0), ("calm", 2.0)):
                    k += 1
                    rec = {"record_id": f"r{k}", "agent": "yankos", "playbook": "pb", "direction": "long",
                           "categories": {"volatility": vol}}
                    conn.execute("INSERT INTO paper_trade_ledger VALUES (?,?,?,?,?,?)",
                                 (f"r{k}", day, "shadow_candidate", 1, json.dumps(rec), "t"))
                    conn.execute("INSERT INTO paper_holding_shadows VALUES (?,?,?,?)", (f"r{k}", "week", "fixed", excess))
            conn.commit()
        result = ss.evaluate(self.root)
        self.assertEqual(result["avoid"]["sessions"], 2)  # 11/05 is before the lessons existed: not counted
        self.assertEqual(result["avoid"]["mean_daily_difference_pct"], -4.5)  # -3 against the mean of 1 and 2
        self.assertEqual(result["prefer"]["mean_daily_difference_pct"], 3.0)  # 2 against the mean of -3 and 1

    def _ledger(self, records: list[tuple[str, dict, float]]) -> None:
        db = self.root / "data" / "paper_learning.db"
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("CREATE TABLE paper_trade_ledger (record_id TEXT, session_date TEXT, kind TEXT, complete INT,"
                         " record_json TEXT, recorded_at TEXT)")
            conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT, holding_class TEXT, rule TEXT,"
                         " excess_pct REAL)")
            for k, (day, categories, excess) in enumerate(records):
                rec = {"record_id": f"r{k}", "agent": "yankos", "playbook": "pb", "direction": "long",
                       "categories": categories}
                conn.execute("INSERT INTO paper_trade_ledger VALUES (?,?,?,?,?,?)",
                             (f"r{k}", day, "shadow_candidate", 1, json.dumps(rec), "t"))
                conn.execute("INSERT INTO paper_holding_shadows VALUES (?,?,?,?)", (f"r{k}", "week", "fixed", excess))
            conn.commit()

    def test_market_side_lessons_read_the_market_as_learning_does(self) -> None:
        # code review 2026-12-01: the ledger does not store the market's sides; without the timeline every
        # market_* condition stayed unknown and those lessons were never measured
        (self.root / "output" / "market_state_review_latest.json").write_text(json.dumps({"timeline": [
            {"session": "2026-11-11", "rewards": "shorts"}, {"session": "2026-11-12", "rewards": "longs"}]}),
            encoding="utf-8")
        self._ledger([("2026-11-12", {}, -2.0), ("2026-11-13", {}, 1.0), ("2026-11-12", {}, 0.0),
                      ("2026-11-13", {}, 3.0)])
        ideas = ss.load_ideas(self.root / "data" / "paper_learning.db", self.root)
        self.assertEqual({i["session_date"]: i["categories"]["market_rewards"] for i in ideas},
                         {"2026-11-12": "shorts", "2026-11-13": "longs"})  # the reading of the night before
        avoid = ss.parse(lesson("category:avoid:yankos:pb:long:market_rewards=shorts"))
        self.assertEqual([ss.condition_state(i, avoid) for i in ideas if i["session_date"] == "2026-11-12"],
                         ["met", "met"])
        self.assertEqual(ss.load_ideas(self.root / "data" / "paper_learning.db")[0]["categories"], {})  # no root

    def test_a_runway_lesson_uses_the_ledgers_name(self) -> None:
        entry = ss.parse(lesson("results_entry:drift5:runway_bucket=<12m:worse", agent="yankos"))
        self.assertEqual(entry["condition"], {"results_runway": "<12m", "results_this_week": "yes"})

    def test_a_field_no_record_carries_is_never_applicable_not_pending(self) -> None:
        with closing(market_intel_db.connect(self.root / "data" / "market_intel.db")) as conn:
            learning.upsert_lesson_candidate(conn, target_agent="yankos", task_id="earnings_journal", rubric_version="r",
                                             criterion_id="results_entry:drift5:pr_verified=no:worse", support_count=1,
                                             proposal={"proposed_change": "x"}, evidence={})
            conn.commit()
        (self.root / "output" / "yankos_strategy_latest.json").write_text(json.dumps({"results": [
            {"ticker": "AAA", "playbook_name": "pb", "trade_direction": "long", "post_gate_verdict": "candidate",
             "atr_14_pct": 7.0}]}), encoding="utf-8")
        result = ss.suggest(self.root, date(2026, 11, 30))
        self.assertEqual(result["lessons_never_applicable"], {"pr_verified": 1})
        self.assertEqual(result["pending_on_later_data"], 0)  # no longer counted as waiting for the pre-open
        md = (self.root / "output" / "sokratis" / "suggestions_latest.md").read_text(encoding="utf-8")
        self.assertIn("pr_verified (1)", md)
        report, _ = render({"day": "2026-11-30", "sections": {"sokratis": {"today": {
            "session_date": "2026-11-30", "candidates": 1, "with_suggestions": 1, "pending_on_later_data": 0,
            "lessons_never_applicable": {"pr_verified": 1}}}}})
        self.assertIn("δεν εφαρμόζονται ποτέ, γιατί το πεδίο τους δεν καταγράφεται: pr_verified (1)", report)

    def test_the_report_says_whether_the_proposals_were_right(self) -> None:
        section = {"today": {"session_date": "2026-12-01", "candidates": 250, "with_suggestions": 40,
                             "pending_on_later_data": 900},
                   "measured": {"avoid": {"ideas": 10, "sessions": 5, "mean_daily_difference_pct": 0.7},
                                "prefer": {"ideas": 10, "sessions": 5, "mean_daily_difference_pct": 0.4}}}
        md, _ = render({"day": "2026-12-01", "sections": {"sokratis": section}})
        self.assertIn("Ο Sokratis προτείνει για τη συνεδρία 2026-12-01: 40 από 250", md)
        self.assertIn("«απόφυγε» πήγαν +0.70", md)
        self.assertIn("η πρόταση δεν βγαίνει σωστή ως τώρα", md)
        self.assertIn("η πρόταση βγαίνει σωστή (πήγαν καλύτερα)", md)


if __name__ == "__main__":
    unittest.main()
