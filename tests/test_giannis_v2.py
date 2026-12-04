"""Owner 2026-12-04: Giannis v2 (the proven parts only) in shadow next to the live score, pre-registered test."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import fundamental_lab as fl
import giannis_v2 as gv
import jarvis_checks
import outcome_evaluator as oe


def live_row(ticker, rules, lq, avoid, passed=6, known=8, score_final=5.0):
    return {"ticker": ticker, "fundamental_attention_score": rules, "score_final": score_final,
            "giannis_tier": "Speculative Monitor",
            "fundamental_factors": {"composites": {"long_quality": lq, "avoid": avoid}},
            "quality_factors": {"piotroski": {"passed": passed, "known": known}}}


class AnnotateTests(unittest.TestCase):
    def test_parts_of_a_live_row_and_unknown_stays_unknown(self):
        p = gv.parts(live_row("A", 80.0, 70.0, 20.0, passed=6, known=8))
        self.assertEqual(p, {"rules_score": 80.0, "long_quality": 70.0, "avoid": 20.0, "piotroski_share": 0.75})
        self.assertIsNone(gv.parts(live_row("B", 80.0, 70.0, 20.0, passed=3, known=4))["piotroski_share"])
        self.assertIsNone(gv.parts({"ticker": "C"})["rules_score"])

    def test_annotate_labels_the_run_and_never_touches_the_live_score(self):
        rows = [live_row(f"T{k}", 10.0 * k, 10.0 * k, 100 - 10.0 * k, passed=min(k, 8), known=8) for k in range(10)]
        rows.append({"ticker": "NONE", "score_final": 3.0, "giannis_tier": "Avoid For Now"})
        self.assertEqual(gv.annotate(rows), 10)
        self.assertEqual(rows[9]["giannis_v2"]["label"], "top 20%")
        self.assertEqual(rows[0]["giannis_v2"]["label"], "bottom 20%")
        self.assertEqual(rows[5]["giannis_v2"]["label"], "middle 60%")
        self.assertIsNone(rows[-1]["giannis_v2"]["score"])
        self.assertIsNone(rows[-1]["giannis_v2"]["label"])
        self.assertEqual((rows[-1]["score_final"], rows[-1]["giannis_tier"]), (3.0, "Avoid For Now"))

    def test_the_lab_and_the_live_shadow_use_one_definition(self):
        self.assertIs(fl.v2_scores, gv.v2_scores)
        self.assertEqual(fl.V2_PARTS, gv.PARTS)
        self.assertEqual(fl.MIN_PIOTROSKI_KNOWN, gv.MIN_PIOTROSKI_KNOWN)

    def test_the_outcome_check_judges_the_v2_label(self):
        row = live_row("A", 80.0, 70.0, 20.0)
        row["giannis_v2"] = {"score": 77.0, "label": "top 20%"}
        self.assertEqual(oe.factor_labels(row)["giannis_v2"], "top 20%")
        self.assertEqual(oe.LABEL_ORDER["giannis_v2"][1], ("top 20%", "middle 60%", "bottom 20%"))
        self.assertIsNone(oe.factor_labels(live_row("B", 1.0, 1.0, 1.0))["giannis_v2"])


def spreads(n, v2, live, start="2026-12-07"):
    days = pd.bdate_range(start, periods=n)
    return [{"session": d.date().isoformat(), "v2_spread": v2 + (0.3 if k % 2 else -0.3), "live_spread": live,
             "rows": 500} for k, d in enumerate(days)]


class JudgeTests(unittest.TestCase):
    def test_spread_is_top_minus_bottom_fifth(self):
        rows = [{"v2": float(k), "live": float(-k), "excess": float(k)} for k in range(100)]
        out = gv.session_spreads([("2026-12-07", rows)])[0]
        self.assertGreater(out["v2_spread"], 70)
        self.assertLess(out["live_spread"], -70)
        self.assertEqual(gv.session_spreads([("2026-12-07", rows[:10])]), [])  # too few rows that day

    def test_judged_once_on_the_first_sessions(self):
        good = spreads(gv.JUDGE_AT, 3.0, 0.5) + spreads(30, -20.0, 0.5, start="2027-03-01")
        result = gv.judge(good, today=date(2027, 4, 1))
        self.assertEqual(result["verdict"], gv.PASSED)
        self.assertEqual(result["judged"]["sessions"], gv.JUDGE_AT)

    def test_collecting_no_gain_deadline_and_earlier_sessions_not_counted(self):
        self.assertEqual(gv.judge(spreads(gv.JUDGE_AT - 1, 3.0, 0.5), today=date(2027, 1, 5))["verdict"], "collecting")
        self.assertEqual(gv.judge(spreads(5, 3.0, 0.5), today=gv.DEADLINE)["verdict"], "deadline_insufficient")
        self.assertEqual(gv.judge(spreads(gv.JUDGE_AT, 0.6, 0.5), today=date(2027, 4, 1))["verdict"], "no clear gain")
        before = spreads(10, 3.0, 0.5, start="2026-11-02")
        result = gv.judge(before + spreads(gv.JUDGE_AT - 1, 3.0, 0.5), today=date(2027, 1, 5))
        self.assertEqual((result["before_since"], result["verdict"]), (10, "collecting"))

    def test_entries_read_the_archived_runs_with_v2(self):
        days = pd.bdate_range("2026-12-07", periods=gv.HORIZON + 2)
        spy = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        stock = pd.DataFrame({"Open": 10.0, "Close": [10.0] * (gv.HORIZON - 1) + [11.0] * 3}, index=days)
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            for name, with_v2 in (("full_research_20261207_010000", True), ("full_research_20261205_010000", False)):
                (runs / name / "artifacts").mkdir(parents=True)
                row = {"ticker": "AAA", "score_final": 6.0, **({"giannis_v2": {"score": 55.0}} if with_v2 else {})}
                (runs / name / "artifacts" / "giannis_rule_based_latest.json").write_text(
                    json.dumps({"results": [row]}), encoding="utf-8")
            found = gv.entries(runs, lambda t: spy if t == "SPY" else stock)
        self.assertEqual([session for session, _ in found], ["2026-12-07"])  # the run without v2 is not read
        item = found[0][1][0]
        self.assertEqual((item["v2"], item["live"]), (55.0, 6.0))
        self.assertAlmostEqual(item["excess"], 10.0)

    def test_a_run_started_after_the_open_enters_the_next_session(self):
        # review 2026-12-04: 18:00 Athens on 12/07 is 11:00 in New York, after that session's open
        days = pd.bdate_range("2026-12-07", periods=gv.HORIZON + 3)
        spy = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            for name in ("full_research_20261207_010000", "full_research_20261207_180000"):
                (runs / name / "artifacts").mkdir(parents=True)
                (runs / name / "artifacts" / "giannis_rule_based_latest.json").write_text(json.dumps(
                    {"results": [{"ticker": "AAA", "score_final": 6.0, "giannis_v2": {"score": 55.0}}]}),
                    encoding="utf-8")
            found = gv.entries(runs, lambda t: spy)
        self.assertEqual([session for session, _ in found], ["2026-12-07", "2026-12-08"])


class LockTests(unittest.TestCase):
    def test_the_first_final_verdict_is_kept(self):
        days = pd.bdate_range("2026-12-07", periods=gv.HORIZON + 2)
        spy = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "output" / "runs").mkdir(parents=True)
            first = gv.run(root, lambda t: spy, today=gv.DEADLINE)  # no sample by the deadline: final, locked
            self.assertEqual(first["verdict"], "deadline_insufficient")
            self.assertIsNotNone(first["lock"])
            again = gv.run(root, lambda t: spy, today=gv.DEADLINE)
            self.assertEqual((again["verdict"], again["verdict_today"]), ("deadline_insufficient", "deadline_insufficient"))
            dry = gv.run(Path(tmp) / "elsewhere", lambda t: spy, today=date(2027, 1, 5), write=False)
            self.assertEqual((dry["verdict"], dry["lock"]), ("collecting", None))


class WiringTests(unittest.TestCase):
    def test_jarvis_check_raises_every_final_verdict(self):
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1]
                                                                   / "jarvis_checks.json")}
        check = checks["giannis_v2_shadow"]
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["giannis_v2.py"])
        self.assertEqual(check["ready_values"], [gv.PASSED, "no clear gain", "deadline_insufficient"])
        self.assertEqual(check["waiting_values"], ["collecting"])

    def test_giannis_annotates_v2_in_shadow(self):
        source = (Path(__file__).resolve().parents[1] / "giannis_rule_based_from_shortlist.py").read_text(encoding="utf-8")
        self.assertIn("giannis_v2.annotate(scored)", source)

    def test_report_in_greek(self):
        result = {"verdict": "collecting", "sessions": 0, "before_since": 0, "v2_spread_mean": None,
                  "live_spread_mean": None, "judged": None}
        text = gv.render(result)
        self.assertIn("Giannis v2", text)
        self.assertIn("άγνωστο", text)


if __name__ == "__main__":
    unittest.main()
