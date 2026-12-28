"""Owner 2026-11-30: Sokratis proposes to the traders without approval and changing nothing; his proposals are
measured out of sample on one yardstick."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta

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

    def test_ideas_carry_the_beta_adjusted_figures_and_unknown_without_them(self) -> None:
        # owner 2026-12-10: the yardstick also beta-adjusted; a table stored before beta existed gives unknown
        self._ledger([("2026-11-12", {}, -2.0)])
        self.assertEqual([(i["beta_excess_pct"], i["same_day_beta_pct"])
                          for i in ss.load_ideas(self.root / "data" / "paper_learning.db")], [(None, None)])
        db = self.root / "data" / "paper_learning.db"
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("ALTER TABLE paper_holding_shadows ADD COLUMN beta_excess_pct REAL")
            conn.execute("UPDATE paper_holding_shadows SET beta_excess_pct = -0.5")
            conn.execute("INSERT INTO paper_holding_shadows VALUES ('r0','day','fixed',1.0, 0.25)")
            conn.commit()
        idea = ss.load_ideas(db)[0]
        self.assertEqual((idea["excess_pct"], idea["beta_excess_pct"], idea["same_day_pct"], idea["same_day_beta_pct"]),
                         (-2.0, -0.5, 1.0, 0.25))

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
        with closing(market_intel_db.connect(self.root / "data" / "market_intel.db")) as conn:
            learning.upsert_lesson_candidate(conn, target_agent="koulis", task_id="paper_trading", rubric_version="r",
                                             criterion_id="category:avoid:yankos:pb:long:open_recheck=demoted",
                                             support_count=1, proposal={"proposed_change": "y"}, evidence={})
            conn.commit()
        # a field the ledger adds only at the entry (the pre-open recheck) is knowable later, not "never"
        self._ledger([("2026-11-12", {"volatility": "normal", "open_recheck": "kept"}, 1.0)])
        result = ss.suggest(self.root, date(2026, 11, 30))
        self.assertEqual(result["lessons_never_applicable"], {"pr_verified": 1})
        self.assertEqual(result["pending_on_later_data"], 1)  # the open_recheck lesson waits; pr_verified does not
        md = (self.root / "output" / "sokratis" / "suggestions_latest.md").read_text(encoding="utf-8")
        self.assertIn("pr_verified (1)", md)
        report, _ = render({"day": "2026-11-30", "sections": {"sokratis": {"today": {
            "session_date": "2026-11-30", "candidates": 1, "with_suggestions": 1, "pending_on_later_data": 0,
            "lessons_never_applicable": {"pr_verified": 1}}}}})
        self.assertIn("δεν εφαρμόζονται ποτέ, γιατί το πεδίο τους δεν καταγράφεται: pr_verified (1)", report)

    def _board(self) -> None:
        (self.root / "output" / "yankos_strategy_latest.json").write_text(json.dumps({"results": [
            {"ticker": "AAA", "playbook_name": "pb", "trade_direction": "long", "post_gate_verdict": "candidate",
             "atr_14_pct": 7.0},
            {"ticker": "WWW", "playbook_name": "pb", "trade_direction": "long", "post_gate_verdict": "watch",
             "atr_14_pct": 7.0},
            {"ticker": "VVV", "playbook_name": "pb", "trade_direction": "long", "post_gate_verdict": "watch",
             "atr_14_pct": 3.0},
            {"ticker": "FFF", "playbook_name": "pb", "trade_direction": "flat", "post_gate_verdict": "watch"},
            {"ticker": "RRR", "playbook_name": "pb", "trade_direction": "flat", "post_gate_verdict": "reject"}]}),
            encoding="utf-8")

    def test_watch_ideas_get_suggestions_apart_and_are_recorded_on_trading_days(self) -> None:
        # owner 2026-12-01: Sokratis also looks at the watch ideas, to learn from more examples
        import sokratis_watch
        self._board()
        result = ss.suggest(self.root, date(2026, 11, 30))  # a Monday
        self.assertEqual([r["ticker"] for r in result["rows"]], ["AAA"])  # the traders' rehearsal reads only these
        self.assertEqual((result["watch"], result["watch_with_suggestions"], result["watch_recorded"]), (2, 1, 2))
        self.assertEqual([(r["ticker"], r["suggestions"][0]["action"]) for r in result["watch_rows"]],
                         [("WWW", "avoid")])
        md = (self.root / "output" / "sokratis" / "suggestions_latest.md").read_text(encoding="utf-8")
        self.assertIn("Ιδέες watch (μόνο για μάθηση): 2 · με πρόταση 1", md)
        self.assertIn("1 ιδέες watch: απόφυγε — category:avoid:yankos:pb:long:volatility=very_high", md)
        self.assertEqual(ss.suggest(self.root, date(2026, 11, 30))["watch_recorded"], 0)  # once per session
        self.assertEqual(ss.suggest(self.root, date(2026, 11, 28))["watch_recorded"], 0)  # a Saturday: no session
        self.assertEqual(sokratis_watch.status(self.root)["recorded"], 2)

    def test_watch_ideas_are_measured_on_the_candidates_yardstick(self) -> None:
        import pandas as pd
        import holding_shadow as hs
        import sokratis_watch

        days = pd.bdate_range("2026-11-10", periods=8)
        bars = {"SPY": [100.0] * 8, "WWW": [10, 10, 10, 10, 11, 12, 12, 12], "VVV": [10.0] * 8}
        frames = {t: pd.DataFrame({"Open": v, "High": v, "Low": v, "Close": v}, index=days, dtype=float)
                  for t, v in bars.items()}
        ideas = [{"agent": "yankos", "ticker": t, "playbook": "pb", "direction": "long",
                  "categories": {"volatility": vol}} for t, vol in (("WWW", "very_high"), ("VVV", "normal"))]
        self.assertEqual(sokratis_watch.record(self.root, date(2026, 11, 11), ideas), 2)
        # two days later only the same-day holds are due; the 5-session ones wait (unknown, not zero)
        self.assertEqual(sokratis_watch.fill(self.root, today=date(2026, 11, 13), frames=frames.get), 2)
        self.assertEqual(sokratis_watch.load_ideas(self.root), [])
        added = sokratis_watch.fill(self.root, today=date(2026, 11, 30), frames=frames.get)
        self.assertEqual(added, 2)  # the week holds, once their 5 sessions are stored
        measured = {i["ticker"]: i for i in sokratis_watch.load_ideas(self.root)}
        same = hs.hold(frames["WWW"], date(2026, 11, 11), 5, "long", "fixed", 0.03, 0.06)
        self.assertEqual(measured["WWW"]["excess_pct"], same["result_pct"] - 0.0)  # the same code as the candidates
        self.assertEqual((measured["WWW"]["excess_pct"], measured["VVV"]["excess_pct"]), (20.0, 0.0))
        self.assertEqual(sokratis_watch.fill(self.root, today=date(2026, 11, 30), frames=frames.get), 0)  # once
        missing = {"agent": "yankos", "ticker": "GONE", "playbook": "pb", "direction": "long", "categories": {}}
        sokratis_watch.record(self.root, date(2026, 11, 11), [missing])
        tried: list[str] = []
        sokratis_watch.fill(self.root, today=date(2027, 1, 30), frames=lambda t: tried.append(t) or frames.get(t))
        self.assertNotIn("GONE", tried)  # no bars for 45 days: unknown for good, not tried on every pass

    def test_the_watch_measure_is_reported_apart_from_the_candidates(self) -> None:
        import sokratis_watch
        rows = [("2026-11-12", {"volatility": "very_high"}, -3.0), ("2026-11-12", {"volatility": "normal"}, 1.0)]
        self._ledger(rows)
        for k, (day, cats, excess) in enumerate([("2026-11-12", {"volatility": "very_high"}, 4.0),
                                                 ("2026-11-12", {"volatility": "normal"}, 1.0)]):
            idea = {"agent": "yankos", "ticker": f"W{k}", "playbook": "pb", "direction": "long", "categories": cats}
            sokratis_watch.record(self.root, date.fromisoformat(day), [idea])
            with closing(sqlite3.connect(self.root / "data" / "sokratis_watch.db")) as conn:
                conn.execute("INSERT INTO watch_hold VALUES (?,?,?,?,?,?,?,?)",
                             (sokratis_watch.record_id(date.fromisoformat(day), idea), "week", "fixed", "x", excess,
                              0.0, excess, "t"))
                conn.commit()
        result = ss.evaluate(self.root)
        self.assertEqual(result["avoid"]["mean_daily_difference_pct"], -4.0)  # candidates, as before
        self.assertEqual(result["watch"]["avoid"]["mean_daily_difference_pct"], 3.0)  # watch ideas, apart
        self.assertEqual((result["watch"]["recorded"], result["watch"]["measured"]), (2, 2))
        md, _ = render({"day": "2026-11-30", "sections": {"sokratis": {"measured_watch": result["watch"]}}})
        self.assertIn("Ιδέες watch (χωριστά): καταγεγραμμένες 2 σε 1 συνεδρίες, μετρημένες 2", md)
        self.assertIn("«απόφυγε» +3.00 μονάδες/μέρα σε 1 συνεδρίες (άγνωστο ακόμα αν ξεχωρίζει από την τύχη)", md)

    def test_the_traders_rehearsal_reads_the_candidates_only(self) -> None:
        import trader_advice as ta
        self._board()
        result = ta.decide(self.root, date(2026, 11, 30))
        self.assertEqual([d["ticker"] for d in result["decisions"]], ["AAA"])

    def test_the_report_says_whether_the_proposals_were_right(self) -> None:
        section = {"today": {"session_date": "2026-12-01", "candidates": 250, "with_suggestions": 40,
                             "pending_on_later_data": 900},
                   "measured": {"avoid": {"ideas": 10, "sessions": 5, "mean_daily_difference_pct": 0.7,
                                          "windows": 12, "interval_95_pct": [0.1, 1.3], "ideas_compared": 3},
                                "prefer": {"ideas": 10, "sessions": 5, "mean_daily_difference_pct": 0.4,
                                           "windows": 12, "interval_95_pct": [0.1, 0.7]}}}
        md, _ = render({"day": "2026-12-01", "sections": {"sokratis": section}})
        self.assertIn("Ο Sokratis προτείνει για τη συνεδρία 2026-12-01: 40 από 250", md)
        self.assertIn("«απόφυγε» πήγαν +0.70", md)
        self.assertIn("3 από 10 ιδέες είχαν όμοιες για σύγκριση", md)
        self.assertIn("η πρόταση δεν βγαίνει σωστή ως τώρα", md)
        self.assertIn("η πρόταση βγαίνει σωστή (πήγαν καλύτερα)", md)


class FairComparisonTests(unittest.TestCase):
    """Owner 2026-12-28 («Ναι, διόρθωσέ τη»): the proposals are measured inside the same strategy, side and
    results-week state, and a difference that luck explains is said so."""

    AVOID = {"lesson_id": "A", "action": "avoid", "created": "2026-06-01", "text": "t", "scope": {"agent": "yankos"},
             "condition": {"volatility": "high"}}

    @staticmethod
    def idea(day: str, playbook: str, vol: str, excess: float, results: str = "no") -> dict:
        return {"record_id": f"{day}{playbook}{vol}{results}{excess}", "session_date": day, "agent": "yankos",
                "playbook": playbook, "direction": "long", "excess_pct": excess,
                "categories": {"volatility": vol, "results_this_week": results}}

    def test_a_better_strategy_does_not_make_an_avoid_look_wrong(self) -> None:
        day = "2026-07-01"
        ideas = [self.idea(day, "good", "high", 9.0), self.idea(day, "good", "calm", 10.0),
                 self.idea(day, "bad", "calm", -5.0)]
        cell = ss.measure([self.AVOID], ideas, set())["avoid"]
        self.assertEqual((cell["mean_daily_difference_pct"], cell["ideas"], cell["ideas_compared"]), (-1.0, 1, 1))

    def test_results_weeks_are_compared_with_results_weeks(self) -> None:
        day = "2026-07-01"
        ideas = [self.idea(day, "p", "high", 3.0, "yes"), self.idea(day, "p", "calm", 4.0, "yes"),
                 self.idea(day, "p", "calm", 0.0, "no")]
        self.assertEqual(ss.measure([self.AVOID], ideas, set())["avoid"]["mean_daily_difference_pct"], -1.0)

    def test_a_flagged_idea_with_nothing_like_it_is_counted_as_not_compared(self) -> None:
        cell = ss.measure([self.AVOID], [self.idea("2026-07-01", "p", "high", 3.0),
                                         self.idea("2026-07-01", "q", "calm", 0.0)], set())["avoid"]
        self.assertEqual((cell["ideas"], cell["ideas_compared"], cell["sessions"], cell["mean_daily_difference_pct"]),
                         (1, 0, 0, None))

    def test_the_interval_is_over_windows_not_sessions(self) -> None:
        ideas = []
        for n in range(20):  # four windows: -1, -2, -1, -2, the same inside each
            day = (date(2026, 7, 1) + timedelta(days=n)).isoformat()
            ideas += [self.idea(day, "p", "high", -1.0 - (n // 5) % 2), self.idea(day, "p", "calm", 0.0)]
        cell = ss.measure([self.AVOID], ideas, set())["avoid"]
        self.assertEqual((cell["sessions"], cell["windows"]), (20, 4))
        low, high = cell["interval_95_pct"]
        self.assertAlmostEqual((low + high) / 2, -1.5)
        self.assertAlmostEqual(high - low, 2 * 3.18245 * 0.57735 / 2, places=2)

    def test_the_verdict(self) -> None:
        def v(action: str, mean: float | None, interval: list | None, windows: int = 12) -> str:
            return ss.verdict(action, {"mean_daily_difference_pct": mean, "interval_95_pct": interval,
                                       "windows": windows})
        self.assertEqual(v("avoid", 0.5, [-0.3, 1.4]), "luck")
        self.assertEqual(v("avoid", 0.5, [0.1, 0.9]), "wrong")
        self.assertEqual(v("avoid", -0.5, [-0.9, -0.1]), "right")
        self.assertEqual(v("prefer", 0.5, [0.1, 0.9]), "right")
        self.assertEqual(v("prefer", 0.5, [0.1, 0.9], windows=4), "small_sample")
        self.assertEqual(v("prefer", 0.5, None), "unknown")


class HoldRuleTests(unittest.TestCase):
    """Code review 2026-12-11: a week lesson of another exit rule (sma5, thesis, atr_bracket) became "hold about a week"
    and was measured on the fixed 5-session week, so Sokratis and the traders' test judged a rule nobody proposed."""

    def test_a_week_lesson_keeps_its_exit_rule_and_says_it(self) -> None:
        sma5 = ss.parse(lesson("holding_class:yankos:rsi2_mean_reversion:short:week:sma5", agent="yankos"))
        self.assertEqual((sma5["action"], sma5["hold_rule"]), ("hold_week", "sma5"))
        self.assertIn("μέσο 5 ημερών", ss.action_label(sma5))
        fixed = ss.parse(lesson("holding_class:yankos:pb:long:week:fixed", agent="yankos"))
        self.assertEqual(ss.action_label(fixed), ss.ACTION_GR["hold_week"])

    def test_the_hold_is_measured_on_its_own_rule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "paper_learning.db"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("CREATE TABLE paper_trade_ledger (record_id TEXT, session_date TEXT, kind TEXT,"
                             " complete INT, record_json TEXT, recorded_at TEXT)")
                conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT, holding_class TEXT, rule TEXT,"
                             " excess_pct REAL, beta_excess_pct REAL)")
                for k, (day, sma5) in enumerate((("2026-11-12", 2.0), ("2026-11-13", None))):
                    rec = {"record_id": f"r{k}", "agent": "yankos", "playbook": "pb", "direction": "short",
                           "categories": {}}
                    conn.execute("INSERT INTO paper_trade_ledger VALUES (?,?,?,?,?,?)",
                                 (f"r{k}", day, "shadow_candidate", 1, json.dumps(rec), "t"))
                    for cls, rule, value in (("week", "fixed", 0.5), ("day", "fixed", 0.0), ("week", "sma5", sma5)):
                        conn.execute("INSERT INTO paper_holding_shadows VALUES (?,?,?,?,?)",
                                     (f"r{k}", cls, rule, value, value))
                conn.commit()
            ideas = ss.load_ideas(db)
        sma5 = ss.parse(lesson("holding_class:yankos:pb:short:week:sma5", agent="yankos"))
        fixed = ss.parse(lesson("holding_class:yankos:pb:short:week:fixed", agent="yankos"))
        self.assertEqual([ss.hold_gain(i, sma5) for i in ideas], [2.0, None])  # pending sma5: unknown, not fixed
        self.assertEqual([ss.hold_gain(i, fixed) for i in ideas], [0.5, 0.5])
        self.assertEqual(ss.hold_gain(ideas[0], sma5, "beta_excess_pct"), 2.0)
        result = ss.measure([sma5], ideas, set())["hold_week"]
        self.assertEqual((result["ideas"], result["mean_daily_gain_pct"]), (1, 2.0))


