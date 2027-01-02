from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import alpaca_paper_trader
import koulis_risk_gate
import miltos_entry_stalker
import trader_trade_plan
from thymios_order_intent import build_validation_report, intents_for_agent, validate_intent_payload


def signal(agent: str, ticker: str, direction: str, score: float, playbook: str = "swing") -> dict:
    return {
        "agent_name": agent,
        "ticker": ticker,
        "company": ticker,
        "trade_direction": direction,
        "playbook_name": playbook,
        "signal_score": score,
        "signal_verdict": "candidate",
        "instrument_type": "common",
        "risk_level": "Low",
        "fresh_primary_data": True,
        "fundamental_packet_hash": "packet_hash_test",
        "fundamental_thesis_id": f"thesis_run_test_{ticker}",
        "fundamental_thesis_hash": f"thesis_hash_{ticker}",
        "fundamental_gate_status": "pass",
        "execution_eligible": True,
    }


def strategy(agent: str, rows: list[dict]) -> dict:
    return {"run_id": "run_test", "run_timestamp": "2026-08-25T10:00:00Z", "agent_name": agent, "results": rows}


def clean_preflight() -> dict:
    return {"block_trader_run": False, "snapshot_before": {"positions": [], "open_orders": []}}


class KoulisRiskGateTests(unittest.TestCase):
    def build(self, yankos_rows: list[dict], periklis_rows: list[dict], preflight: dict | None = None) -> dict:
        return koulis_risk_gate.build_gate(
            [("yankos", strategy("yankos", yankos_rows)), ("periklis", strategy("periklis", periklis_rows))],
            preflight or clean_preflight(),
            run_id="run_test",
            min_score=7.0,
            max_total_orders=3,
            notional_per_trade=250.0,
            max_total_notional=750.0,
            max_short_orders=1,
        )

    def test_opposing_agent_directions_block_symbol(self) -> None:
        payload = self.build([signal("yankos", "ABC", "long", 8.0)], [signal("periklis", "ABC", "short", 8.5)])
        self.assertEqual(payload["approved_count"], 0)
        self.assertEqual({item["block_reason"] for item in payload["blocked_intents"]}, {"agent_direction_conflict"})

    def test_duplicate_same_direction_approves_only_best(self) -> None:
        payload = self.build([signal("yankos", "ABC", "long", 8.0)], [signal("periklis", "ABC", "long", 8.5)])
        self.assertEqual(payload["approved_count"], 1)
        self.assertEqual(payload["approved_intents"][0]["agent"], "periklis")
        self.assertIn("duplicate_symbol_proposal", {item["block_reason"] for item in payload["blocked_intents"]})
        validate_intent_payload(payload)

    def test_strategy_rank_spreads_slots_across_strategies_with_different_scales(self) -> None:
        # support_bounce scores up to 10.0 on many names; momentum never reaches 10 (first session, 2026-10-15)
        bounce = [signal("yankos", f"B{i}", "long", 10.0 - i * 0.1, "support_bounce_swing") for i in range(6)]
        momentum = [signal("periklis", f"M{i}", "long", 9.0 - i * 0.2, "momentum_12_1") for i in range(6)]
        rsi = [signal("yankos", f"R{i}", "long", 8.5 - i * 0.1, "rsi2_mean_reversion") for i in range(4)]
        payload = koulis_risk_gate.build_gate(
            [("yankos", strategy("yankos", bounce + rsi)), ("periklis", strategy("periklis", momentum))],
            clean_preflight(), run_id="run_test", min_score=7.0, max_total_orders=8, notional_per_trade=250.0,
            max_total_notional=2000.0, max_short_orders=2)
        playbooks = [item["playbook_name"] for item in payload["approved_intents"]]
        self.assertEqual(sorted(playbooks), sorted(["support_bounce_swing"] * 2 + ["momentum_12_1"] * 2
                                                   + ["rsi2_mean_reversion"] * 2))
        self.assertIn("B0", {item["ticker"] for item in payload["approved_intents"]})    # each strategy's best first
        self.assertIn("portfolio_strategy_limit", {item["block_reason"] for item in payload["blocked_intents"]})
        self.assertEqual(payload["portfolio_limits"]["selection"], "strategy_rank")
        validate_intent_payload(payload)

    def test_freshness_follows_the_periodic_report_and_falls_back_when_unknown(self) -> None:
        quiet = signal("yankos", "QUIET", "long", 8.0)          # no filing in 30 days, current 10-Q
        quiet.update(fresh_primary_data=False, fundamentals_fresh=True)
        old = signal("yankos", "OLD", "long", 8.0)              # filed something lately, but the 10-Q is stale
        old.update(fresh_primary_data=True, fundamentals_fresh=False)
        unknown = signal("yankos", "UNK", "long", 8.0)          # periodic age unknown: the old flag decides
        unknown.update(fresh_primary_data=False, fundamentals_fresh=None)
        payload = self.build([quiet, old, unknown], [])
        self.assertEqual([item["ticker"] for item in payload["approved_intents"]], ["QUIET"])
        reasons = {item["ticker"]: item["block_reason"] for item in payload["blocked_intents"]}
        self.assertEqual(reasons, {"OLD": "stale_primary_data", "UNK": "stale_primary_data"})

    def test_a_missing_risk_level_is_unknown_not_medium(self) -> None:
        # code review 2026-11-20: "or 'Medium'" let a row without a risk level through
        missing = signal("yankos", "MISS", "long", 8.0)
        del missing["risk_level"]
        lower = signal("yankos", "LOW", "long", 8.0)
        lower["risk_level"] = "medium"
        high = signal("yankos", "HIGH", "long", 8.0)
        high["risk_level"] = "High"
        payload = self.build([missing, lower, high], [])
        self.assertEqual([item["ticker"] for item in payload["approved_intents"]], ["LOW"])
        reasons = {item["ticker"]: item["block_reason"] for item in payload["blocked_intents"]}
        self.assertEqual(reasons, {"MISS": "unknown_risk_level", "HIGH": "high_risk"})

    def test_a_non_finite_notional_is_refused_by_koulis_and_thymios(self) -> None:
        nan = float("nan")
        _, blocked = koulis_risk_gate.candidate_rows(
            strategy("yankos", [signal("yankos", "ABC", "long", 8.0)]), "yankos", 7.0, nan, expected_run_id="run_test",
            today="2026-08-25")
        self.assertEqual(blocked[0]["block_reason"], "invalid_agent_notional")
        payload = self.build([signal("yankos", "ABC", "long", 8.0)], [])
        for bad in (nan, float("inf")):
            tampered = json.loads(json.dumps(payload))
            tampered["approved_intents"][0]["notional_usd"] = bad
            with self.assertRaisesRegex(Exception, "finite positive"):
                validate_intent_payload(tampered)

    def test_score_mode_keeps_the_old_raw_score_order(self) -> None:
        bounce = [signal("yankos", f"B{i}", "long", 10.0, "support_bounce_swing") for i in range(4)]
        momentum = [signal("periklis", "M0", "long", 9.0, "momentum_12_1")]
        payload = koulis_risk_gate.build_gate(
            [("yankos", strategy("yankos", bounce)), ("periklis", strategy("periklis", momentum))],
            clean_preflight(), run_id="run_test", min_score=7.0, max_total_orders=3, notional_per_trade=250.0,
            max_total_notional=750.0, max_short_orders=1, selection="score", max_per_strategy=0)
        self.assertEqual({item["playbook_name"] for item in payload["approved_intents"]}, {"support_bounce_swing"})

    def test_existing_exposure_blocks_matching_symbol(self) -> None:
        preflight = clean_preflight()
        preflight["snapshot_before"]["positions"] = [{"symbol": "ABC"}]
        payload = self.build([signal("yankos", "ABC", "long", 8.0)], [], preflight)
        self.assertEqual(payload["approved_count"], 0)
        self.assertIn("existing_account_exposure", {item["block_reason"] for item in payload["blocked_intents"]})

    def test_non_candidate_is_prefiltered_before_koulis(self) -> None:
        row = signal("yankos", "ABC", "long", 8.0)
        row.update(signal_verdict="watch", trade_direction="flat", execution_eligible=False, fundamental_gate_status="technical_review_only")
        payload = self.build([row], [])
        self.assertEqual(payload["approved_count"], 0)
        self.assertEqual(payload["blocked_count"], 0)
        self.assertEqual(payload["prefiltered_count"], 1)
        self.assertEqual(payload["prefiltered_observations"][0]["filter_reason"], "signal_not_candidate")
        self.assertEqual(payload["completion_status"], "completed_no_eligible_intents")

    def test_fundamental_downgrade_preserves_pre_gate_verdict_and_all_reasons(self) -> None:
        row = signal("yankos", "ABC", "long", 8.0)
        row.update(
            signal_verdict="watch",
            pre_gate_verdict="candidate",
            post_gate_verdict="watch",
            execution_eligible=False,
            fundamental_gate_status="technical_review_only",
            gate_decision_reasons=["fundamental_not_execution_ready", "priced_in_not_assessed"],
            fundamental_decision_blockers=["priced_in_not_assessed"],
            verdict_transition={"from": "candidate", "to": "watch", "changed": True},
        )
        payload = self.build([row], [])
        observation = payload["prefiltered_observations"][0]
        self.assertEqual(observation["pre_gate_verdict"], "candidate")
        self.assertEqual(observation["post_gate_verdict"], "watch")
        self.assertEqual(observation["filter_reason"], "fundamental_not_execution_ready")
        self.assertIn("priced_in_not_assessed", observation["filter_reasons"])

    def test_thymios_writes_valid_zero_intent_decision(self) -> None:
        payload = self.build([], [])
        report = build_validation_report(payload)
        self.assertEqual(report["schema"], "ecosystem.thymios_validation.v1")
        self.assertEqual(report["status"], "validated_no_intents")
        self.assertTrue(report["validated"])
        self.assertEqual(report["approved_intent_count"], 0)

    def test_miltos_noop_report_has_current_run_identity(self) -> None:
        report = miltos_entry_stalker.build_noop_report("run_test", "no_approved_intents")
        self.assertEqual(report["run_id"], "run_test")
        self.assertEqual(report["status"], "completed_noop")
        self.assertEqual(report["submitted"], [])
        self.assertIn("methodology_sha256", report["methodology"])
        self.assertIn("personality_sha256", report["personality"])

    def test_any_strategy_run_mismatch_blocks_whole_gate(self) -> None:
        bad = strategy("periklis", [signal("periklis", "XYZ", "long", 8.5)])
        bad["run_id"] = "run_other"
        payload = koulis_risk_gate.build_gate(
            [("yankos", strategy("yankos", [signal("yankos", "ABC", "long", 8.0)])), ("periklis", bad)],
            clean_preflight(),
            run_id="run_test",
            min_score=7.0,
            max_total_orders=3,
            notional_per_trade=250.0,
            max_total_notional=750.0,
            max_short_orders=1,
        )
        self.assertEqual(payload["gate_status"], "blocked")
        self.assertEqual(payload["approved_count"], 0)
        self.assertEqual(payload["gate_reason"], "strategy_run_id_mismatch")

    def test_trader_filters_to_validated_intents(self) -> None:
        rows = [signal("yankos", "ABC", "long", 8.0), signal("yankos", "XYZ", "long", 7.5)]
        for row in rows:  # Thymios refuses an order without a sound plan (RULES_REVIEW section 61)
            plan = {"run_id": "run_test", "agent": "yankos", "ticker": row["ticker"], "direction": "long",
                    "playbook_id": row["playbook_name"], "portfolio_status_required": "active",
                    "invalidators": ["support lost"], "exit_logic": ["same-day close"],
                    "holding_period_rule": "same_day_flat"}
            row["paper_trade_plan"] = {**plan, "trade_plan_sha256": trader_trade_plan.digest(plan),
                                       "execution_authority": False}
        payload = self.build(rows, [])
        approved = intents_for_agent(payload, "yankos")
        selected, skipped = alpaca_paper_trader.choose_trade_rows(
            strategy("yankos", [signal("yankos", "ABC", "long", 8.0), signal("yankos", "NOPE", "long", 9.0)]),
            max_orders=3,
            min_score=7.0,
            precheck_shortable=False,
            approved_intents=approved,
        )
        self.assertEqual([row["ticker"] for row in selected], ["ABC"])
        self.assertIn("not_approved_by_koulis_thymios", {item["reason"] for item in skipped})

    def test_submit_without_intent_file_fails_before_broker(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            strategy_path = Path(temp) / "strategy.json"
            strategy_path.write_text(json.dumps(strategy("yankos", [])), encoding="utf-8")
            args = SimpleNamespace(strategy=str(strategy_path), agent_name=None, submit=True, approved_intents=None)
            with self.assertRaises(SystemExit):
                alpaca_paper_trader.run(args)

    def test_low_level_submit_without_intent_id_fails_before_broker(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "approved_intent_id"):
            alpaca_paper_trader.submit_paper_order(
                "yankos",
                signal("yankos", "ABC", "long", 8.0),
                250.0,
            )


class KoulisRejectionBranchTests(unittest.TestCase):
    """Characterization tests of Koulis's rejection branches that had none (code review 2026-12-13, list A, A13;
    docs/agent_reviews/2026-12-12/koulis.md K10). They pin today's behaviour; koulis_risk_gate.py is not changed
    (release manifest, period P1). Known gaps are marked "known gap, list C, owner's decision"."""

    def gate(self, rows: list[dict], *, preflight: dict | None = None, notional_source: str = "default",
             max_total_orders: int = 5, max_total_notional: float = 10000.0, max_short_orders: int = 5) -> dict:
        return koulis_risk_gate.build_gate(
            [("yankos", strategy("yankos", rows)), ("periklis", strategy("periklis", []))],
            preflight or clean_preflight(), run_id="run_test", min_score=7.0, max_total_orders=max_total_orders,
            notional_per_trade=250.0, max_total_notional=max_total_notional, max_short_orders=max_short_orders,
            notional_source=notional_source)

    def reasons(self, payload: dict) -> dict[str, str]:
        return {item["ticker"]: item["block_reason"] for item in payload["blocked_intents"]}

    def plan(self, row: dict, **change) -> dict:
        return {"run_id": "run_test", "agent": "yankos", "ticker": row["ticker"], "direction": row["trade_direction"],
                "playbook_id": row["playbook_name"], "execution_authority": False,
                "portfolio_status_required": "active", "suggested_notional_usd": 250.0, **change}

    def test_non_common_instrument(self) -> None:
        row = {**signal("yankos", "WRNT", "long", 8.0), "instrument_type": "warrant"}
        self.assertEqual(self.reasons(self.gate([row]))["WRNT"], "non_common_instrument")
        row = signal("yankos", "MISS", "long", 8.0)
        del row["instrument_type"]  # a missing instrument type reads as common
        self.assertEqual(self.gate([row])["approved_count"], 1)

    def test_invalid_trade_identity(self) -> None:
        rows = [signal("yankos", "FLAT", "flat", 8.0), signal("yankos", "NOPB", "long", 8.0, playbook="")]
        payload = self.gate(rows)
        self.assertEqual(self.reasons(payload), {"FLAT": "invalid_trade_identity", "NOPB": "invalid_trade_identity"})
        self.assertEqual(payload["approved_count"], 0)

    def test_score_below_threshold(self) -> None:
        payload = self.gate([signal("yankos", "LOW", "long", 6.99), signal("yankos", "EDGE", "long", 7.0)])
        self.assertEqual(self.reasons(payload), {"LOW": "score_below_threshold"})
        self.assertEqual([item["ticker"] for item in payload["approved_intents"]], ["EDGE"])

    def test_a_missing_or_invalid_score_is_unknown_and_never_approved(self) -> None:
        # K2 (owner 2026-12-22): NaN < 7.0 is False, so a NaN score used to be approved; a missing one read as 0.0
        for bad in (None, "", "abc", float("nan"), float("inf"), float("-inf"), "nan", "inf"):
            with self.subTest(score=bad):
                payload = self.gate([signal("yankos", "BADS", "long", bad), signal("yankos", "GOOD", "long", 8.0)])
                self.assertEqual([item["ticker"] for item in payload["approved_intents"]], ["GOOD"])
                blocked = payload["blocked_intents"][0]
                self.assertEqual((blocked["block_reason"], blocked["signal_score"]), ("unknown_signal_score", None))
                self.assertEqual(payload["approved_intents"][0]["strategy_rank_pct"], 0.5)  # ranked without the bad one
        row = signal("yankos", "NOSC", "long", 8.0)
        del row["signal_score"]
        self.assertEqual(self.reasons(self.gate([row])), {"NOSC": "unknown_signal_score"})

    def test_an_unknown_score_of_a_filtered_observation_is_recorded_as_unknown(self) -> None:
        row = {**signal("yankos", "OBSV", "long", float("nan")), "signal_verdict": "watch"}
        self.assertIsNone(self.gate([row])["prefiltered_observations"][0]["signal_score"])

    def test_a_nan_or_infinite_limit_stops_the_gate(self) -> None:
        rows = [("yankos", strategy("yankos", [signal("yankos", "ABC", "long", 8.0)]))]
        good = {"min_score": 7.0, "notional_per_trade": 250.0, "max_total_notional": 1000.0}
        for name in good:
            for bad in (float("nan"), float("inf"), float("-inf")):
                with self.subTest(limit=name, value=bad), self.assertRaisesRegex(ValueError, name):
                    koulis_risk_gate.build_gate(rows, clean_preflight(), run_id="run_test", max_total_orders=5,
                                                max_short_orders=5, **{**good, name: bad})

    def test_an_infinite_value_of_a_held_position_is_unknown(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            preflight = {**clean_preflight(), "kept_positions": [{"symbol": "HELD", "side": "long", "market_value": bad}]}
            payload = self.gate([signal("yankos", "ABC", "long", 8.0)], preflight=preflight)
            self.assertEqual((payload["gate_reason"], payload["approved_count"], payload["held_multi_day_notional"]),
                             ("held_position_value_unknown", 0, None))

    def test_missing_agent_trade_plan(self) -> None:
        payload = self.gate([signal("yankos", "NOPL", "long", 8.0)], notional_source="agent_suggestion")
        self.assertEqual(self.reasons(payload)["NOPL"], "missing_agent_trade_plan")
        self.assertEqual(self.gate([signal("yankos", "NOPL", "long", 8.0)])["approved_count"], 1)  # default: no plan

    def test_trade_plan_identity_mismatch_on_any_source(self) -> None:
        for field, value in (("run_id", "other_run"), ("agent", "periklis"), ("ticker", "OTHR"),
                             ("direction", "short"), ("playbook_id", "other")):
            row = signal("yankos", "IDNT", "long", 8.0)
            row["paper_trade_plan"] = self.plan(row, **{field: value})
            self.assertEqual(self.reasons(self.gate([row]))["IDNT"], "trade_plan_identity_mismatch", field)

    def test_trade_plan_authority_violation(self) -> None:
        for authority in (True, None, "false"):
            row = signal("yankos", "AUTH", "long", 8.0)
            row["paper_trade_plan"] = self.plan(row, execution_authority=authority)
            self.assertEqual(self.reasons(self.gate([row]))["AUTH"], "trade_plan_authority_violation")
        row = signal("yankos", "RSCH", "long", 8.0)
        row["paper_trade_plan"] = self.plan(row, portfolio_status_required="research")
        self.assertEqual(self.reasons(self.gate([row]))["RSCH"], "trade_plan_not_active_specialization")

    def test_portfolio_short_limit(self) -> None:
        rows = [signal("yankos", "SHA", "short", 9.0, playbook="pb_a"), signal("yankos", "SHB", "short", 8.0,
                                                                               playbook="pb_b")]
        payload = self.gate(rows, max_short_orders=1)
        self.assertEqual(payload["approved_count"], 1)
        self.assertEqual(list(self.reasons(payload).values()), ["portfolio_short_limit"])
        # a short the preflight kept open (held on its horizon) counts toward the limit in the "count" mode
        held = {**clean_preflight(), "kept_positions": [{"symbol": "OLD", "side": "short", "market_value": -250.0}]}
        payload = self.gate(rows[:1], preflight=held, max_short_orders=1)
        self.assertEqual(self.reasons(payload)["SHA"], "portfolio_short_limit")

    def test_portfolio_notional_limit_and_its_tolerance(self) -> None:
        rows = [signal("yankos", "NA", "long", 9.0, playbook="pb_a"), signal("yankos", "NB", "long", 8.0,
                                                                             playbook="pb_b")]
        payload = self.gate(rows, max_total_notional=499.99)
        self.assertEqual(list(self.reasons(payload).values()), ["portfolio_notional_limit"])
        self.assertEqual(self.gate(rows, max_total_notional=500.0)["approved_count"], 2)  # exactly at the limit

    def test_alpaca_preflight_blocked_empties_the_gate(self) -> None:
        payload = self.gate([signal("yankos", "PRE", "long", 8.0)],
                            preflight={**clean_preflight(), "block_trader_run": True})
        self.assertEqual((payload["gate_status"], payload["gate_reason"], payload["approved_count"],
                          payload["completion_status"]), ("blocked", "alpaca_preflight_blocked", 0, "blocked"))


class StrategyOrderCapTests(unittest.TestCase):
    """Owner 2026-12-11 (RULES_REVIEW section 35): at most 2 new early_accumulation_swing orders a session from P2,
    even with the order limits at "none"; no other strategy is capped."""

    def gate(self, rows: list[dict], *, caps: dict | None, max_per_strategy: int = 0) -> dict:
        return koulis_risk_gate.build_gate(
            [("yankos", strategy("yankos", [])), ("periklis", strategy("periklis", rows))],
            clean_preflight(), run_id="run_test", min_score=7.0,
            max_total_orders=koulis_risk_gate.NO_LIMIT_ORDERS, notional_per_trade=250.0,
            max_total_notional=koulis_risk_gate.NO_LIMIT_NOTIONAL, max_short_orders=koulis_risk_gate.NO_LIMIT_ORDERS,
            max_per_strategy=max_per_strategy, strategy_caps=caps)

    @staticmethod
    def rows() -> list[dict]:
        early = [signal("periklis", f"E{i}", "long", 9.0 - 0.2 * i, "early_accumulation_swing") for i in range(4)]
        pre = [signal("periklis", f"P{i}", "long", 9.0 - 0.2 * i, "pre_run_breakout_confirmation") for i in range(4)]
        return early + pre

    def test_strategy_order_cap_keeps_the_two_best_early_accumulation_with_no_global_limit(self) -> None:
        payload = self.gate(self.rows(), caps={"early_accumulation_swing": 2})
        approved = {item["ticker"] for item in payload["approved_intents"]}
        self.assertEqual({t for t in approved if t.startswith("E")}, {"E0", "E1"})
        self.assertEqual({t for t in approved if t.startswith("P")}, {"P0", "P1", "P2", "P3"})
        reasons = {item["ticker"]: item["block_reason"] for item in payload["blocked_intents"]}
        self.assertEqual(reasons, {"E2": "portfolio_strategy_limit", "E3": "portfolio_strategy_limit"})
        self.assertEqual(payload["portfolio_limits"]["strategy_order_caps"], {"early_accumulation_swing": 2})
        validate_intent_payload(payload)

    def test_without_caps_nothing_changes(self) -> None:
        payload = self.gate(self.rows(), caps=None)
        self.assertEqual(payload["approved_count"], 8)
        self.assertEqual(payload["portfolio_limits"]["strategy_order_caps"], {})

    def test_a_strategy_without_a_cap_or_with_an_unknown_name_is_not_capped(self) -> None:
        rows = [signal("periklis", f"U{i}", "long", 9.0 - 0.2 * i, "some_unknown_playbook") for i in range(4)]
        rows += [signal("periklis", f"E{i}", "long", 9.0 - 0.2 * i, "early_accumulation_swing") for i in range(3)]
        payload = self.gate(rows, caps={"early_accumulation_swing": 2, "not_a_strategy_today": 1})
        approved = {item["ticker"] for item in payload["approved_intents"]}
        self.assertEqual({t for t in approved if t.startswith("U")}, {"U0", "U1", "U2", "U3"})
        self.assertEqual({t for t in approved if t.startswith("E")}, {"E0", "E1"})

    def test_the_cap_counts_both_traders_together(self) -> None:
        # code review 2026-12-11, owner's yes: "at most 2 a session" is for the strategy, and both traders have it
        yankos = [signal("yankos", f"Y{i}", "long", 9.1 - 0.2 * i, "early_accumulation_swing") for i in range(2)]
        periklis = [signal("periklis", f"E{i}", "long", 9.0 - 0.2 * i, "early_accumulation_swing") for i in range(2)]
        payload = koulis_risk_gate.build_gate(
            [("yankos", strategy("yankos", yankos)), ("periklis", strategy("periklis", periklis))],
            clean_preflight(), run_id="run_test", min_score=7.0,
            max_total_orders=koulis_risk_gate.NO_LIMIT_ORDERS, notional_per_trade=250.0,
            max_total_notional=koulis_risk_gate.NO_LIMIT_NOTIONAL, max_short_orders=koulis_risk_gate.NO_LIMIT_ORDERS,
            max_per_strategy=0, strategy_caps={"early_accumulation_swing": 2})
        self.assertEqual(payload["approved_count"], 2)
        self.assertEqual({item["block_reason"] for item in payload["blocked_intents"]}, {"portfolio_strategy_limit"})

    def test_an_invalid_cap_blocks_its_strategy_and_is_listed(self) -> None:
        payload = koulis_risk_gate.build_gate(
            [("yankos", strategy("yankos", [])), ("periklis", strategy("periklis", self.rows()))],
            clean_preflight(), run_id="run_test", min_score=7.0,
            max_total_orders=koulis_risk_gate.NO_LIMIT_ORDERS, notional_per_trade=250.0,
            max_total_notional=koulis_risk_gate.NO_LIMIT_NOTIONAL, max_short_orders=koulis_risk_gate.NO_LIMIT_ORDERS,
            max_per_strategy=0, strategy_caps={"early_accumulation_swing": 0},
            strategy_caps_invalid={"early_accumulation_swing": "'2'"})
        approved = {item["ticker"] for item in payload["approved_intents"]}
        self.assertFalse({t for t in approved if t.startswith("E")})
        self.assertEqual(len(approved), 4)
        self.assertEqual(payload["portfolio_limits"]["strategy_order_caps_invalid"], {"early_accumulation_swing": "'2'"})
        validate_intent_payload(payload)

    def test_strategy_order_cap_and_global_limit_the_stricter_wins(self) -> None:
        payload = self.gate(self.rows(), caps={"early_accumulation_swing": 2}, max_per_strategy=1)
        approved = [item["ticker"] for item in payload["approved_intents"]]
        self.assertEqual(sorted(approved), ["E0", "P0"])

    def test_strategy_order_caps_reader(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "scanner_config.json"
            config.write_text(json.dumps({"paper_session": {"strategy_order_caps": {
                "a": 2, "b": 0, "c": -1, "d": True, "e": "2", "f": 1.5}}}), encoding="utf-8")
            # code review 2026-12-11, owner's yes: a cap present but not a positive whole number blocks its strategy
            # (cap 0) and is listed, never silently ignored
            self.assertEqual(koulis_risk_gate.strategy_order_caps(config),
                             {"a": 2, "b": 0, "c": 0, "d": 0, "e": 0, "f": 0})
            self.assertEqual(koulis_risk_gate.invalid_strategy_order_caps(config),
                             {"b": "0", "c": "-1", "d": "True", "e": "'2'", "f": "1.5"})
            config.write_text(json.dumps({"paper_session": {}}), encoding="utf-8")
            self.assertEqual(koulis_risk_gate.strategy_order_caps(config), {})
            config.write_text("{not json", encoding="utf-8")
            self.assertEqual(koulis_risk_gate.strategy_order_caps(config), {})
            self.assertEqual(koulis_risk_gate.strategy_order_caps(Path(tmp) / "missing.json"), {})

    def test_scanner_config_caps_early_accumulation_at_two(self) -> None:
        self.assertEqual(koulis_risk_gate.strategy_order_caps(), {"early_accumulation_swing": 2})
