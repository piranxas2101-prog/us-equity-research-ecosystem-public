"""Owner 2026-12-12 (RULES_REVIEW section 37, docs/agent_reviews/2026-12-12/yankos.md): the Yankos changes for after P1."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import koulis_risk_gate
import playbook_framework
import strategy_tiers
import trader_trade_plan
import yankos_strategy_agent

ROOT = Path(__file__).resolve().parents[1]


class YankosAfterP1Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = playbook_framework.catalog_by_id(
            playbook_framework.load_catalog(ROOT / "playbook_catalog_v2.json"))
        self.config = json.loads((ROOT / "yankos_playbooks.json").read_text(encoding="utf-8"))
        self.row = {
            "agent_name": "yankos", "ticker": "TEST", "company": "Test Corp",
            "trade_direction": "long", "playbook_name": "support_bounce_swing",
            "signal_score": 8.2, "signal_verdict": "candidate", "confidence": "High",
            "instrument_type": "common", "risk_level": "Low", "fresh_primary_data": True,
            "fundamental_packet_hash": "packet_hash_test", "fundamental_thesis_id": "thesis_run_test_TEST",
            "fundamental_thesis_hash": "thesis_hash_TEST", "fundamental_gate_status": "pass",
            "execution_eligible": True, "atr_14_pct": 4.0, "rationale": ["Support reclaimed."],
        }

    def plan(self, row: dict) -> dict:
        return trader_trade_plan.build_trade_plan("yankos", row, self.catalog["support_bounce_swing"],
                                                  self.config["paper_sizing_policy"], "run_test")

    def gate(self, row: dict) -> tuple[list, list]:
        return koulis_risk_gate.candidate_rows({"results": [row]}, "yankos", 7.0, 250.0, expected_run_id="run_test",
                                              today="2026-12-21", calendar={})

    def test_a_known_atr_plans_as_before(self) -> None:
        plan = self.plan(self.row)
        self.assertIs(plan["atr_known"], True)
        self.assertAlmostEqual(plan["stop_loss_pct"], 0.044)
        candidates, blocked = self.gate({**self.row, "paper_trade_plan": plan})
        self.assertEqual((len(candidates), blocked), (1, []))

    def test_an_unknown_atr_is_never_zero_and_sends_no_order(self) -> None:
        for missing in (None, "", "n/a", 0, -1.0, float("nan")):
            row = {**self.row, "atr_14_pct": missing}
            plan = self.plan(row)
            self.assertIs(plan["atr_known"], False, missing)
            # merged with the Periklis branch (E4; code review 2683a59, item 2): no plan stop on an unknown ATR - the
            # monitors fall back to the session's own stop - and Koulis's block below sends no order on it
            self.assertIsNone(plan["stop_loss_pct"])
            self.assertEqual(plan["limits_basis"], "unknown_atr_session_default")
            candidates, blocked = self.gate({**row, "paper_trade_plan": plan})
            self.assertEqual(candidates, [])
            self.assertEqual(blocked[0]["block_reason"], "trade_plan_atr_unknown")

    def test_a_plan_from_before_the_field_is_judged_as_before(self) -> None:
        plan = self.plan(self.row)
        plan.pop("atr_known")
        candidates, _ = self.gate({**self.row, "paper_trade_plan": plan})
        self.assertEqual(len(candidates), 1)

    def test_gap_continuation_short_is_shadow_only_from_p2(self) -> None:
        self.assertIn("gap_continuation:short", strategy_tiers.shadow_only())
        self.assertEqual(strategy_tiers.tier("gap_continuation", "short", {}, strategy_tiers.shadow_only()),
                         "shadow_only")

    def test_unknown_filing_freshness_is_named_unknown_in_the_rationale(self) -> None:
        playbook = next(p for p in self.config["playbooks"] if p["name"] == "support_bounce_swing")
        base = {"ticker": "TEST", "instrument_type": "common", "risk_level": "Low", "atr_14_pct": 3.0}
        unknown = yankos_strategy_agent.support_bounce_swing(playbook, base)
        stale = yankos_strategy_agent.support_bounce_swing(playbook, {**base, "fresh_primary_data": False})
        self.assertIn("Filing freshness unknown: scored like missing, never fresh.", unknown["rationale"])
        self.assertIn("Fresh filing support is missing.", stale["rationale"])
        self.assertIsNone(unknown["fresh_primary_data"])
        self.assertEqual(unknown["long_signal_score"], stale["long_signal_score"])

    def test_the_sizing_policy_says_it_is_not_read(self) -> None:
        self.assertIn("reads none of this", self.config["paper_sizing_policy"]["_why"])
        trader_trade_plan.validate_policy(self.config["paper_sizing_policy"])


if __name__ == "__main__":
    unittest.main()