class AgainstWhatItReplacesTests(unittest.TestCase):
    """Owner 2026-12-12/13 (RULES_REVIEW section 38): a week hold is measured against the hold it replaces, and a swing
    long is never measured against the same day; lessons the proposals cannot carry say they are taught only."""

    def test_week_vs_month_is_measured_against_the_month(self) -> None:
        compare = ss.parse(lesson("hold_compare:yankos:sbs:long:week_vs_month", agent="yankos"))
        self.assertEqual(ss.versus(compare), "month")
        idea = {"agent": "yankos", "playbook": "sbs", "direction": "long", "session_date": "2026-11-20",
                "excess_pct": 1.0, "same_day_pct": -3.0, "hold_exit_date": "2026-11-26",
                "class_holds": {"month": {"fixed": {"excess_pct": 2.5, "beta_excess_pct": 2.0,
                                                    "exit_date": "2026-12-18"}}}}
        self.assertEqual(ss.hold_gain(idea, compare), -1.5)  # the week did worse than the month: wrong
        self.assertEqual(ss.hold_last_exit(idea, compare), "2026-12-18")
        self.assertIsNone(ss.hold_gain({**idea, "class_holds": {}}, compare))  # month pending: unknown
        self.assertIsNone(ss.parse(lesson("hold_compare:yankos:sbs:long:month_vs_quarter", agent="yankos")))

    def test_a_swing_long_is_never_measured_against_the_same_day(self) -> None:
        idea = {"agent": "yankos", "playbook": "sbs", "direction": "long", "categories": {}}
        day = ss.parse(lesson("holding_class:yankos:sbs:long:week:fixed", agent="yankos"))
        month = ss.parse(lesson("hold_compare:yankos:sbs:long:week_vs_month", agent="yankos"))
        self.assertFalse(ss.in_scope(idea, day, {"sbs"}))
        self.assertTrue(ss.in_scope(idea, month, {"sbs"}))
        self.assertTrue(ss.in_scope(idea, day, set()))  # not a swing long: the same day is a real choice

    def test_load_ideas_carries_the_longer_classes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "paper_learning.db"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("CREATE TABLE paper_trade_ledger (record_id TEXT, session_date TEXT, kind TEXT,"
                             " complete INT, record_json TEXT, recorded_at TEXT)")
                conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT, holding_class TEXT, rule TEXT,"
                             " excess_pct REAL, beta_excess_pct REAL, exit_date TEXT)")
                conn.execute("INSERT INTO paper_trade_ledger VALUES (?,?,?,?,?,?)",
                             ("r1", "2026-11-02", "trade", 1, json.dumps({"record_id": "r1", "agent": "yankos"}), "t"))
                for cls, rule, value, ended in (("week", "fixed", 1.0, "2026-11-06"), ("day", "fixed", 0.0, "2026-11-02"),
                                                ("month", "fixed", 3.0, "2026-11-27")):
                    conn.execute("INSERT INTO paper_holding_shadows VALUES (?,?,?,?,?,?)",
                                 ("r1", cls, rule, value, value, ended))
                conn.commit()
            (idea,) = ss.load_ideas(db)
        self.assertEqual(idea["class_holds"]["month"]["fixed"],
                         {"excess_pct": 3.0, "beta_excess_pct": 3.0, "exit_date": "2026-11-27"})
        self.assertEqual(idea["hold_exit_date"], "2026-11-06")

    def test_lessons_the_proposals_cannot_carry_are_counted_as_taught_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "market_intel.db"
            with closing(market_intel_db.connect(db)) as conn:
                learning.init_schema(conn)
                for criterion, agent in (("sbs_review:yankos:sbs:long:no_chase_entry", "yankos"),
                                         ("holding_class:periklis:pb:long:month:fixed", "periklis"),
                                         ("category:avoid:yankos:pb:long:volatility=very_high", "koulis"),
                                         ("results:drift5:growth_bucket=<-10%:worse", "giannis")):
                    learning.upsert_lesson_candidate(conn, target_agent=agent, task_id="paper_trading",
                                                     rubric_version="r", criterion_id=criterion, support_count=1,
                                                     proposal={"proposed_change": criterion}, evidence={})
                conn.execute("UPDATE agent_lesson_candidates SET status='shadow'")
                conn.commit()
            self.assertEqual(ss.taught_not_proposed(db), {"holding_class": 1, "sbs_review": 1})
        import sokratis_strategy_teacher as teacher
        self.assertTrue(teacher.taught_only("sbs_review:yankos:sbs:long:no_chase_entry", "yankos"))
        self.assertFalse(teacher.taught_only("category:avoid:yankos:pb:long:volatility=very_high", "koulis"))


if __name__ == "__main__":
    unittest.main()
