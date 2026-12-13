"""Owner 2026-12-14: Petros's gate with candidates only, in shadow next to today's gate, judged once."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import jarvis_checks
import petros_gate_candidate as gc
import petros_review


def decision(verdict="manual_review", risk="Low", ready=True, missing=None):
    return {"ticker": "AAA", "petros_verdict": verdict, "risk_level": risk,
            "research_readiness": {"execution_ready": ready},
            "deterministic_valuation": {"status": "not_assessed", "missing": missing} if missing else
            {"status": "assessed"}}


def sessions(n, kept, removed=0.0, start="2026-12-15"):
    return [{"session": d.date().isoformat(), "kept": kept + (0.2 if k % 2 else -0.2), "removed": removed,
             "n_kept": 10, "n_removed": 300} for k, d in enumerate(pd.bdate_range(start, periods=n))]


class SessionTests(unittest.TestCase):
    def items(self, rows):
        return [{**gc.item(row), "excess": excess} for row, excess in rows]

    def test_compares_only_names_todays_gate_passes_and_leaves_unknown_returns_out(self):
        rows = ([(decision("candidate", "Medium"), 2.0)] * gc.MIN_KEPT + [(decision(), -1.0)] * gc.MIN_REMOVED
                + [(decision("candidate", ready=False), 90.0), (decision("watch", ready=False), 90.0),
                   (decision("candidate"), None)])
        out = gc.session_stats([("2026-12-15", self.items(rows))])[0]
        self.assertEqual((out["kept"], out["removed"], out["n_kept"]), (2.0, -1.0, gc.MIN_KEPT))
        self.assertEqual(gc.session_stats([("2026-12-15", self.items(rows[1:]))]), [])  # one candidate short

    def test_counts_what_the_two_dropped_variants_would_remove(self):
        rows = ([(decision("candidate"), 1.0)] * gc.MIN_KEPT + [(decision(), 1.0)] * gc.MIN_REMOVED
                + [(decision(risk="Medium"), 1.0), (decision(missing=["positive_free_cash_flow"]), 1.0),
                   (decision(missing=["cash"]), 1.0)])
        self.assertEqual(gc.session_stats([("2026-12-15", self.items(rows))])[0]["removed_by_dropped_variants"],
                         {"positive_fcf": 1, "no_medium_manual": 1})


class JudgeTests(unittest.TestCase):
    def test_judged_once_on_the_first_sessions(self):
        rows = sessions(gc.JUDGE_AT, 2.0) + sessions(20, -50.0, start="2027-04-01")
        result = gc.judge(rows, today=date(2027, 4, 29))
        self.assertEqual((result["verdict"], result["judged"]["sessions"]), (gc.PASSED, gc.JUDGE_AT))

    def test_the_margin_and_the_interval_both_bind(self):
        self.assertEqual(gc.judge(sessions(gc.JUDGE_AT, 0.3))["verdict"], gc.NO_GAIN)
        noisy = [{**s, "kept": 40.0 if k < 10 else -5.0} for k, s in enumerate(sessions(gc.JUDGE_AT, 0.0))]
        result = gc.judge(noisy)
        self.assertGreater(result["judged"]["difference_mean"], gc.MARGIN)
        self.assertEqual(result["verdict"], gc.NO_GAIN)

    def test_the_autumn_never_counts_and_the_deadline_says_so(self):
        result = gc.judge(sessions(60, 5.0, start="2026-09-21"), today=date(2027, 1, 5))
        self.assertEqual((result["sessions"], result["before_since"]["sessions"], result["verdict"]),
                         (0, 60, "collecting"))
        self.assertEqual(gc.judge(sessions(5, 5.0), today=gc.DEADLINE)["verdict"], gc.INSUFFICIENT)


class RunTests(unittest.TestCase):
    def test_reads_archived_runs_and_reports(self):
        days = pd.bdate_range("2026-12-15", periods=gc.HORIZON + 1)
        spy = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        stock = pd.DataFrame({"Open": 10.0, "Close": 11.0}, index=days)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "output" / "runs" / "full_research_20261215_010000" / "artifacts"
            folder.mkdir(parents=True)
            rows = [decision("candidate")] * gc.MIN_KEPT + [decision()] * gc.MIN_REMOVED
            (folder / "petros_review_latest.json").write_text(json.dumps({"results": rows}), encoding="utf-8")
            result = gc.run(root, lambda t: spy if t == "SPY" else stock, today=date(2027, 1, 4))
            report = (root / "output" / "strategy_lab" / "petros_gate_candidate_latest.md").read_text(encoding="utf-8")
        self.assertEqual((result["since_start"]["kept_mean"], result["verdict"]), (10.0, "collecting"))
        self.assertFalse(result["active_decisions_changed"])
        self.assertIn("Petros", report)


class WiringTests(unittest.TestCase):
    def test_jarvis_raises_every_final_verdict(self):
        root = Path(__file__).resolve().parents[1]
        check = {c["id"]: c for c in jarvis_checks.load_registry(root / "jarvis_checks.json")}[
            "petros_gate_candidate_shadow"]
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["petros_gate_candidate.py"])
        self.assertEqual(check["ready_values"], [gc.PASSED, gc.NO_GAIN, gc.INSUFFICIENT])

    def test_petros_would_adopt_it_only_once_it_passed(self):
        def adopt(verdict):
            return [a["shadow"] for a in petros_review.build(
                None, gate_v2=None, lab=None, model=None, history=[], today=date(2027, 3, 1),
                gate_candidate={"verdict": verdict})["would_adopt"]]

        self.assertEqual(adopt("collecting"), [])
        self.assertEqual(adopt(gc.PASSED), ["petros_gate_candidate"])


if __name__ == "__main__":
    unittest.main()
