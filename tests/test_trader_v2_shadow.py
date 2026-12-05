"""Owner 2026-12-04: the traders' live candidates against Giannis v2, in shadow - no filter, no order changes."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import jarvis_checks
import trader_v2_shadow as ts


def giannis_row(ticker, rules, lq, avoid, passed=6, known=8):
    return {"ticker": ticker, "fundamental_attention_score": rules,
            "fundamental_factors": {"composites": {"long_quality": lq, "avoid": avoid}},
            "quality_factors": {"piotroski": {"passed": passed, "known": known}}}


class CandidateTests(unittest.TestCase):
    def test_each_candidate_takes_its_v2_rank_and_signed_excess(self):
        days = pd.bdate_range("2026-12-07", periods=ts.HORIZON + 2)
        spy = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        up = pd.DataFrame({"Open": 10.0, "Close": 11.0}, index=days)
        giannis = [giannis_row(f"T{k}", 10.0 * k, 10.0 * k, 100 - 10.0 * k, passed=min(k, 8)) for k in range(10)]
        board = {"yankos": {"T9": [{"signal_verdict": "candidate", "trade_direction": "long",
                                    "playbook_name": "support_bounce_swing"}]},
                 "periklis": {"T0": [{"signal_verdict": "candidate", "trade_direction": "short",
                                      "playbook_name": "momentum_12_1"}],
                              "T5": [{"signal_verdict": "watch", "trade_direction": "short",
                                      "playbook_name": "momentum_12_1"}]}}
        items = ts.candidates(giannis, board, frames=lambda t: spy if t == "SPY" else up,
                              session=days[0].date(), end=days[ts.HORIZON - 1].date())
        by = {(i["agent"], i["ticker"]): i for i in items}
        self.assertEqual(set(by), {("yankos", "T9"), ("periklis", "T0")})  # only candidates
        self.assertGreater(by[("yankos", "T9")]["v2_rank"], 0.8)
        self.assertLess(by[("periklis", "T0")]["v2_rank"], 0.2)
        self.assertAlmostEqual(by[("yankos", "T9")]["excess"], 10.0)
        self.assertAlmostEqual(by[("periklis", "T0")]["excess"], -10.0)  # a short loses when the stock rises


def items(n_good, n_rest, good_x, rest_x, side):
    low = side == "short"
    return ([{"ticker": f"G{side}{k}", "direction": side, "v2_rank": 0.1 if low else 0.9, "excess": good_x}
             for k in range(n_good)]
            + [{"ticker": f"R{side}{k}", "direction": side, "v2_rank": 0.7 if low else 0.3, "excess": rest_x}
               for k in range(n_rest)])


class JudgeTests(unittest.TestCase):
    def test_session_spreads_for_shorts_and_longs(self):
        out = ts.session_stats([("2026-12-07", items(12, 12, 2.0, -1.0, "short") + items(12, 12, 1.0, 0.0, "long"))])[0]
        self.assertEqual((out["short"], out["long"]), (3.0, 1.0))
        self.assertIsNone(ts.session_stats([("2026-12-07", items(3, 12, 2.0, -1.0, "short"))])[0]["short"])

    def test_one_stock_picked_twice_is_one_trade(self):
        # review 2026-12-04: the same stock from two playbooks (or both traders) counts once that day
        doubled = items(12, 12, 2.0, -1.0, "short")
        doubled += [{**doubled[0], "excess": 50.0}] * 5  # five more rows of the first good stock
        out = ts.session_stats([("2026-12-07", doubled)])[0]
        self.assertEqual((out["short"], out["n_short"]), (3.0, 24))

    def test_judged_once_shorts_primary(self):
        days = pd.bdate_range("2026-12-07", periods=ts.JUDGE_AT + 20)
        stats = [{"session": d.date().isoformat(), "short": 2.0 + (0.3 if k % 2 else -0.3), "long": 0.1}
                 for k, d in enumerate(days)]
        result = ts.judge(stats, today=date(2027, 4, 1))
        self.assertEqual(result["sides"]["short"]["verdict"], ts.PASSED)
        self.assertEqual(result["sides"]["long"]["verdict"], "no clear gain")
        self.assertEqual(result["verdict"], ts.PASSED)  # the short side is the registered one
        self.assertEqual(ts.judge(stats[:5], today=date(2027, 1, 5))["verdict"], "collecting")
        self.assertEqual(ts.judge(stats[:5], today=ts.DEADLINE)["verdict"], "deadline_insufficient")

    def test_run_writes_and_locks(self):
        days = pd.bdate_range("2026-12-07", periods=3)
        spy = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "output" / "runs").mkdir(parents=True)
            result = ts.run(root, lambda t: spy, board_for=lambda p, s: None, today=date(2026, 12, 8))
            self.assertEqual(result["verdict"], "collecting")
            self.assertFalse(result["active_decisions_changed"])
            text = (root / "output" / "strategy_lab" / "trader_v2_shadow_latest.md").read_text(encoding="utf-8")
            self.assertIn("v2", text)


class WiringTests(unittest.TestCase):
    def test_jarvis_check(self):
        root = Path(__file__).resolve().parents[1]
        checks = {c["id"]: c for c in jarvis_checks.load_registry(root / "jarvis_checks.json")}
        check = checks["trader_v2_shadow"]
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["trader_v2_shadow.py"])
        self.assertEqual(check["ready_values"], [ts.PASSED, "no clear gain", "deadline_insufficient"])
        self.assertEqual(json.loads(json.dumps(check["waiting_values"])), ["collecting"])


if __name__ == "__main__":
    unittest.main()
