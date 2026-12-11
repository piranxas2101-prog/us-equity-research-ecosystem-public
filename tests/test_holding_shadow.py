"""Shadow multi-day holds: entry at the session open, exits per rule, pending until the window is stored."""
from __future__ import annotations

import sqlite3
import unittest

import pandas as pd

import holding_shadow as hs
import paper_learning as pl


def frame(opens, highs, lows, closes, start="2026-10-15"):
    index = pd.bdate_range(start, periods=len(closes))
    return pd.DataFrame({"Open": opens, "High": highs, "Low": lows, "Close": closes}, index=index)


FLAT = frame([100.0] * 70, [101.0] * 70, [99.0] * 70, [100.0] * 70)


class HoldTests(unittest.TestCase):
    def test_fixed_enters_at_the_open_and_exits_at_the_last_close_of_the_class(self):
        f = frame([100, 101, 102, 103, 104, 105], [101, 102, 103, 104, 105, 106], [99, 100, 101, 102, 103, 104],
                  [101, 102, 103, 104, 110, 106])
        out = hs.hold(f, f.index[0].date(), 5, "long", "fixed", 0.03, 0.06)
        self.assertEqual((out["sessions_held"], out["exit_price"], out["result_pct"]), (5, 110.0, 10.0))
        self.assertEqual(hs.hold(f, f.index[0].date(), 1, "short", "fixed", 0.03, 0.06)["result_pct"], -1.0)

    def test_a_window_not_stored_yet_is_pending(self):
        f = frame([100] * 3, [101] * 3, [99] * 3, [100] * 3)
        self.assertIsNone(hs.hold(f, f.index[0].date(), 5, "long", "fixed", 0.03, 0.06))
        self.assertIsNone(hs.hold(f, pd.Timestamp("2026-10-14").date(), 1, "long", "fixed", 0.03, 0.06))

    def test_the_bracket_uses_the_records_own_limits_and_a_gap_exits_at_the_open(self):
        f = frame([100, 99, 95, 100], [101, 100, 96, 101], [99, 97.5, 94, 99], [100, 99, 95, 100])
        out = hs.hold(f, f.index[0].date(), 4, "long", "atr_bracket", 0.02, 0.06)
        self.assertEqual((out["exit_price"], out["sessions_held"]), (98.0, 2))   # the 2% stop (98) touched on day 2
        gap = hs.hold(f, f.index[0].date(), 4, "long", "atr_bracket", 0.04, 0.06)
        self.assertEqual((gap["exit_price"], gap["sessions_held"]), (95.0, 3))    # opened at 95 below the 96 stop
        short = hs.hold(f, f.index[0].date(), 4, "short", "atr_bracket", 0.02, 0.04)
        self.assertEqual(short["exit_price"], 96.0)                               # target 96 touched on day 3


def closes_frame(closes, start="2026-10-12"):
    return frame(list(closes), [c + 1 for c in closes], [c - 1 for c in closes], list(closes), start)


class Sma5Tests(unittest.TestCase):
    """The Connors exit (owner 2026-12-10, docs/RSI2_MEAN_REVERSION_REVIEW_2026-12.md): out at the first close beyond
    the 5-day average in the position's favour, at most SMA5_MAX_SESSIONS sessions."""

    def test_sma5_long_exits_first_close_above_average(self):
        f = closes_frame([10, 10, 10, 10, 10, 9, 9.5, 10.6] + [10] * 10)
        out = hs.hold_sma5(f, f.index[5].date(), "long")
        self.assertEqual((out["sessions_held"], out["exit_price"]), (3, 10.6))

    def test_sma5_short_can_exit_on_entry_day(self):
        f = closes_frame([10, 10, 10, 10, 10, 9] + [9] * 10)
        out = hs.hold_sma5(f, f.index[5].date(), "short")
        self.assertEqual((out["sessions_held"], out["exit_price"]), (1, 9.0))

    def test_sma5_caps_at_ten_sessions(self):
        f = closes_frame([10] * 5 + [10 + i for i in range(12)])   # a short never sees a close below its average
        out = hs.hold_sma5(f, f.index[5].date(), "short")
        self.assertEqual(hs.SMA5_MAX_SESSIONS, 10)
        self.assertEqual((out["sessions_held"], out["exit_date"]), (10, str(f.index[14].date())))

    def test_sma5_pending_until_exit_or_cap_is_stored(self):
        f = closes_frame([10] * 5 + [10 + i for i in range(6)])
        self.assertIsNone(hs.hold_sma5(f, f.index[5].date(), "short"))

    def test_sma5_unknown_average_is_not_an_exit(self):
        f = closes_frame([9, 9.5, 10.6] + [11 + i for i in range(10)])   # entry on day 0: fewer than 5 closes
        out = hs.hold_sma5(f, f.index[0].date(), "long")
        self.assertEqual(out["sessions_held"], 5)   # day 4, the first with 5 closes, closes above the average

    def test_fill_stores_week_sma5_cell(self):
        conn = sqlite3.connect(":memory:")
        frames = {"ABC": FLAT, "SPY": FLAT}.get
        record = {"record_id": "r1", "ticker": "ABC", "session_date": str(FLAT.index[5].date()),
                  "direction": "long", "stop_loss_pct": None, "take_profit_pct": None}
        hs.fill(conn, [record], frames)
        row = conn.execute("SELECT holding_class, sessions_held, excess_pct FROM paper_holding_shadows"
                           " WHERE rule = 'sma5'").fetchone()
        self.assertEqual(row, ("week", 10, 0.0))   # flat closes are never beyond their average: the cap
        self.assertEqual(hs.fill(conn, [record], frames), 0)


