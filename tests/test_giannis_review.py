"""Owner 2026-12-04: Giannis reads his own shadows every weekend and learns from them (his critical ability); when one
is proven he would take it - a rehearsal first, nothing reads it, the live score unchanged."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import giannis_review as gr
import giannis_v2 as gv
import jarvis_checks


def cells(order: list[str], medians: list[float], dates: int = 25) -> dict:
    return {label: {"sample_count": 500, "distinct_dates": dates, "median_excess_pct": m} for label, m in zip(order, medians)}


TIERS = ["Core Watchlist", "Selective Watchlist", "Speculative Monitor", "Avoid For Now"]
EVALUATION = {"results": [
    {"agent_id": "giannis", "horizon_days": 20, "label_order": TIERS, "ordering": "mixed",
     "cells": cells(TIERS, [-0.7, 1.7, 3.7, 1.6])},
    {"agent_id": "giannis", "horizon_days": 10, "label_order": TIERS, "ordering": "mixed",
     "cells": cells(TIERS, [-0.1, 0.9, 1.7, 0.7])},
    {"agent_id": "giannis_piotroski", "horizon_days": 10, "label_order": ["strong (7-9)", "middle (4-6)", "weak (0-3)"],
     "ordering": "ordered", "cells": cells(["strong (7-9)", "middle (4-6)", "weak (0-3)"], [1.8, 1.4, -4.6])},
    {"agent_id": "giannis_long_quality", "horizon_days": 10, "label_order": ["top 20%", "middle 60%", "bottom 20%"],
     "ordering": "insufficient_sample", "cells": cells(["top 20%", "middle 60%", "bottom 20%"], [1.0, 0.5, 0.1], 7)},
]}


class ReviewTests(unittest.TestCase):
    def test_his_own_tiers_and_the_best_minus_worst(self):
        review = gr.build(EVALUATION, v2={"verdict": "collecting", "sessions": 3}, lab=None, history=[],
                          today=date(2026, 12, 5))
        own = review["own_tiers"]["20"]
        self.assertEqual((own["best_label"], own["worst_label"]), ("Core Watchlist", "Avoid For Now"))
        self.assertAlmostEqual(own["best_minus_worst"], -2.3)
        self.assertTrue(own["top_tier_worst_of_all"])
        self.assertIn("Core", " ".join(review["self_critique"]))

    def test_shadows_listed_with_their_state_and_nothing_adopted_while_unproven(self):
        review = gr.build(EVALUATION, v2={"verdict": "collecting", "sessions": 3}, lab=None, history=[],
                          today=date(2026, 12, 5))
        shadows = {s["name"]: s for s in review["shadows"]}
        self.assertEqual(shadows["giannis_piotroski"]["ordering"]["10"], "ordered")
        self.assertEqual(shadows["giannis_long_quality"]["ordering"]["10"], "insufficient_sample")
        self.assertEqual(review["would_adopt"], [])
        self.assertEqual(review["verdict"], "learning")
        self.assertFalse(review["active_decisions_changed"])

    def test_only_a_passed_pre_registered_test_is_proof(self):
        # an ordered live label is description, never proof; v2 passing its one-time test is
        review = gr.build(EVALUATION, v2={"verdict": gv.PASSED, "sessions": 40}, lab=None, history=[],
                          today=date(2027, 2, 6))
        self.assertEqual([a["shadow"] for a in review["would_adopt"]], ["giannis_v2"])
        self.assertEqual(review["verdict"], gr.READY)
        self.assertIn("rehearsal", review["would_adopt"][0]["status"])

    def test_streaks_come_from_earlier_weekends(self):
        history = [{"date": "2026-11-28", "own_tiers": {"20": {"top_tier_worst_of_all": True}}},
                   {"date": "2026-11-21", "own_tiers": {"20": {"top_tier_worst_of_all": True}}},
                   {"date": "2026-11-14", "own_tiers": {"20": {"top_tier_worst_of_all": False}}}]
        review = gr.build(EVALUATION, v2=None, lab=None, history=history, today=date(2026, 12, 5))
        self.assertEqual(review["own_tiers"]["20"]["weeks_top_tier_worst"], 3)

    def test_core_alone_or_unknown_is_not_the_worst_of_all(self):
        # review 2026-12-04: with nothing else known Core cannot be "the worst of all"; without Core it is unknown
        alone = {"results": [{"agent_id": "giannis", "horizon_days": 20, "label_order": TIERS, "ordering": "mixed",
                              "cells": cells(TIERS[:1], [-0.7])}]}
        own = gr.build(alone, v2=None, lab=None, history=[], today=date(2026, 12, 5))["own_tiers"]["20"]
        self.assertEqual((own["top_tier_worst_of_all"], own["weeks_top_tier_worst"]), (None, 0))
        missing = {"results": [{"agent_id": "giannis", "horizon_days": 20, "label_order": TIERS, "ordering": "mixed",
                                "cells": cells(TIERS[1:], [1.7, 3.7, 1.6])}]}
        own = gr.build(missing, v2=None, lab=None, history=[], today=date(2026, 12, 5))["own_tiers"]["20"]
        self.assertIsNone(own["top_tier_worst_of_all"])

    def test_unknown_stays_unknown(self):
        review = gr.build({"results": []}, v2=None, lab=None, history=[], today=date(2026, 12, 5))
        self.assertIsNone(review["own_tiers"]["20"]["best_minus_worst"])
        self.assertEqual(review["v2"]["verdict"], None)
        self.assertIn("άγνωστο", gr.render(review))

    def test_run_writes_the_weekend_and_keeps_the_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            (root / "output" / "outcome_evaluation_latest.json").write_text(json.dumps(EVALUATION), encoding="utf-8")
            gr.run(root, today=date(2026, 11, 28))
            result = gr.run(root, today=date(2026, 12, 5))
            out = root / "output" / "giannis"
            self.assertTrue((out / "weekly_review_2026-12-05.md").is_file())
            self.assertTrue((out / "weekly_review_latest.json").is_file())
            self.assertEqual(result["own_tiers"]["20"]["weeks_top_tier_worst"], 2)
            again = gr.run(root, today=date(2026, 12, 5))  # the same weekend twice counts once
            self.assertEqual(again["own_tiers"]["20"]["weeks_top_tier_worst"], 2)


class WiringTests(unittest.TestCase):
    def test_jarvis_runs_it_every_weekend_and_raises_it_when_something_would_be_adopted(self):
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1]
                                                                   / "jarvis_checks.json")}
        check = checks["giannis_weekly_review"]
        self.assertEqual(check["due"], {"kind": "weekly"})
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["giannis_review.py"])
        self.assertEqual(check["ready_values"], [gr.READY])
        self.assertEqual(check["waiting_values"], ["learning"])


if __name__ == "__main__":
    unittest.main()
