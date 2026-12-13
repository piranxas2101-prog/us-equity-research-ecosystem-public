"""Review 2026-12-12 (RULES_REVIEW section 19): in Petros an unknown risk level stays unknown and never passes."""
from __future__ import annotations

import unittest

import petros_agent
import priced_in_assessment
import research_readiness

RUN_ID = "run_petros_unknown_test"


def giannis_row(**changes) -> dict:
    row = {
        "ticker": "TEST", "company": "Test Corp", "fresh_primary_data": True, "fundamentals_fresh": True,
        "source_base": {"snapshot_time": "2026-08-27T10:00:00Z", "primary_data_feed": "test_fundamental_provider"},
        "score_final": 8.8, "giannis_tier": "Core", "risk_level": "Low", "instrument_type": "common",
        "catalyst_scoring_status": "classified", "catalyst_direction": "positive", "share_price": 10.0,
        "forward_pe": 18.0, "trailing_pe": 20.0, "price_to_sales": 2.5, "revenue_growth": 0.20,
        "earnings_growth": 0.25, "profit_margin": 0.15,
    }
    row.update(changes)
    return row


def ready_row(**changes) -> dict:
    row = {**giannis_row(**changes), "petros_verdict": "candidate"}
    priced = priced_in_assessment.assess(row, run_id=RUN_ID, run_timestamp="2026-08-27T10:00:00Z")
    row["priced_in_status"], row["priced_in_assessment"] = priced["priced_in_status"], priced
    return row


class PetrosUnknownRiskTests(unittest.TestCase):
    def test_known_low_risk_still_passes(self):
        decision = petros_agent.score_petros_fundamental(giannis_row(), {})
        self.assertEqual(decision["risk_level"], "Low")
        self.assertEqual(decision["petros_verdict"], "candidate")

    def test_unknown_risk_is_not_a_default_medium_and_never_passes(self):
        for missing in (None, "", "garbled"):
            decision = petros_agent.score_petros_fundamental(giannis_row(risk_level=missing), {})
            self.assertEqual(decision["risk_level"], "Unknown")
            self.assertNotIn(decision["petros_verdict"], {"candidate", "manual_review"})
            self.assertEqual(decision["confidence"], "Low")
            # scored like Medium (-0.35): 8.8 -> 8.45
            self.assertAlmostEqual(decision["petros_score"], 8.45)

    def test_readiness_blocks_an_unknown_risk(self):
        known = research_readiness.assess(ready_row())
        self.assertTrue(known["execution_ready"])
        for missing in (None, "", "garbled"):
            readiness = research_readiness.assess(ready_row(risk_level=missing))
            self.assertFalse(readiness["execution_ready"])
            self.assertIn("risk_unknown", readiness["decision_blockers"])
        high = research_readiness.assess(ready_row(risk_level="High"))
        self.assertIn("high_risk", high["decision_blockers"])
        self.assertNotIn("risk_unknown", high["decision_blockers"])


if __name__ == "__main__":
    unittest.main()