class FillTests(unittest.TestCase):
    def test_fill_once_with_spy_excess_and_attach(self):
        conn = sqlite3.connect(":memory:")
        stock = FLAT.copy()
        stock.loc[stock.index[4], "Close"] = 105.0
        frames = {"ABC": stock, "SPY": FLAT}.get
        record = {"record_id": "r1", "ticker": "ABC", "session_date": "2026-10-15", "direction": "long",
                  "stop_loss_pct": None, "take_profit_pct": None}
        added = hs.fill(conn, [record], frames)
        self.assertEqual(added, 15)  # 4 classes x 2 rules + thesis and thesis_shock for week/month/quarter + week sma5
        self.assertEqual(hs.fill(conn, [record], frames), 0)
        hs.attach(conn, [record])
        self.assertEqual(record["holds"]["week"]["fixed"]["excess_pct"], 5.0)
        self.assertEqual(record["holds"]["week"]["atr_bracket"]["sessions_held"], 5)  # 3% / 6% never touched

    def test_summary_keeps_unknown_as_unknown(self):
        records = [{"record_id": "a", "session_date": "2026-10-15", "agent": "yankos", "playbook": "p",
                    "direction": "long", "holds": {"day": {"fixed": {"result_pct": 1.0, "excess_pct": 0.5,
                                                                      "sessions_held": 1}}}}]
        summary = hs.summarize(records, pl.metrics)
        self.assertEqual(summary["overall"]["day · fixed"]["known"], 1)
        self.assertEqual(summary["overall"]["quarter · fixed"]["known"], 0)
        self.assertIsNone(summary["overall"]["quarter · fixed"]["mean_pct"])
        self.assertEqual(summary["overall"]["day · fixed"]["status"], "insufficient_sample")


def walk(returns, start="2025-08-01", base=100.0):
    """A flat-bar frame whose closes follow ``returns`` (open = high = low = close)."""
    closes = [base]
    for r in returns:
        closes.append(closes[-1] * (1 + r))
    return frame(closes, closes, closes, closes, start=start)


