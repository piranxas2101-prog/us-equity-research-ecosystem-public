"""Owner 2026-12-04: Petros's weekend self-review, as Giannis's: his verdicts, his gate, his shadows. Nothing changes."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import jarvis_checks
import petros_gate_v2 as pg
import petros_review as pr


def cells(values: dict[str, tuple[float, int]]) -> dict:
    return {label: {"median_excess_pct": m, "sample_count": n, "distinct_dates": 25} for label, (m, n) in values.items()}


EVALUATION = {"results": [
    {"agent_id": "petros", "horizon_days": 20, "ordering": "mixed",
     "cells": cells({"candidate": (1.76, 900), "manual_review": (0.38, 10900), "watch": (3.44, 13000),
                     "reject": (1.81, 16000)})},
    {"agent_id": "petros", "horizon_days": 10, "ordering": "mixed",
     "cells": cells({"candidate": (0.5, 1100), "manual_review": (0.56, 15500), "watch": (1.57, 18000),
                     "reject": (0.93, 22000)})},
]}


class ReviewTests(unittest.TestCase):
    def test_his_verdicts_and_his_gate(self):
        review = pr.build(EVALUATION, gate_v2={"verdict": "collecting", "sessions": 0}, lab=None, model=None,
                          history=[], today=date(2026, 12, 5))
        gate = review["own"]["20"]
        self.assertAlmostEqual(gate["gate_pass_median"], (1.76 * 900 + 0.38 * 10900) / 11800, places=3)
        self.assertAlmostEqual(gate["gate_blocked_median"], (3.44 * 13000 + 1.81 * 16000) / 29000, places=3)
        self.assertTrue(gate["gate_passed_worse"])
        self.assertEqual(gate["weeks_gate_worse"], 1)
        self.assertEqual(gate["medians"]["manual_review"], 0.38)  # manual_review is read too, it passes the gate
        self.assertIn("πύλη", " ".join(review["self_critique"]))
        self.assertEqual((review["verdict"], review["would_adopt"]), ("learning", []))
        self.assertFalse(review["active_decisions_changed"])

    def test_streak_unknown_and_adoption_only_on_a_passed_test(self):
        history = [{"date": "2026-11-28", "own": {"20": {"gate_passed_worse": True}}}]
        review = pr.build(EVALUATION, gate_v2={"verdict": pg.PASSED, "sessions": 40}, lab=None, model=None,
                          history=history, today=date(2027, 2, 6))
        self.assertEqual(review["own"]["20"]["weeks_gate_worse"], 2)
        self.assertEqual([a["shadow"] for a in review["would_adopt"]], ["petros_gate_v2"])
        self.assertEqual(review["verdict"], pr.READY)
        empty = pr.build({"results": []}, gate_v2=None, lab=None, model=None, history=[], today=date(2026, 12, 5))
        self.assertIsNone(empty["own"]["20"]["gate_passed_worse"])
        self.assertIn("άγνωστο", pr.render(empty))

    def test_the_model_and_the_five_year_lab(self):
        lab = {"giannis": {"petros": {"dcf_upside": {"verdict": "passes (to shadow)"},
                                      "gate_pass_vs_blocked": {"60": {"spread_pct": 2.68}}}}}
        model = {"metrics": {"roc_auc": 0.584}, "trained_at": "2026-12-03"}
        review = pr.build(EVALUATION, gate_v2=None, lab=lab, model=model, history=[], today=date(2026, 12, 5))
        shadows = {s["name"]: s for s in review["shadows"]}
        self.assertEqual(shadows["dcf"]["five_year"], "passes (to shadow)")
        self.assertEqual(shadows["gate"]["five_year_spread_pct"], 2.68)
        self.assertEqual(shadows["model"]["roc_auc"], 0.584)
        self.assertFalse(shadows["model"]["meets_floor"])
        self.assertIn(f"όριο {shadows['model']['floor']}", pr.render(review))  # the floor as the code has it

    def test_manual_review_alone_is_not_the_worst(self):
        # review 2026-12-04: with no other verdict known, "the worst of my verdicts" cannot be said
        alone = {"results": [{"agent_id": "petros", "horizon_days": 20, "ordering": "mixed",
                              "cells": cells({"manual_review": (0.38, 10900)})}]}
        review = pr.build(alone, gate_v2=None, lab=None, model=None, history=[], today=date(2026, 12, 5))
        self.assertNotIn("χειρότερη ετυμηγορία", " ".join(review["self_critique"]))
        self.assertIn("χειρότερη ετυμηγορία", " ".join(pr.build(EVALUATION, gate_v2=None, lab=None, model=None,
                                                                  history=[], today=date(2026, 12, 5))["self_critique"]))

    def test_run_writes_and_keeps_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            (root / "output" / "outcome_evaluation_latest.json").write_text(json.dumps(EVALUATION), encoding="utf-8")
            pr.run(root, today=date(2026, 11, 28))
            result = pr.run(root, today=date(2026, 12, 5))
            self.assertTrue((root / "output" / "petros" / "weekly_review_2026-12-05.md").is_file())
            self.assertEqual(result["own"]["20"]["weeks_gate_worse"], 2)
            self.assertEqual(pr.run(root, today=date(2026, 12, 5))["own"]["20"]["weeks_gate_worse"], 2)


class WiringTests(unittest.TestCase):
    def test_jarvis_runs_it_every_weekend(self):
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1]
                                                                   / "jarvis_checks.json")}
        check = checks["petros_weekly_review"]
        self.assertEqual(check["due"], {"kind": "weekly"})
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["petros_review.py"])
        self.assertEqual((check["ready_values"], check["waiting_values"]), ([pr.READY], ["learning"]))


if __name__ == "__main__":
    unittest.main()
