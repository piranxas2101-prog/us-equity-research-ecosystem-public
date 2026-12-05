"""Owner 2026-12-04: Petros's gate to the traders rebuilt from Giannis v2, in shadow next to today's gate."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import jarvis_checks
import petros_gate_v2 as pg


def decision(ticker, risk="Low", instrument="common", ready=False):
    return {"ticker": ticker, "risk_level": risk, "instrument_type": instrument,
            "research_readiness": {"execution_ready": ready}}


class AnnotateTests(unittest.TestCase):
    def test_top_40_percent_of_v2_passes_unless_high_risk_or_not_common(self):
        rows = [decision(f"T{k}") for k in range(10)]
        rows[9]["risk_level"] = "High"
        rows[8]["instrument_type"] = "warrant"
        giannis = [{"ticker": f"T{k}", "giannis_v2": {"score": float(k)}} for k in range(10)]
        self.assertEqual(pg.annotate(rows, giannis), 10)
        passes = [r["petros_gate_v2"]["passes"] for r in rows]
        self.assertEqual(passes, [False] * 6 + [True, True, False, False])  # 6, 7 pass; 8 warrant, 9 High risk
        self.assertEqual(rows[7]["petros_gate_v2"]["today_gate"], False)
        self.assertNotIn("execution_ready", rows[7])  # today's gate untouched
        self.assertEqual(rows[7]["research_readiness"], {"execution_ready": False})

    def test_unknown_v2_is_unknown_never_blocked(self):
        rows = [decision("A"), decision("B")]
        pg.annotate(rows, [{"ticker": "A", "giannis_v2": {"score": None}}])
        self.assertIsNone(rows[0]["petros_gate_v2"]["passes"])
        self.assertIsNone(rows[1]["petros_gate_v2"]["passes"])


def stats(n, v2_pass, live_pass, v2_blocked=0.0, start="2026-12-07"):
    days = pd.bdate_range(start, periods=n)
    return [{"session": d.date().isoformat(), "v2_pass": v2_pass + (0.3 if k % 2 else -0.3), "live_pass": live_pass,
             "v2_blocked": v2_blocked} for k, d in enumerate(days)]


class JudgeTests(unittest.TestCase):
    def test_session_means_of_each_group(self):
        items = ([{"v2_gate": True, "live_gate": False, "excess": 2.0}] * 40
                 + [{"v2_gate": False, "live_gate": True, "excess": -1.0}] * 40
                 + [{"v2_gate": None, "live_gate": True, "excess": 50.0}] * 5)
        out = pg.session_stats([("2026-12-07", items)])[0]
        self.assertEqual((out["v2_pass"], out["v2_blocked"]), (2.0, -1.0))
        self.assertAlmostEqual(out["live_pass"], (40 * -1.0 + 5 * 50.0) / 45, places=3)
        self.assertEqual(pg.session_stats([("2026-12-07", items[:10])]), [])  # too few names in a group that day

    def test_judged_once_and_its_verdicts(self):
        self.assertEqual(pg.judge(stats(pg.JUDGE_AT, 2.0, 0.5, -1.0), today=date(2027, 4, 1))["verdict"], pg.PASSED)
        self.assertEqual(pg.judge(stats(pg.JUDGE_AT, 0.6, 0.5, -1.0), today=date(2027, 4, 1))["verdict"],
                         "no clear gain")
        self.assertEqual(pg.judge(stats(pg.JUDGE_AT, 2.0, 0.5, 3.0), today=date(2027, 4, 1))["verdict"],
                         "no clear gain")  # passing v2 must also beat what v2 blocks
        self.assertEqual(pg.judge(stats(5, 2.0, 0.5), today=date(2027, 1, 5))["verdict"], "collecting")
        self.assertEqual(pg.judge(stats(5, 2.0, 0.5), today=pg.DEADLINE)["verdict"], "deadline_insufficient")
        later = stats(pg.JUDGE_AT, 2.0, 0.5, -1.0) + stats(20, -30.0, 0.5, start="2027-03-01")
        self.assertEqual(pg.judge(later, today=date(2027, 4, 1))["judged"]["sessions"], pg.JUDGE_AT)

    def test_entries_read_the_archived_petros_runs(self):
        days = pd.bdate_range("2026-12-07", periods=pg.HORIZON + 2)
        spy = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        stock = pd.DataFrame({"Open": 10.0, "Close": [10.0] * (pg.HORIZON - 1) + [11.0] * 3}, index=days)
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            (runs / "full_research_20261207_010000" / "artifacts").mkdir(parents=True)
            row = {**decision("AAA", ready=True), "petros_gate_v2": {"passes": False}}
            (runs / "full_research_20261207_010000" / "artifacts" / "petros_review_latest.json").write_text(
                json.dumps({"results": [row]}), encoding="utf-8")
            found = pg.entries(runs, lambda t: spy if t == "SPY" else stock)
        item = found[0][1][0]
        self.assertEqual((item["v2_gate"], item["live_gate"]), (False, True))
        self.assertAlmostEqual(item["excess"], 10.0)

    def test_run_locks_and_reports(self):
        days = pd.bdate_range("2026-12-07", periods=3)
        spy = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "output" / "runs").mkdir(parents=True)
            result = pg.run(root, lambda t: spy, today=date(2026, 12, 8))
            self.assertEqual(result["verdict"], "collecting")
            self.assertFalse(result["active_decisions_changed"])
            self.assertIn("Petros", (root / "output" / "strategy_lab" / "petros_gate_v2_latest.md").read_text(
                encoding="utf-8"))


class WiringTests(unittest.TestCase):
    def test_petros_annotates_and_jarvis_raises_every_final_verdict(self):
        root = Path(__file__).resolve().parents[1]
        self.assertIn("petros_gate_v2.annotate(rows, giannis_result_rows)",
                      (root / "petros_agent.py").read_text(encoding="utf-8"))
        checks = {c["id"]: c for c in jarvis_checks.load_registry(root / "jarvis_checks.json")}
        check = checks["petros_gate_v2_shadow"]
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["petros_gate_v2.py"])
        self.assertEqual(check["ready_values"], [pg.PASSED, "no clear gain", "deadline_insufficient"])


if __name__ == "__main__":
    unittest.main()