class BetaTests(unittest.TestCase):
    """Owner 2026-12-10: the holds are also measured beta-adjusted (stock minus beta x SPY), because a calm stock
    "beats" a falling SPY with no edge at all (high_52w_breakout: +3.0 a month against SPY, +1.0 beta-adjusted)."""

    def market(self, n=300):
        return [0.01 if i % 2 == 0 else -0.008 for i in range(n)]

    def test_a_stock_that_moves_half_as_much_as_spy_has_beta_one_half(self):
        spy = walk(self.market())
        stock = walk([r * 0.5 for r in self.market()])
        session = spy.index[-1].date()
        self.assertAlmostEqual(hs.beta(stock, spy, session), 0.5, places=2)

    def test_beta_uses_only_sessions_before_the_entry_and_is_unknown_with_too_little_history(self):
        spy = walk(self.market())
        stock = walk([r * 0.5 for r in self.market(250)] + [r * 3 for r in self.market(50)])
        # the last 50 sessions (beta 3) are after the entry: they must not count
        self.assertAlmostEqual(hs.beta(stock, spy, stock.index[251].date()), 0.5, places=2)
        short = walk([r * 0.5 for r in self.market(60)], start="2026-07-01")
        self.assertIsNone(hs.beta(short, spy, short.index[-1].date()))
        self.assertIsNone(hs.beta(None, spy, short.index[-1].date()))

    def frames(self):
        market = self.market(300) + [-0.02] * 10          # SPY falls about 18% over the next 10 sessions
        spy = walk(market)
        stock = walk([r * 0.5 for r in market])          # a calm stock falls half as much: no edge
        return spy, stock

    def test_fill_stores_the_beta_adjusted_excess_and_attach_shows_it(self):
        spy, stock = self.frames()
        conn = sqlite3.connect(":memory:")
        session = spy.index[301].date()
        record = {"record_id": "r1", "ticker": "ABC", "session_date": session.isoformat(), "direction": "long",
                  "stop_loss_pct": 0.5, "take_profit_pct": 0.9}
        hs.fill(conn, [record], {"ABC": stock, "SPY": spy}.get)
        hs.attach(conn, [record])
        week = record["holds"]["week"]["fixed"]
        self.assertGreater(week["excess_pct"], 3.0)                   # "beats" the falling SPY ...
        self.assertAlmostEqual(week["beta_excess_pct"], 0.0, delta=0.3)  # ... but not beta-adjusted
        self.assertAlmostEqual(week["beta"], 0.5, places=2)
        short = {**record, "record_id": "r2", "direction": "short"}
        hs.fill(conn, [short], {"ABC": stock, "SPY": spy}.get)
        hs.attach(conn, [short])
        self.assertAlmostEqual(short["holds"]["week"]["fixed"]["beta_excess_pct"], 0.0, delta=0.3)

    def test_without_history_the_beta_adjusted_excess_stays_unknown(self):
        conn = sqlite3.connect(":memory:")
        record = {"record_id": "r1", "ticker": "ABC", "session_date": "2026-10-15", "direction": "long",
                  "stop_loss_pct": None, "take_profit_pct": None}
        hs.fill(conn, [record], {"ABC": FLAT, "SPY": FLAT}.get)
        hs.attach(conn, [record])
        self.assertEqual(record["holds"]["week"]["fixed"]["excess_pct"], 0.0)
        self.assertIsNone(record["holds"]["week"]["fixed"]["beta_excess_pct"])

    def test_rows_stored_before_beta_existed_are_completed(self):
        spy, stock = self.frames()
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT NOT NULL, holding_class TEXT NOT NULL,"
                     " rule TEXT NOT NULL, entry_date TEXT NOT NULL, exit_date TEXT NOT NULL, sessions_held INTEGER"
                     " NOT NULL, result_pct REAL NOT NULL, spy_pct REAL NOT NULL, excess_pct REAL NOT NULL,"
                     " computed_at TEXT NOT NULL, PRIMARY KEY (record_id, holding_class, rule))")
        session = spy.index[301].date()
        record = {"record_id": "r1", "ticker": "ABC", "session_date": session.isoformat(), "direction": "long",
                  "stop_loss_pct": 0.5, "take_profit_pct": 0.9}
        conn.execute("INSERT INTO paper_holding_shadows VALUES ('r1','week','fixed',?,?,5,-9.0,-18.0,9.0,'t')",
                     (session.isoformat(), session.isoformat()))
        hs.fill(conn, [record], {"ABC": stock, "SPY": spy}.get)
        hs.attach(conn, [record])
        old = record["holds"]["week"]["fixed"]
        self.assertEqual(old["excess_pct"], 9.0)                    # never rewritten
        self.assertAlmostEqual(old["beta_excess_pct"], 0.0, delta=0.01)  # -9 - 0.5 x -18

    def test_the_summary_carries_the_beta_adjusted_mean_and_how_many_are_known(self):
        records = [{"record_id": "a", "session_date": "2026-10-15", "agent": "yankos", "playbook": "p",
                    "direction": "long", "holds": {"day": {"fixed": {"result_pct": 1.0, "excess_pct": 0.5,
                                                                      "beta_excess_pct": 0.2, "sessions_held": 1}}}},
                   {"record_id": "b", "session_date": "2026-10-15", "agent": "yankos", "playbook": "p",
                    "direction": "long", "holds": {"day": {"fixed": {"result_pct": 1.0, "excess_pct": 0.5,
                                                                      "beta_excess_pct": None, "sessions_held": 1}}}}]
        cell = hs.summarize(records, pl.metrics)["overall"]["day · fixed"]
        self.assertEqual((cell["beta_known"], cell["mean_beta_excess_pct"]), (1, 0.2))
        self.assertEqual(hs.summarize(records, pl.metrics)["overall"]["week · fixed"]["mean_beta_excess_pct"], None)

    def test_the_sma5_hold_is_summarized_per_strategy_so_its_lessons_get_a_lean(self):
        """Code review 2026-12-11: the rsi2 SMA5 lessons (holding_class:...:week:sma5) read the per-strategy cell; it
        was filtered out, so their lean stayed unknown for ever and they reached the 30-session limit unmeasured."""
        def record(i, day, sma5):
            return {"record_id": str(i), "session_date": f"2026-10-{15 + i % 10}", "agent": "yankos",
                    "playbook": "rsi2_mean_reversion", "direction": "short",
                    "holds": {"day": {"fixed": {"result_pct": day, "excess_pct": day, "beta_excess_pct": day}},
                              "week": {"sma5": {"result_pct": sma5, "excess_pct": sma5, "beta_excess_pct": sma5}}}}
        summary = hs.summarize([record(i, -0.2, 0.6) for i in range(20)], pl.metrics)
        cells = summary["strategies"]["yankos · rsi2_mean_reversion · short"]
        self.assertEqual(cells["week · sma5"]["known"], 20)
        crit = "holding_class:yankos:rsi2_mean_reversion:short:week:sma5"
        self.assertTrue(pl.points_same_way(crit, {"records": 20, "sessions": 10}, {"holding_shadow": summary}))



