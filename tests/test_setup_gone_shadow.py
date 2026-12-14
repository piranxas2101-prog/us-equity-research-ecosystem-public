"""setup_gone_shadow (owner 2026-12-11, RULES_REVIEW section 33): the week exit without the "extended" rejects,
measured in shadow. Synthetic boards and prices only; nothing reads output/ or data/."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import jarvis_checks  # noqa: E402
import setup_gone_shadow as sg  # noqa: E402

PB = "controlled_breakout_swing"


def row(verdict: str, **marks) -> dict:
    return {"playbook_name": PB, "signal_verdict": verdict, "trade_direction": "long", "atr_14_pct": 3.0, **marks}


def board(rows: list[dict], ticker: str = "ABC") -> dict:
    return {"yankos": {ticker: rows}, "periklis": {}}


def frames(seed: int = 1, sessions: int = 130, first: str = "2026-06-01"):
    index = pd.bdate_range(first, periods=sessions)
    rng = np.random.default_rng(seed)
    spy = 100 * np.cumprod(1 + rng.normal(0, 0.01, sessions))
    stock = 50 * np.cumprod(1 + 1.5 * (spy / np.r_[spy[0], spy[:-1]] - 1) + rng.normal(0.002, 0.003, sessions))
    make = lambda c: pd.DataFrame({"Open": c, "High": c * 1.001, "Low": c * 0.999, "Close": c}, index=index)  # noqa: E731
    return index, {"SPY": make(spy), "ABC": make(stock)}


class Extended(unittest.TestCase):
    def test_each_mark_at_its_edge(self) -> None:
        self.assertFalse(sg.extended({"price_position_20d_pct": 92}))  # the playbook penalises above 92 only
        self.assertTrue(sg.extended({"price_position_20d_pct": 92.1}))
        self.assertFalse(sg.extended({"rsi_14": 72}))
        self.assertTrue(sg.extended({"rsi_14": 72.1}))
        self.assertTrue(sg.extended({"technical_timing": "already_extended"}))
        self.assertFalse(sg.extended({"technical_timing": "near_lows_reversal"}))

    def test_unknown_marks_are_not_extended(self) -> None:
        self.assertFalse(sg.extended({}))
        self.assertFalse(sg.extended({"price_position_20d_pct": None, "rsi_14": "nan", "technical_timing": None}))

    def test_only_extended_rejects_of_state_playbooks_turn_neutral(self) -> None:
        b = {"yankos": {"ABC": [row("reject", rsi_14=80), row("reject", rsi_14=50),
                                {**row("reject", rsi_14=80), "playbook_name": "momentum_12_1"}]}}
        verdicts = [r["signal_verdict"] for r in sg.strip_extended_rejects(b)["yankos"]["ABC"]]
        self.assertEqual(verdicts, ["watch", "reject", "reject"])


class Cases(unittest.TestCase):
    def run_cases(self, reject_row: dict) -> pd.DataFrame:
        # 150 sessions before the entry (early November 2026): enough for the 120-return beta of the other shadows
        index, data = frames(sessions=170, first="2026-04-06")
        start = 150
        boards = [(index[start].date(), board([row("candidate")])),
                  (index[start + 1].date(), board([reject_row]))]
        return sg.cases(boards, Path("."), load=lambda t: data.get(t))

    def test_extended_reject_closes_live_and_holds_without_extension(self) -> None:
        frame = self.run_cases(row("reject", price_position_20d_pct=95))
        self.assertEqual(len(frame), 1)
        case = frame.iloc[0]
        self.assertEqual(case["thesis_exit"], "setup_gone")
        self.assertEqual(case["noext_exit"], "time_stop")
        self.assertTrue(np.isfinite(case["beta"]))
        self.assertTrue(np.isfinite(case["noext_beta"]))
        self.assertTrue(bool(case["in_sample"]))  # a November 2026 entry is before the registration

    def test_same_day_exit_at_another_price_is_a_case(self) -> None:
        # thesis exits at the open of day j; without the reject the stop is hit later that same day (review 2026-12-11)
        outs = iter([{"exit_index": 111, "sessions_held": 2, "result_pct": 1.0, "exit_reason": "setup_gone"},
                     {"exit_index": 111, "sessions_held": 2, "result_pct": -2.0, "exit_reason": "stop"}])
        with mock.patch.object(sg.te, "replay", side_effect=lambda *a, **k: next(outs)):
            frame = self.run_cases(row("reject", price_position_20d_pct=95))
        self.assertEqual(len(frame), 1)
        self.assertEqual((frame.iloc[0]["thesis_exit"], frame.iloc[0]["noext_exit"]), ("setup_gone", "stop"))
        self.assertLess(frame.iloc[0]["noext_excess"], frame.iloc[0]["thesis_excess"])

    def test_plain_reject_is_no_case(self) -> None:
        self.assertEqual(len(self.run_cases(row("reject", price_position_20d_pct=50))), 0)

    def test_unknown_beta_stays_out_of_that_yardstick_only(self) -> None:
        index, data = frames(sessions=40)
        boards = [(index[20].date(), board([row("candidate")])),
                  (index[21].date(), board([row("reject", rsi_14=90)]))]
        frame = sg.cases(boards, Path("."), load=lambda t: data.get(t))
        self.assertEqual(len(frame), 1)
        self.assertTrue(np.isnan(frame.iloc[0]["beta"]))
        result = sg.judge(frame, today=date(2026, 12, 20))
        self.assertEqual(result["judged"]["excess"]["cases"], int(not frame.iloc[0]["in_sample"]))
        self.assertEqual(result["judged"]["beta_adjusted"]["cases"], 0)


def synthetic(n: int, sessions: int, diff: float, *, in_sample: bool = False) -> pd.DataFrame:
    days = pd.bdate_range("2026-12-14", periods=sessions)
    return pd.DataFrame({"session": [days[i % sessions].date() for i in range(n)],
                         "thesis_excess": 0.0, "noext_excess": diff, "thesis_beta": 0.0, "noext_beta": diff,
                         "in_sample": in_sample})


class Judge(unittest.TestCase):
    def test_pass_no_gain_and_collecting(self) -> None:
        today = date(2027, 1, 30)
        self.assertEqual(sg.judge(synthetic(30, 10, 1.0), today)["verdict"], sg.PASS)
        self.assertEqual(sg.judge(synthetic(30, 10, 0.2), today)["verdict"], sg.NO_GAIN)
        self.assertEqual(sg.judge(synthetic(29, 10, 1.0), today)["verdict"], sg.COLLECTING)
        self.assertEqual(sg.judge(synthetic(30, 9, 1.0), today)["verdict"], sg.COLLECTING)

    def test_in_sample_cases_are_not_judged(self) -> None:
        result = sg.judge(synthetic(40, 12, 1.0, in_sample=True), date(2027, 1, 30))
        self.assertEqual(result["verdict"], sg.COLLECTING)
        self.assertEqual(result["judged"]["excess"]["cases"], 0)

    def test_deadline_without_sample(self) -> None:
        self.assertEqual(sg.judge(synthetic(5, 3, 1.0), date(2027, 4, 1))["verdict"], "deadline_insufficient")

    def test_registration_dates(self) -> None:
        self.assertEqual(sg.JUDGED_FROM, date(2026, 12, 14))
        self.assertEqual((sg.MIN_CASES, sg.MIN_SESSIONS, sg.MIN_EFFECT), (30, 10, 0.5))

    def test_first_final_verdict_is_locked(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = sg.vl.apply(root, sg.LOCK_KEY, sg.NO_GAIN, {"n": 30}, final=sg.FINAL, deadline=sg.DEADLINE)
            later = sg.vl.apply(root, sg.LOCK_KEY, sg.PASS, {"n": 40}, final=sg.FINAL, deadline=sg.DEADLINE)
            self.assertEqual(first["verdict"], sg.NO_GAIN)
            self.assertEqual(later["verdict"], sg.NO_GAIN)
            self.assertEqual(later["today"], sg.PASS)


class Registry(unittest.TestCase):
    def test_jarvis_runs_it_as_a_read_only_producer(self) -> None:
        self.assertEqual(jarvis_checks.PRODUCERS["setup_gone_shadow"], ["setup_gone_shadow.py"])
        checks = {c["id"]: c for c in jarvis_checks.load_registry(ROOT / "jarvis_checks.json")}
        check = checks["setup_gone_no_extension"]
        self.assertEqual(check["producer"], "setup_gone_shadow")
        self.assertEqual(check["output"], "output/strategy_lab/setup_gone_shadow_latest.json")
        self.assertEqual(set(check["ready_values"]), set(sg.FINAL))

    def test_report_renders(self) -> None:
        empty = sg.yardstick(pd.DataFrame(columns=["thesis_excess", "noext_excess", "session"]),
                             "thesis_excess", "noext_excess")
        report = {"registered": "2026-12-11", "judged_from": "2026-12-14", "deadline": sg.DEADLINE,
                  "verdict": "collecting", "today": "collecting", "judged": {"excess": empty, "beta_adjusted": empty},
                  "in_sample": {"excess": empty, "beta_adjusted": empty}}
        self.assertIn("collecting", sg.render(report))
        json.dumps(report)


class BetaYardstick(unittest.TestCase):
    def test_beta_needs_the_same_history_as_the_other_shadows(self):
        # code review 2026-12-11: holding_shadow and period_experiments need 120 of 252 returns; 60 was another yardstick
        import holding_shadow

        self.assertEqual((sg.BETA_SESSIONS, sg.BETA_MIN), (holding_shadow.BETA_SESSIONS, holding_shadow.BETA_MIN))
        spy = 100 * np.cumprod(1 + np.tile([0.01, -0.008], 60))  # 119 returns: one short of the minimum
        self.assertIsNone(sg.beta(spy * 2, spy, len(spy)))
        longer = 100 * np.cumprod(1 + np.tile([0.01, -0.008], 61))
        self.assertAlmostEqual(sg.beta(longer * 2, longer, len(longer)), 1.0, places=6)


if __name__ == "__main__":
    unittest.main()
