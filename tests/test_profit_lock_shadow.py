"""Owner 2026-12-04: the direction change as a second mechanism that protects a held position's profit, next to the
stop - measured in shadow only, no order, the live monitor unchanged."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import jarvis_checks
import profit_lock_shadow as pls
import sokratis_strategy_teacher as teacher

DAYS = pd.bdate_range("2026-11-02", periods=12)


def frame(rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=DAYS[:len(rows)])


# entry 100 at the 11/02 open; up to 106 by the 11/03 close; 106 at the 11/04 open; 110 by the 11/06 close
RISE = frame([(100.0, 101.0, 99.5, 100.5), (100.5, 106.5, 100.5, 106.0), (106.0, 107.0, 105.0, 106.5),
              (106.5, 109.0, 106.0, 108.0), (108.0, 110.5, 107.5, 110.0), (110.0, 111.0, 109.5, 110.0)])
FLAT_SPY = frame([(400.0, 401.0, 399.0, 400.0)] * 12)
POSITION = {"agent": "yankos", "symbol": "AAA", "playbook": "support_bounce_swing", "direction": "long",
            "holding_class": "month", "giannis_score": 7.0, "atr_14_pct": 2.0, "entry_price": 100.0,
            "opened_session": "2026-11-02", "horizon_sessions": 5, "state": "closed",
            "close_reason": "thesis_direction_flip", "closed_at": "2026-11-04T14:31:00+00:00",
            "exit_plpc": 0.06, "exit_order_id": "x1"}
ROW = {"playbook_name": "support_bounce_swing", "signal_verdict": "candidate", "trade_direction": "long",
       "giannis_score": 7.0, "risk_level": "Low"}
FLIP = [ROW, {**ROW, "playbook_name": "momentum_12_1", "trade_direction": "short"}]


def frames_of(stock: pd.DataFrame, spy: pd.DataFrame = FLAT_SPY):
    return lambda ticker: spy if ticker == "SPY" else stock


def board(rows_by_session: dict[str, list[dict] | None]):
    """The board decided before ``session``: rows for AAA, or None (no board that night)."""
    def board_for(previous: date, session: date):
        rows = rows_by_session.get(session.isoformat(), [ROW])
        if rows is None:
            return None
        return {"yankos": {"AAA": rows} if rows else {}, "periklis": {}}
    return board_for


class LiveExitTests(unittest.TestCase):
    def test_a_flip_exit_in_profit_against_the_same_position_held_on(self) -> None:
        found = pls.live_events([POSITION], frames_of(RISE), {"x1": 106.0}, FLAT_SPY)
        self.assertEqual(len(found), 1)
        e = found[0]
        self.assertEqual((e["arm"], e["exit_session"], e["exit_basis"]), ("flip_in_profit", "2026-11-04", "fill"))
        self.assertAlmostEqual(e["profit_atr"], 3.0)  # +6% at the decision on a 2% ATR
        self.assertAlmostEqual(e["exit_pct"], 6.0)
        self.assertAlmostEqual(e["held_pct"], 10.0)  # held on to the 11/06 close under the live stop
        self.assertAlmostEqual(e["exit_minus_held_pct"], -4.0)  # SPY flat: holding did better by 4 points
        self.assertTrue(e["mature"])

    def test_spy_after_the_exit_counts_in_the_excess(self) -> None:
        rising = frame([(400.0, 401.0, 399.0, 400.0)] * 2 + [(400.0, 401.0, 399.0, 400.0), (404.0, 405.0, 403.0, 404.0),
                                                              (408.0, 409.0, 407.0, 408.0)] + [(408.0, 409.0, 407.0, 408.0)] * 7)
        e = pls.live_events([POSITION], frames_of(RISE, rising), {"x1": 106.0}, rising)[0]
        # flip exit at the 11/04 open (SPY 400), held-on end at the 11/06 close (SPY 408): +2% of SPY after the exit
        self.assertAlmostEqual(e["exit_minus_held_pct"], -4.0 + 2.0)
        short = {**POSITION, "direction": "short", "exit_plpc": 0.06}
        mirrored = frame([(200 - o, 200 - low, 200 - h, 200 - c) for o, h, low, c in RISE.itertuples(index=False)])
        s = pls.live_events([short], frames_of(mirrored, rising), {"x1": 94.0}, rising)[0]
        self.assertAlmostEqual(s["exit_pct"], 6.0)
        self.assertAlmostEqual(s["exit_minus_held_pct"], -4.0 - 2.0)  # a rising market helps a short's exit

    def test_every_live_exit_is_kept_with_its_profit_but_only_those_in_profit_join_the_arm(self) -> None:
        small = {**POSITION, "exit_plpc": 0.01, "exit_order_id": None}
        shock = {**POSITION, "close_reason": "market_shock", "closed_at": "2026-11-04T20:50:00+00:00"}
        other = {**POSITION, "close_reason": "scaled_stop"}
        found = pls.live_events([small, shock, other], frames_of(RISE), {}, FLAT_SPY)
        self.assertEqual([(e["arm"], e["exit_basis"]) for e in found],
                         [(None, "decision"), ("shock_in_profit", "decision")])
        self.assertAlmostEqual(found[0]["profit_atr"], 0.5)
        self.assertAlmostEqual(found[1]["exit_minus_held_pct"], 6.0 - 10.0)

    def test_unknown_stays_unknown(self) -> None:
        no_atr = pls.live_events([{**POSITION, "atr_14_pct": None}], frames_of(RISE), {}, FLAT_SPY)[0]
        self.assertEqual((no_atr["profit_atr"], no_atr["arm"], no_atr["status"]), (None, None, "unknown"))
        no_spy = pls.live_events([POSITION], frames_of(RISE), {}, FLAT_SPY.iloc[:2])[0]
        self.assertIsNone(no_spy["exit_minus_held_pct"])
        self.assertEqual(no_spy["status"], "unknown")
        running = pls.live_events([POSITION], frames_of(RISE.iloc[:4]), {}, FLAT_SPY)[0]
        self.assertFalse(running["mature"])


class QuarterFlipTests(unittest.TestCase):
    QUARTER = {**POSITION, "holding_class": "quarter", "state": "open", "close_reason": None, "closed_at": None,
               "exit_plpc": None, "horizon_sessions": 5}

    def test_the_first_flip_while_in_profit_exits_at_the_next_open(self) -> None:
        found, counts = pls.quarter_events([self.QUARTER], frames_of(RISE), FLAT_SPY,
                                           board({"2026-11-03": FLIP, "2026-11-05": FLIP}))
        # 11/03: a flip, but the last close (11/02, +0.5%) is not 1 ATR in profit; 11/05: +6.5% at the 11/04 close
        self.assertEqual(len(found), 1)
        e = found[0]
        self.assertEqual((e["arm"], e["exit_session"]), ("quarter_flip", "2026-11-05"))
        self.assertAlmostEqual(e["profit_atr"], 3.25)
        self.assertAlmostEqual(e["exit_pct"], 6.5)
        self.assertAlmostEqual(e["exit_minus_held_pct"], 6.5 - 10.0)
        self.assertEqual(counts["positions"], 1)

    def test_no_board_or_not_on_it_is_not_a_flip(self) -> None:
        none, counts = pls.quarter_events([self.QUARTER], frames_of(RISE), FLAT_SPY,
                                          board({"2026-11-04": None, "2026-11-05": []}))
        self.assertEqual(none, [])
        self.assertEqual(counts["unknown_nights"], 2)
        self.assertEqual(pls.quarter_events([{**self.QUARTER, "holding_class": "month"}], frames_of(RISE), FLAT_SPY,
                                            board({"2026-11-05": FLIP}))[0], [])  # month already exits on a flip

    def test_a_position_closed_first_by_another_live_rule_has_no_later_flip(self) -> None:
        # review 2026-12-04: a thesis exit leaves at the 11/05 open; a flip that same open adds nothing
        thesis = {**self.QUARTER, "state": "closed", "close_reason": "risk_high",
                  "closed_at": "2026-11-05T14:31:00+00:00"}
        found, counts = pls.quarter_events([thesis], frames_of(RISE), FLAT_SPY, board({"2026-11-05": FLIP}))
        self.assertEqual((found, counts["closed_first"]), ([], 1))
        # a shock exit comes in the last 15 minutes: the flip at that session's open came first
        shock = {**thesis, "close_reason": "market_shock", "closed_at": "2026-11-05T20:50:00+00:00"}
        found, _ = pls.quarter_events([shock], frames_of(RISE), FLAT_SPY, board({"2026-11-05": FLIP}))
        self.assertEqual([e["exit_session"] for e in found], ["2026-11-05"])
        # closed by another rule, but when is unknown: the position stays unknown, never a guess
        found, counts = pls.quarter_events([{**thesis, "closed_at": None}], frames_of(RISE), FLAT_SPY,
                                           board({"2026-11-05": FLIP}))
        self.assertEqual((found, counts["unknown_positions"]), ([], 1))

    def test_after_the_live_stop_there_is_nothing_to_protect(self) -> None:
        crash = frame([(100.0, 101.0, 99.5, 100.5), (100.5, 104.0, 100.5, 103.5), (103.5, 103.5, 90.0, 91.0),
                       (91.0, 92.0, 90.0, 91.5), (92.0, 93.0, 91.0, 92.0), (92.0, 93.0, 91.0, 92.0)])
        found, _ = pls.quarter_events([self.QUARTER], frames_of(crash), FLAT_SPY, board({"2026-11-05": FLIP}))
        self.assertEqual(found, [])


def made(arm: str, day: str, diff: float, agent: str = "yankos", mature: bool = True) -> dict:
    return {"arm": arm, "agent": agent, "symbol": "AAA", "exit_session": day, "profit_atr": 1.5,
            "exit_minus_held_pct": diff, "mature": mature, "status": "known", "held_pct": 1.0}


def spread(arm: str, n: int, diff: float, days: int = 10, start: int = 0) -> list[dict]:
    sessions = pd.bdate_range("2026-12-07", periods=days + start)[start:]
    return [made(arm, sessions[i % days].date().isoformat(), diff + (0.2 if i % 2 else -0.2)) for i in range(n)]


class JudgementTests(unittest.TestCase):
    def test_judged_once_on_the_first_mature_events_only(self) -> None:
        good = spread("quarter_flip", 30, 2.0)
        later = [made("quarter_flip", "2027-02-01", -50.0) for _ in range(20)]
        result = pls.evaluate(good + later, 0.5, today=date(2027, 2, 2))
        arm = result["arms"]["quarter_flip"]
        self.assertEqual(arm["verdict"], "the exit locked in more")
        self.assertEqual((arm["judged"]["n"], arm["judged"]["through"]), (30, "2026-12-18"))
        self.assertEqual(result["verdict"], "the exit locked in more")

    def test_exits_seen_before_the_registration_are_described_not_judged(self) -> None:
        seen = [made("quarter_flip", "2026-12-03", 2.0) for _ in range(5)]  # the cases that raised the question
        result = pls.evaluate(seen + spread("quarter_flip", 30, 2.0), 0.5, today=date(2027, 1, 5))
        self.assertEqual(result["arms"]["quarter_flip"]["judged"]["n"], 30)
        self.assertEqual(result["arms"]["quarter_flip"]["before_registration"], 5)
        running = pls.evaluate([made("quarter_flip", "2026-12-07", 1.0, mature=False)], 0.5, today=date(2026, 12, 8))
        self.assertEqual(running["arms"]["quarter_flip"]["running_now"]["n"], 1)  # shown, never judged

    def test_collecting_until_the_sample_then_the_deadline_says_so(self) -> None:
        few = spread("quarter_flip", 29, 2.0)
        self.assertEqual(pls.evaluate(few, 0.5, today=date(2026, 12, 20))["verdict"], "collecting")
        self.assertEqual(pls.evaluate(few, 0.5, today=pls.DEADLINE)["verdict"], "deadline_insufficient")
        nine_days = spread("quarter_flip", 40, 2.0, days=9)
        self.assertEqual(pls.evaluate(nine_days, 0.5, today=date(2026, 12, 20))["verdict"], "collecting")

    def test_an_earlier_event_still_running_holds_the_judgement(self) -> None:
        waiting = spread("quarter_flip", 30, 2.0) + [made("quarter_flip", "2026-12-08", 0.0, mature=False)]
        self.assertEqual(pls.evaluate(waiting, 0.5, today=date(2026, 12, 20))["verdict"], "collecting")

    def test_an_event_that_can_never_mature_does_not_hold_the_judgement(self) -> None:
        # review 2026-12-04: no bars for the stock -> no held-on replay; it stays unknown, it is not "running"
        stuck = {**made("quarter_flip", "2026-12-08", 0.0, mature=False), "held_pct": None,
                 "exit_minus_held_pct": None, "status": "unknown"}
        arm = pls.evaluate(spread("quarter_flip", 30, 2.0) + [stuck], 0.5, today=date(2026, 12, 20))["arms"]["quarter_flip"]
        self.assertEqual((arm["verdict"], arm["unknown"], arm["running"]), ("the exit locked in more", 1, 0))

    def test_the_judged_sample_takes_whole_exit_sessions(self) -> None:
        # 29 on ten days, then three on the eleventh: the cut at 30 would split that day by input order
        rows = spread("quarter_flip", 29, 2.0) + [made("quarter_flip", "2026-12-21", d) for d in (5.0, -5.0, 0.0)]
        forward = pls.evaluate(rows, 0.5, today=date(2027, 1, 5))["arms"]["quarter_flip"]["judged"]
        backward = pls.evaluate(rows[::-1], 0.5, today=date(2027, 1, 5))["arms"]["quarter_flip"]["judged"]
        self.assertEqual((forward["n"], forward["through"]), (32, "2026-12-21"))
        self.assertEqual(forward, backward)

    def test_no_gain_and_the_lesson_only_on_a_pass(self) -> None:
        flat = pls.evaluate(spread("quarter_flip", 30, 0.1), 0.5, today=date(2027, 1, 5))
        self.assertEqual(flat["verdict"], "no clear gain")
        self.assertEqual(pls.proposal(flat), [])
        passed = pls.evaluate(spread("quarter_flip", 30, 2.0), 0.5, today=date(2027, 1, 5))
        found = pls.proposal(passed)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["target_agent"], "position_monitor")
        live = pls.evaluate(spread("flip_in_profit", 30, 2.0), 0.5, today=date(2027, 1, 5))
        self.assertEqual(live["arms"]["flip_in_profit"]["verdict"], "the exit locked in more")
        self.assertEqual(pls.proposal(live), [])  # the live exits are already live: nothing to switch on
        self.assertFalse(live["active_decisions_changed"])

    def test_profit_buckets_describe_every_live_exit(self) -> None:
        rows = [{**made(None, "2026-12-07", -1.0), "exit_reason": "thesis_direction_flip", "profit_atr": p}
                for p in (-0.5, 0.5, 1.5, 2.5)]
        buckets = pls.evaluate(rows, 0.5, today=date(2026, 12, 8))["buckets"]["thesis_direction_flip"]
        self.assertEqual([b["mature"] for b in buckets.values()], [1, 1, 1, 1])
        self.assertEqual(list(buckets), ["<0", "0-1", "1-2", ">=2"])

    def test_report_in_greek_with_unknown_shown(self) -> None:
        result = pls.evaluate([{**made("flip_in_profit", "2026-12-07", 0.0), "exit_minus_held_pct": None,
                                "status": "unknown", "exit_reason": "thesis_direction_flip"}], 0.5,
                              today=date(2026, 12, 8))
        text = pls.render(result)
        self.assertIn("Αλλαγή κατεύθυνσης", text)
        self.assertIn("άγνωστο", text)
        self.assertIn("μαζεύει δείγμα", text)


class WiringTests(unittest.TestCase):
    def test_jarvis_check_runs_the_lab_and_raises_it_only_when_it_passes(self) -> None:
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1]
                                                                   / "jarvis_checks.json")}
        check = checks["profit_lock_flip"]
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["profit_lock_shadow.py"])
        # owner 2026-12-04: every final verdict reaches him (pass, no gain, deadline), never the collecting ones
        self.assertEqual(check["ready_values"], ["the exit locked in more", "no clear gain", "deadline_insufficient"])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / check["output"]
            out.parent.mkdir(parents=True)
            out.write_text(json.dumps({"verdict": "collecting"}), encoding="utf-8")
            self.assertEqual(jarvis_checks.run_check({**check, "producer": None}, root=Path(tmp), python="x",
                                                     deadline=0)["state"], "waiting")
            for verdict in check["ready_values"]:
                out.write_text(json.dumps({"verdict": verdict}), encoding="utf-8")
                self.assertEqual(jarvis_checks.run_check({**check, "producer": None}, root=Path(tmp), python="x",
                                                         deadline=0)["state"], "ready")

    def test_the_finra_follow_up_is_due_before_the_first_month_matures(self) -> None:
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1]
                                                                   / "jarvis_checks.json")}
        finra = checks["finra_short_interest_s15"]
        self.assertEqual(finra["due"], {"kind": "after_date", "date": "2027-02-15"})
        self.assertFalse(jarvis_checks.is_due(finra, today=date(2027, 2, 14), is_saturday_nightly=False,
                                              sessions_since=lambda d: 0))
        self.assertTrue(jarvis_checks.is_due(finra, today=date(2027, 2, 15), is_saturday_nightly=False,
                                             sessions_since=lambda d: 0))

    def test_sokratis_teaches_it_as_a_measurement(self) -> None:
        section = {"rule": "κανόνας", "verdict": "collecting",
                   "by_agent": {"yankos": {"quarter_flip": {"n": 2, "mean_pct": 0.4}}}}
        lesson = teacher.build_paper_trade_lesson({"profit_lock_shadow": section})
        self.assertEqual(lesson["traders"]["yankos"]["profit_lock"]["measured"]["quarter_flip"]["n"], 2)
        self.assertIn("shadow", lesson["traders"]["periklis"]["profit_lock"]["authority"])
        md = teacher.render_markdown({"paper_trade_lesson": lesson})
        self.assertIn("profit lock on a direction flip", md)

    def test_the_learning_report_carries_the_line(self) -> None:
        import paper_learning as pl

        result = pls.evaluate(spread("quarter_flip", 3, 1.0), 0.5, today=date(2026, 12, 8))
        evaluation = pl.evaluate([])
        evaluation["profit_lock_shadow"] = pls.summary(result)
        text = pl.render_report("week", "w", date(2026, 12, 7), date(2026, 12, 11), evaluation, pl.trade_review([]), [])
        self.assertIn("profit_lock_shadow_latest.md", text)


if __name__ == "__main__":
    unittest.main()
