"""Owner 2026-12-04 («κάνε το για όλους»): every remaining agent writes a weekend self-review - Yankos, Periklis,
Koulis, Miltos, Sokratis and the sector agents. Nothing changes."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import agent_reviews as ar
import jarvis_checks
import trader_v2_shadow as ts


def metrics(known, excess, beat, status="judged"):
    return {"known": known, "mean_excess_pct": excess, "beat_spy_pct": beat, "status": status}


EVALUATION = {
    "strategies": {"periklis · momentum_12_1 · long": metrics(232, -0.6, 36.2),
                   "periklis · momentum_12_1 · short": metrics(44, 1.2, 47.7),
                   "yankos · rsi2_mean_reversion · long": metrics(26, -0.7, 42.3, "insufficient_sample")},
    "signals": {"strategies": {"periklis · momentum_12_1 · long": metrics(2590, 0.1, 51.5),
                               "periklis · momentum_12_1 · short": metrics(1005, 0.0, 47.3)}},
    "strategy_tiers": [{"agent": "periklis", "playbook": "momentum_12_1", "direction": "long",
                        "verdict": "ΠΡΟΤΑΣΗ: μόνο καταγραφή"}],
    "control_team": [{"check": "koulis", "other": metrics(582, -0.06, 50.0), "traded": metrics(444, 0.185, 38.6),
                      "other_minus_traded_pct": -0.245, "verdict": "no clear difference"},
                     {"check": "miltos", "other": metrics(3874, -0.33, 45.0), "traded": metrics(444, 0.185, 38.6),
                      "other_minus_traded_pct": -0.517, "verdict": "the trades did better"}],
}
SOKRATIS = {"avoid": {"ideas": 3831, "sessions": 25, "mean_daily_difference_pct": 1.061, "sessions_below_rest": 11},
            "prefer": {"ideas": 5838, "sessions": 25, "mean_daily_difference_pct": 0.397, "sessions_below_rest": 13},
            "hold_week": {"sessions": 6, "mean_daily_gain_pct": 0.809, "sessions_right": 5},
            "close_same_day": {"sessions": 6, "mean_daily_gain_pct": -0.154, "sessions_right": 3},
            "lessons": [{"text": "In periklis momentum_12_1 (long), avoid ..."}, {"text": "In yankos rsi2 ..."}]}


class TraderTests(unittest.TestCase):
    def test_his_strategies_against_his_candidates_and_spy(self):
        review = ar.trader_review("periklis", EVALUATION, sokratis=SOKRATIS, v2=None, history=[],
                                  today=date(2026, 12, 5))
        rows = {r["strategy"]: r for r in review["strategies"]}
        self.assertEqual(set(rows), {"momentum_12_1 · long", "momentum_12_1 · short"})  # his own only
        self.assertEqual(rows["momentum_12_1 · long"]["candidates_beat_spy_pct"], 51.5)
        text = " ".join(review["self_critique"])
        self.assertIn("momentum_12_1 · long", text)   # judged and lagging SPY
        self.assertIn("μόνο καταγραφή", text)          # his tier verdict
        self.assertEqual(review["sokratis_lessons"], 1)
        self.assertEqual((review["verdict"], review["would_adopt"]), ("learning", []))

    def test_lessons_naming_him_in_any_case_count(self):
        # review 2026-12-04: the real texts write "In yankos ..." and "Hold Yankos ..." alike
        sokratis = {"lessons": [{"text": "In yankos support_bounce_swing (long), prefer ..."},
                                {"text": "Hold Yankos support_bounce_swing (long) for about a week ..."},
                                {"text": "In periklis momentum_12_1 (long), avoid ..."}]}
        review = ar.trader_review("yankos", EVALUATION, sokratis=sokratis, v2=None, history=[], today=date(2026, 12, 5))
        self.assertEqual(review["sokratis_lessons"], 2)

    def test_he_would_take_the_v2_split_only_after_its_test_passed(self):
        review = ar.trader_review("yankos", EVALUATION, sokratis=None, v2={"verdict": ts.PASSED}, history=[],
                                  today=date(2027, 2, 6))
        self.assertEqual([a["shadow"] for a in review["would_adopt"]], ["trader_v2_shadow"])
        self.assertEqual(review["verdict"], ar.READY)


class ControlTests(unittest.TestCase):
    def test_koulis_and_miltos_read_their_own_check_with_a_streak(self):
        history = [{"date": "2026-11-28", "verdict_of_check": "no clear difference"}]
        koulis = ar.control_review("koulis", EVALUATION, history=history, today=date(2026, 12, 5))
        self.assertEqual(koulis["check"]["verdict"], "no clear difference")
        self.assertEqual(koulis["weeks_same_verdict"], 2)
        self.assertIn("δεν φαίνεται", " ".join(koulis["self_critique"]))
        miltos = ar.control_review("miltos", EVALUATION, history=[], today=date(2026, 12, 5))
        self.assertIn("καλύτερα", " ".join(miltos["self_critique"]))
        self.assertIsNone(ar.control_review("koulis", {}, history=[], today=date(2026, 12, 5))["check"])


class SokratisAndSectorTests(unittest.TestCase):
    def test_sokratis_reads_whether_his_proposals_were_right(self):
        review = ar.sokratis_review(SOKRATIS, history=[], today=date(2026, 12, 5))
        text = " ".join(review["self_critique"])
        self.assertIn("«απόφυγε»", text)  # what he said to avoid did better: wrong
        self.assertIn("«προτίμησε»", text)
        self.assertNotIn("σωστή πρόταση", text)  # no interval stored: not known whether luck explains it
        lucky = {"avoid": {**SOKRATIS["avoid"], "windows": 9, "interval_95_pct": [-0.4, 1.4]}}
        self.assertIn("δεν ξεχωρίζει από την τύχη",
                      " ".join(ar.sokratis_review(lucky, history=[], today=date(2026, 12, 5))["self_critique"]))
        self.assertIsNone(ar.sokratis_review(None, history=[], today=date(2026, 12, 5))["avoid"])

    def test_sectors_read_their_coverage_and_the_kpi_lab(self):
        batch = {"counts": {"sector_context_published": 1170, "sector_context_unroutable": 49},
                 "results": [{"sector_evidence_tier": t} for t in ["adequate"] * 3 + ["partial", "insufficient", None]]}
        lab = {"sector_kpis": {"factors": {"cash_runway_years": {"verdict": "passes (to shadow)"},
                                           "inventory_vs_sales": {"verdict": "no edge"}}}}
        review = ar.sector_review(batch, lab, history=[{"date": "2026-11-28", "published": 1100}],
                                  today=date(2026, 12, 5))
        self.assertEqual(review["tiers"], {"adequate": 3, "partial": 1, "insufficient": 1, "unknown": 1})
        self.assertEqual(review["published_change"], 70)
        self.assertIn("κανείς", " ".join(review["self_critique"]))  # nobody downstream reads the packets
        missing = ar.sector_review({"counts": {"sector_context_published": 1170}}, None, history=[],
                                   today=date(2026, 12, 5))
        self.assertIn("άγνωστο εταιρείες δεν είχαν κλάδο", " ".join(missing["self_critique"]))  # never a silent 0


class RunTests(unittest.TestCase):
    def test_run_writes_every_agent_and_a_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "output" / "paper_learning").mkdir(parents=True)
            (root / "output" / "paper_learning" / "evaluation_latest.json").write_text(json.dumps(EVALUATION),
                                                                                       encoding="utf-8")
            summary = ar.run(root, today=date(2026, 12, 5))
            for agent in ar.AGENTS:
                self.assertTrue((root / "output" / agent / "weekly_review_latest.md").is_file(), agent)
            self.assertEqual(summary["verdict"], "learning")
            again = ar.run(root, today=date(2026, 12, 12))
            self.assertEqual(again["reviews"]["koulis"]["weeks_same_verdict"], 2)

    def test_jarvis_runs_it_every_weekend(self):
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1]
                                                                   / "jarvis_checks.json")}
        check = checks["agents_weekly_review"]
        self.assertEqual(check["due"], {"kind": "weekly"})
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["agent_reviews.py"])
        self.assertEqual((check["ready_values"], check["waiting_values"]), ([ar.READY], ["learning"]))


if __name__ == "__main__":
    unittest.main()