class LessonTests(unittest.TestCase):
    def cell(self, excess, known=40, days=12, beat=60.0, beta=None, beta_known=None):
        return {"known": known, "days": days, "mean_excess_pct": excess, "beat_spy_pct": beat,
                "mean_beta_excess_pct": excess if beta is None else beta,
                "beta_known": known if beta_known is None else beta_known,
                "status": "judged" if known >= pl.MIN_TRADES and days >= pl.MIN_DAYS else "insufficient_sample"}

    def test_a_longer_hold_or_thesis_exit_becomes_a_candidate_only_with_judged_evidence(self):
        holding = {"strategies": {"yankos · support_bounce_swing · long": {
            "day · fixed": self.cell(0.1), "week · fixed": self.cell(0.4), "month · fixed": self.cell(1.2),
            "month · thesis": self.cell(2.0), "quarter · fixed": self.cell(5.0, known=10)}}}
        items = {i["criterion_id"]: i for i in pl.holding_proposals(holding)}
        self.assertIn("holding_class:yankos:support_bounce_swing:long:month:fixed", items)
        self.assertIn("holding_class:yankos:support_bounce_swing:long:month:thesis", items)
        self.assertIn("thesis_exit:yankos:support_bounce_swing:long:month", items)
        self.assertNotIn("holding_class:yankos:support_bounce_swing:long:week:fixed", items)  # below the margin
        self.assertFalse(any(":quarter:" in k for k in items))                                # sample too small
        self.assertEqual(items["holding_class:yankos:support_bounce_swing:long:month:fixed"]["target_agent"], "yankos")
        self.assertEqual(pl.holding_proposals({}), [])


class BetaLessonTests(unittest.TestCase):
    """Owner 2026-12-10: a longer hold is proposed (and confirmed in shadow) only when it also wins beta-adjusted."""

    cell = LessonTests.cell

    def test_a_longer_hold_that_wins_only_through_beta_is_not_proposed(self):
        holding = {"strategies": {"periklis · high_52w_breakout · long": {
            "day · fixed": self.cell(0.1, beta=0.1), "month · fixed": self.cell(3.0, beta=0.3),
            "month · thesis": self.cell(2.5, beta=None, beta_known=5), "week · fixed": self.cell(1.0, beta=0.8)}}}
        items = {i["criterion_id"] for i in pl.holding_proposals(holding)}
        self.assertNotIn("holding_class:periklis:high_52w_breakout:long:month:fixed", items)   # beta-adjusted +0.2
        self.assertNotIn("holding_class:periklis:high_52w_breakout:long:month:thesis", items)  # beta mostly unknown
        self.assertIn("holding_class:periklis:high_52w_breakout:long:week:fixed", items)       # +0.7 both ways

    def test_a_shadow_hold_lesson_leans_its_way_only_if_it_also_does_beta_adjusted(self):
        def evaluation(month, month_beta):
            return {"holding_shadow": {"strategies": {"periklis · p · long": {
                "day · fixed": {"mean_excess_pct": 0.0, "mean_beta_excess_pct": 0.0},
                "month · fixed": {"mean_excess_pct": month, "mean_beta_excess_pct": month_beta}}}}}
        crit = "holding_class:periklis:p:long:month:fixed"
        self.assertTrue(pl.points_same_way(crit, {"records": 40, "sessions": 12}, evaluation(2.0, 0.5)))
        self.assertFalse(pl.points_same_way(crit, {"records": 40, "sessions": 12}, evaluation(2.0, -0.5)))
        self.assertFalse(pl.points_same_way(crit, {"records": 40, "sessions": 12}, evaluation(-1.0, None)))
        self.assertIsNone(pl.points_same_way(crit, {"records": 40, "sessions": 12}, evaluation(2.0, None)))


if __name__ == "__main__":
    unittest.main()
