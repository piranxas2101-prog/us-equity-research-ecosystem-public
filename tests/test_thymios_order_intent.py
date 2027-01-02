"""Characterization tests for Thymios's intent contract (code review 2026-12-13, list A, A14).

They describe what ``thymios_order_intent.validate_intent_payload`` does today, branch by branch
(docs/agent_reviews/2026-12-12/thymios.md, "Tests που λείπουν" A1-A22 and C32-C34). Nothing here changes the
validator, which is a release-manifest file inside period P1. Where today's behaviour is a known gap (F6,
F9, F10, F11, F13 of that report; F4 fixed 2026-12-22, F1 and F2 2026-12-28), the test pins today's behaviour and says so ("known gap, list C, owner's decision"),
so a later fix has to change the test on purpose. Pure unit tests: nothing talks to Alpaca or reads ``.env``.
"""
from __future__ import annotations

import copy
from datetime import date
import json
import math
import tempfile
import unittest
from pathlib import Path

import agent_methodology
import agent_personality
import alpaca_paper_trader
import koulis_risk_gate
import playbook_framework
import trader_trade_plan
from thymios_order_intent import (
    SCHEMA,
    IntentValidationError,
    build_validation_report,
    canonical_digest,
    intents_for_agent,
    load_approved_intents,
    stable_intent_id,
    validate_intent_payload,
)

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 14)
RUN = "run_test"
PLAYBOOK = "support_bounce_swing"
KNOWN_GAP = "known gap, list C, owner's decision"


def reseal(plan: dict) -> dict:
    """The plan's hash recomputed after a deliberate edit, so a later branch than the hash check is reached."""
    basis = {k: v for k, v in plan.items() if k not in {"trade_plan_sha256", "execution_authority"}}
    plan["trade_plan_sha256"] = trader_trade_plan.digest(basis)
    return plan


class ThymiosContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = playbook_framework.load_catalog(ROOT / "playbook_catalog_v2.json")
        cls.policy = json.loads((ROOT / "yankos_playbooks.json").read_text(encoding="utf-8"))["paper_sizing_policy"]

    def row(self, **change) -> dict:
        return {"agent_name": "yankos", "ticker": "TEST", "trade_direction": "long", "playbook_name": PLAYBOOK,
                "signal_score": 8.2, "signal_verdict": "candidate", "confidence": "High", "instrument_type": "common",
                "risk_level": "Low", "fresh_primary_data": True, "atr_14_pct": 4.0,
                "rationale": ["Support reclaimed."], **change}

    def plan(self, **change) -> dict:
        row = self.row(**change)
        playbook = playbook_framework.catalog_by_id(self.catalog)[row["playbook_name"]]
        return trader_trade_plan.build_trade_plan("yankos", row, playbook, self.policy, RUN)

    def intent(self, source: str = "default", *, agent: str = "yankos", ticker: str = "TEST",
               direction: str = "long", playbook: str = PLAYBOOK, plan: dict | None = None) -> dict:
        plan = plan if plan is not None else self.plan(ticker=ticker, trade_direction=direction)
        notional = plan["suggested_notional_usd"] if source == "agent_suggestion" else 250.0
        return {"agent": agent, "ticker": ticker, "trade_direction": direction, "playbook_name": playbook,
                "intent_id": stable_intent_id(RUN, agent, ticker, direction, playbook), "status": "approved",
                "execution_eligible": True, "fundamental_gate_status": "pass",
                "fundamental_packet_hash": "p" * 64, "fundamental_thesis_id": f"thesis_{RUN}_{ticker}",
                "fundamental_thesis_hash": "t" * 64, "notional_usd": notional, "notional_source": source,
                "trade_plan": plan}

    def payload(self, *intents: dict, source: str = "default") -> dict:
        return {"schema": SCHEMA, "run_id": RUN, "gate_status": "approved",
                "methodology": agent_methodology.methodology_identity("koulis"),
                "personality": agent_personality.personality_identity("koulis"),
                "session_date": TODAY.isoformat(),
                "approved_intents": list(intents) if intents else [self.intent(source)],
                "portfolio_limits": {"max_total_orders": 10, "max_total_notional_usd": 10000.0}}

    def passes(self, payload: dict) -> None:
        validate_intent_payload(payload, today=TODAY)

    def rejects(self, payload: dict, message: str) -> None:
        with self.assertRaisesRegex(IntentValidationError, message):
            validate_intent_payload(payload, today=TODAY)

    def first(self, payload: dict) -> dict:
        return payload["approved_intents"][0]

    # --- the fixtures themselves are valid -------------------------------------------------------------------
    def test_valid_payloads_pass_for_both_notional_sources(self) -> None:
        self.passes(self.payload())
        self.passes(self.payload(source="agent_suggestion"))
        self.passes(self.payload(*[]))  # a payload with its default single intent
        empty = self.payload()
        empty["approved_intents"] = []
        self.passes(empty)  # zero intents is a valid run

    # --- A1-A6: the payload header ---------------------------------------------------------------------------
    def test_a1_wrong_schema(self) -> None:
        for schema in ("ecosystem.approved_order_intents.v0", None, ""):
            p = self.payload()
            p["schema"] = schema
            self.rejects(p, "Unsupported intent schema")

    def test_a2_missing_or_blank_run_id(self) -> None:
        for run_id in (None, "", "   "):
            p = self.payload()
            p["run_id"] = run_id
            self.rejects(p, "has no run_id")

    def test_a3_gate_not_approved(self) -> None:
        for status in ("blocked", None, ""):
            p = self.payload()
            p["gate_status"] = status
            self.rejects(p, "Koulis gate status is not approved")

    def test_a3_gate_status_is_case_sensitive(self) -> None:
        p = self.payload()
        p["gate_status"] = "Approved"
        self.rejects(p, "Koulis gate status is not approved")

    def test_a4_koulis_methodology_missing_or_stale(self) -> None:
        p = self.payload()
        del p["methodology"]
        self.rejects(p, "methodology identity is missing or stale")
        p = self.payload()
        p["methodology"] = {**p["methodology"], "methodology_sha256": "0" * 64}
        self.rejects(p, "methodology identity is missing or stale")
        p = self.payload()
        p["methodology"] = {**p["methodology"], "methodology_id": "koulis_old"}
        self.rejects(p, "methodology identity is missing or stale")

    def test_a5_koulis_personality_missing_or_stale(self) -> None:
        p = self.payload()
        del p["personality"]
        self.rejects(p, "personality identity is missing or stale")
        p = self.payload()
        p["personality"] = {**p["personality"], "personality_sha256": "0" * 64}
        self.rejects(p, "personality identity is missing or stale")

    def test_a6_session_date_not_today(self) -> None:
        for day in ("2026-12-13", "", None, "2026-12-15"):
            p = self.payload()
            p["session_date"] = day
            self.rejects(p, "not valid for this session")

    # --- A7-A15: each intent ---------------------------------------------------------------------------------
    def test_a7_an_intent_that_is_not_an_object(self) -> None:
        for item in ("TEST", None, ["TEST"]):
            p = self.payload()
            p["approved_intents"] = [item]
            self.rejects(p, "must be an object")

    def test_a8_agent_not_allowed(self) -> None:
        for agent in ("sokratis", "", None, "koulis"):
            p = self.payload()
            self.first(p)["agent"] = agent
            self.rejects(p, "agent is not allowed")

    def test_a8_agent_is_lowercased(self) -> None:
        p = self.payload()
        self.first(p)["agent"] = "YANKOS"
        self.passes(p)

    def test_a9_invalid_ticker(self) -> None:
        for ticker in ("", None, "AB$", "...", "A B", "---"):
            p = self.payload()
            self.first(p)["ticker"] = ticker
            self.rejects(p, "Invalid ticker")

    def test_a9_dots_and_dashes_are_allowed(self) -> None:
        for ticker in ("BRK.B", "BF-B"):
            p = self.payload(self.intent(ticker=ticker))
            self.passes(p)

    def test_a10_invalid_direction(self) -> None:
        for direction in ("flat", "", None, "buy"):
            p = self.payload()
            self.first(p)["trade_direction"] = direction
            self.rejects(p, "Invalid trade direction")

    def test_a11_missing_playbook(self) -> None:
        for playbook in ("", None, "  "):
            p = self.payload()
            self.first(p)["playbook_name"] = playbook
            self.rejects(p, "Missing playbook")

    def test_a12_status_not_approved(self) -> None:
        for status in ("blocked", "", None, "pending"):
            p = self.payload()
            self.first(p)["status"] = status
            self.rejects(p, "is not approved")

    def test_a13_fundamental_gate(self) -> None:
        for eligible in ("true", 1, False, None):  # only the boolean True counts
            p = self.payload()
            self.first(p)["execution_eligible"] = eligible
            self.rejects(p, "Fundamental execution gate is not passed")
        for status in ("fail", "", None, "PASS"):
            p = self.payload()
            self.first(p)["fundamental_gate_status"] = status
            self.rejects(p, "Fundamental execution gate is not passed")

    def test_a14_fundamental_identity_incomplete(self) -> None:
        for field in ("fundamental_packet_hash", "fundamental_thesis_id", "fundamental_thesis_hash"):
            for value in (None, "", "  "):
                p = self.payload()
                self.first(p)[field] = value
                self.rejects(p, "Fundamental thesis identity is incomplete")

    def test_a15_notional(self) -> None:
        for value in (None, "abc", [250]):
            p = self.payload()
            self.first(p)["notional_usd"] = value
            self.rejects(p, "Invalid notional")
        for value in (0, -1, -250.0, float("nan"), float("inf")):
            p = self.payload()
            self.first(p)["notional_usd"] = value
            self.rejects(p, "finite positive amount")

    def test_a15_a_boolean_notional_passes_as_1_dollar(self) -> None:
        # known gap, list C, owner's decision (report table: "απόρριψη του bool"): float(True) == 1.0
        p = self.payload()
        self.first(p)["notional_usd"] = True
        self.passes(p)

    # --- A16-A20: identity, duplicates, portfolio limits -----------------------------------------------------
    def test_a16_intent_id_mismatch(self) -> None:
        p = self.payload()
        self.first(p)["intent_id"] = stable_intent_id(RUN, "yankos", "TEST", "long", "other_playbook")
        self.rejects(p, "Intent id mismatch")
        p = self.payload()
        self.first(p)["intent_id"] = ""
        self.rejects(p, "Intent id mismatch")

    def test_a17_one_ticker_per_day_across_traders(self) -> None:
        p = self.payload(self.intent(), self.intent(agent="periklis"))
        self.rejects(p, "More than one approved order exists for ticker TEST")

    def test_a18_duplicate_intent_id(self) -> None:
        p = self.payload(self.intent(), self.intent())
        self.rejects(p, "Duplicate intent id")

    def test_a19_order_limit(self) -> None:
        p = self.payload(self.intent(), self.intent(ticker="OTHR"))
        p["portfolio_limits"]["max_total_orders"] = 1
        self.rejects(p, "exceed the portfolio order limit")
        p = self.payload()
        del p["portfolio_limits"]  # missing limits read as 0: any intent is refused
        self.rejects(p, "exceed the portfolio order limit")
        p["approved_intents"] = []
        self.passes(p)  # ... but zero intents still pass
        p = self.payload()
        p["portfolio_limits"]["max_total_orders"] = -1
        self.rejects(p, "exceed the portfolio order limit")

    def test_a20_notional_limit_and_its_tolerance(self) -> None:
        p = self.payload(self.intent(), self.intent(ticker="OTHR"))
        p["portfolio_limits"]["max_total_notional_usd"] = 500.0
        self.passes(copy.deepcopy(p))  # exactly at the limit
        p["portfolio_limits"]["max_total_notional_usd"] = 499.99
        self.rejects(p, "exceed the portfolio notional limit")
        p["portfolio_limits"]["max_total_notional_usd"] = -1
        self.rejects(p, "exceed the portfolio notional limit")

    def test_a20_an_invalid_portfolio_limit_is_refused(self) -> None:
        # F4 (owner 2026-12-22): "total > NaN" is False, so a NaN or infinite limit used to cap nothing
        for name, message in (("max_total_notional_usd", "notional limit is not a valid number"),
                              ("max_total_orders", "order limit is not a valid number")):
            for limit in (float("nan"), float("inf"), float("-inf"), "nan", "inf", "x", [1]):
                with self.subTest(limit=name, value=limit):
                    p = self.payload(self.intent(), self.intent(ticker="OTHR"))
                    p["portfolio_limits"][name] = limit
                    self.rejects(p, message)
                    self.assertEqual(build_validation_report(p, today=TODAY)["status"], "validation_failed")

    def test_a20_a_missing_limit_allows_no_intent(self) -> None:
        for name in ("max_total_notional_usd", "max_total_orders"):
            p = self.payload()
            del p["portfolio_limits"][name]
            self.rejects(p, "exceed the portfolio")

    # --- A21: the frozen trade plan, agent_suggestion only ---------------------------------------------------
    def test_a21_trade_plan_missing_or_claiming_authority(self) -> None:
        for plan in (None, "plan", []):
            p = self.payload(source="agent_suggestion")
            self.first(p)["trade_plan"] = plan
            self.rejects(p, "has no frozen trade plan")
        for authority in (True, None, "false"):
            p = self.payload(source="agent_suggestion")
            self.first(p)["trade_plan"]["execution_authority"] = authority
            self.rejects(p, "improperly claims execution authority")

    def test_a21_trade_plan_identity(self) -> None:
        for field, value in (("run_id", "other_run"), ("agent", "periklis"), ("ticker", "OTHR"),
                             ("direction", "short"), ("playbook_id", "other_playbook")):
            p = self.payload(source="agent_suggestion")
            self.first(p)["trade_plan"][field] = value
            self.rejects(p, "Frozen trade-plan identity mismatch")

    def test_a21_plan_notional_must_match(self) -> None:
        p = self.payload(source="agent_suggestion")
        self.first(p)["notional_usd"] += 0.01
        self.rejects(p, "differs from the agent plan")
        for bad in (float("nan"), float("inf"), "x", None):  # a NaN difference is never above the tolerance
            p = self.payload(source="agent_suggestion")
            self.first(p)["trade_plan"]["suggested_notional_usd"] = bad
            reseal(self.first(p)["trade_plan"])
            self.rejects(p, "differs from the agent plan")

    def test_a21_tampered_plan(self) -> None:
        p = self.payload(source="agent_suggestion")
        self.first(p)["trade_plan"]["stop_loss_pct"] = 0.99
        self.rejects(p, "hash mismatch")

    def test_a21_invalidators_exit_logic_and_holding_rule(self) -> None:
        for field in ("invalidators", "exit_logic"):
            p = self.payload(source="agent_suggestion")
            plan = self.first(p)["trade_plan"]
            plan[field] = []
            reseal(plan)
            self.rejects(p, "lacks invalidators or exit logic")
        p = self.payload(source="agent_suggestion")
        plan = self.first(p)["trade_plan"]
        plan["holding_period_rule"] = "hold_forever"
        reseal(plan)
        self.rejects(p, "not same-day-flat")
        p = self.payload(source="agent_suggestion")
        plan = self.first(p)["trade_plan"]
        plan["holding_period_rule"] = "agent_horizon"
        plan["holding_horizon"] = {"sessions": "many"}
        reseal(plan)
        self.rejects(p, "holding horizon is missing or invalid")

    # --- A22: SHORT implementation gates, agent_suggestion only ----------------------------------------------
    def short_payload(self, resolution: dict | None) -> dict:
        plan = self.plan(ticker="SHRT", trade_direction="short")
        plan["unresolved_short_gates_at_signal"] = ["shortability", "borrow"]
        reseal(plan)
        item = self.intent("agent_suggestion", ticker="SHRT", direction="short", plan=plan)
        if resolution is not None:
            item["short_gate_resolution"] = resolution
        return self.payload(item)

    def test_a22_short_gates(self) -> None:
        resolved = {"shortability": "ok", "borrow": "easy"}
        self.passes(self.short_payload({"as_of": TODAY.isoformat(), "resolved": resolved}))
        self.rejects(self.short_payload(None), "SHORT gates are unresolved")
        self.rejects(self.short_payload({"as_of": "2026-12-13", "resolved": resolved}), "SHORT gates are unresolved")
        self.rejects(self.short_payload({"as_of": TODAY.isoformat(), "resolved": {"shortability": "ok"}}),
                     "SHORT gates are unresolved")

    def test_a22_a_long_with_open_gates_passes(self) -> None:
        plan = self.plan()
        plan["unresolved_short_gates_at_signal"] = ["shortability"]
        reseal(plan)
        self.passes(self.payload(self.intent("agent_suggestion", plan=plan)))

    # --- known gaps pinned as they are today (list C) --------------------------------------------------------
    def refused(self, payload: dict) -> list[str]:
        """The problems of the refused orders, after checking that the session itself still passes and that a refused
        intent never reaches the consumers' map (the trader and Miltos both read ``intents_for_agent``)."""
        report = build_validation_report(payload, today=TODAY)
        self.assertEqual((report["validated"], report["validation_error"]), (True, None))
        rows = report["trade_plan_check"]["refused"]
        tickers = {row["ticker"] for row in rows}
        sent = {key[0] for agent in ("yankos", "periklis") for key in intents_for_agent(payload, agent)}
        self.assertEqual(sent, {item["ticker"] for item in payload["approved_intents"]} - tickers)
        self.assertEqual({row["ticker"] for row in report["validated_intents"]}, sent)
        self.assertEqual((report["approved_intent_count"], report["refused_intent_count"]), (len(sent), len(tickers)))
        return [row["problem"] for row in rows]

    def test_f1_a_bad_plan_refuses_its_order_on_the_default_source(self) -> None:
        # F1 (owner 2026-12-28, RULES_REVIEW section 61): the live flow sends "default"
        self.assertEqual(self.refused(self.payload()), [])  # the fixed session amount need not match the plan's
        for change, problem in (({"execution_authority": True}, "improperly claims execution authority"),
                                ({"run_id": "other_run"}, "identity mismatch"),
                                ({"ticker": "OTHR"}, "identity mismatch"),
                                ({"stop_loss_pct": 0.99}, "hash mismatch")):
            p = self.payload()
            self.first(p)["trade_plan"].update(change)
            self.assertRegex("|".join(self.refused(p)), problem)
        for change, problem in (({"invalidators": []}, "lacks invalidators"), ({"exit_logic": []}, "lacks invalidators"),
                                ({"holding_period_rule": "hold_forever"}, "not same-day-flat"),
                                ({"holding_period_rule": "agent_horizon", "holding_horizon": {"sessions": "many"}},
                                 "holding horizon is missing or invalid")):
            p = self.payload()
            self.first(p)["trade_plan"].update(change)
            reseal(self.first(p)["trade_plan"])
            self.assertRegex("|".join(self.refused(p)), problem)

    def test_f2_open_short_gates_refuse_the_order_on_the_default_source(self) -> None:
        resolved = {"shortability": "ok", "borrow": "easy"}
        for resolution, count in ((None, 1), ({"as_of": "2026-12-13", "resolved": resolved}, 1),
                                  ({"as_of": TODAY.isoformat(), "resolved": resolved}, 0)):
            p = self.short_payload(resolution)
            self.first(p).update(notional_source="default", notional_usd=250.0)
            self.assertEqual(len(self.refused(p)), count)

    def test_f1_a_missing_or_unreadable_plan_stops_only_its_own_order(self) -> None:
        p = self.payload(self.intent(), self.intent(ticker="NOPL"), self.intent(ticker="LIST"), self.intent(ticker="GATE"))
        for item, plan in zip(p["approved_intents"][1:3], (None, ["not", "a", "plan"])):
            item["trade_plan"] = plan
        odd = p["approved_intents"][3]["trade_plan"]
        odd["unresolved_short_gates_at_signal"] = [{"unhashable": 1}]  # set() raises TypeError
        reseal(odd)
        self.assertEqual(self.refused(p), ["Intent has no frozen trade plan for NOPL.",
                                           "Intent has no frozen trade plan for LIST.",
                                           "Trade plan is unreadable (TypeError)."])
        report = build_validation_report(p, today=TODAY)
        self.assertEqual((report["status"], report["trade_plan_check"]["mode"], report["trade_plan_check"]["checked"]),
                         ("validated", "enforced", 4))

    def test_f1_every_order_refused_leaves_a_valid_session_without_orders(self) -> None:
        p = self.payload()
        self.first(p)["trade_plan"] = None
        self.assertEqual(len(self.refused(p)), 1)
        self.assertEqual(build_validation_report(p, today=TODAY)["status"], "validated_no_intents")

    def test_f1_what_the_plan_check_does_not_cover(self) -> None:
        blocked = self.payload()
        blocked.update(gate_status="blocked", approved_intents=[])
        self.assertEqual(build_validation_report(blocked, today=TODAY)["trade_plan_check"]["checked"], 0)
        # agent-sized intents (not the live flow) are refused by the validator itself, with the whole payload
        agent_sized = self.payload(source="agent_suggestion")
        self.assertEqual(build_validation_report(agent_sized, today=TODAY)["trade_plan_check"]["checked"], 0)
        self.assertEqual(len(intents_for_agent(agent_sized, "yankos")), 1)

    def test_f1_the_trader_and_miltos_never_get_a_refused_order(self) -> None:
        p = self.payload(self.intent(), self.intent(ticker="EVIL"))
        p["approved_intents"][1]["trade_plan"]["stop_loss_pct"] = 0.99
        rows = [{**self.row(ticker=t), "execution_eligible": True, "fundamental_gate_status": "pass",
                 "fundamental_thesis_hash": "t" * 64} for t in ("TEST", "EVIL")]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "intents.json"
            path.write_text(json.dumps(p), encoding="utf-8")
            loaded = load_approved_intents(path, today=TODAY)  # the check runs on the file as it is read
        selected, skipped = alpaca_paper_trader.choose_trade_rows(
            {"results": rows}, max_orders=5, min_score=7.0, precheck_shortable=False,
            approved_intents=intents_for_agent(loaded, "yankos"))
        self.assertEqual([row["ticker"] for row in selected], ["TEST"])
        self.assertEqual([(row["ticker"], row["reason"]) for row in skipped],
                         [("EVIL", "not_approved_by_koulis_thymios")])

    def test_f6_any_other_notional_source_gets_the_plan_check_too(self) -> None:
        # known gap, list C, owner's decision (F6): the source's name is still not checked against a list
        for source in ("Agent_Suggestion", "xyz", "user_setting"):
            p = self.payload(source="agent_suggestion")
            self.first(p)["notional_source"] = source
            self.first(p)["trade_plan"]["stop_loss_pct"] = 0.99
            self.assertRegex("|".join(self.refused(p)), "hash mismatch")

    def test_f9_the_validator_stamps_the_payload_it_checks(self) -> None:
        # known gap, list C, owner's decision (F9): it adds Thymios's identities to the payload
        p = self.payload()
        before = canonical_digest(p)
        self.passes(p)
        self.assertNotEqual(canonical_digest(p), before)
        self.assertEqual(p["validation_methodology"], agent_methodology.methodology_identity("thymios"))
        self.assertEqual(p["validation_personality"], agent_personality.personality_identity("thymios"))

    def test_f10_some_malformed_payloads_raise_other_errors(self) -> None:
        # known gap, list C, owner's decision (F10): fail-closed, but not as IntentValidationError
        p = self.payload()
        p["approved_intents"] = None
        with self.assertRaises(TypeError):
            validate_intent_payload(p, today=TODAY)
        with self.assertRaises(AttributeError):
            validate_intent_payload([], today=TODAY)  # type: ignore[arg-type]
        p = self.payload()
        p["approved_intents"] = None
        p["gate_status"] = "approved"
        with self.assertRaises(TypeError):  # ... and the report raises instead of writing validation_failed
            build_validation_report(p, today=TODAY)

    def test_f11_a_unicode_ticker_passes(self) -> None:
        # known gap, list C, owner's decision (F11): str.isalnum accepts any script, and there is no length cap
        for ticker in ("ΑΒΓ", "ABCDEFGHIJKLM"):
            self.passes(self.payload(self.intent(ticker=ticker)))

    # --- C32-C34: the report and the consumers ---------------------------------------------------------------
    def test_c32_validation_report(self) -> None:
        p = self.payload()
        report = build_validation_report(p, today=TODAY)
        self.assertEqual((report["status"], report["validated"], report["validation_error"]), ("validated", True, None))
        self.assertEqual(report["source_payload_sha256"], canonical_digest(p))
        self.assertTrue(all(report["checks"].values()))
        empty = self.payload()
        empty["approved_intents"] = []
        self.assertEqual(build_validation_report(empty, today=TODAY)["status"], "validated_no_intents")
        blocked = self.payload()
        blocked["gate_status"] = "blocked"
        report = build_validation_report(blocked, today=TODAY)
        self.assertEqual((report["status"], report["validation_error"]),
                         ("upstream_gate_blocked", "Koulis gate is not approved: blocked"))
        stale = self.payload()
        stale["session_date"] = "2026-12-13"
        report = build_validation_report(stale, today=TODAY)
        self.assertEqual(report["status"], "validation_failed")
        self.assertIn("not valid for this session", report["validation_error"])
        self.assertFalse(report["checks"]["session_date_valid"])

    def test_c32_capitalised_gate_reads_approved_but_fails(self) -> None:
        # known gap, list C, owner's decision (F13): the report lowercases, the validator does not
        p = self.payload()
        p["gate_status"] = "Approved"
        report = build_validation_report(p, today=TODAY)
        self.assertEqual((report["checks"]["koulis_gate_approved"], report["status"]), (True, "validation_failed"))

    def test_c33_intents_for_agent(self) -> None:
        capitals = self.plan()
        capitals["playbook_id"] = "Support_Bounce_Swing"  # the plan names the playbook exactly as its intent does
        others = {**self.plan(ticker="OTHR", trade_direction="short"), "agent": "periklis",
                  "unresolved_short_gates_at_signal": []}
        p = self.payload(self.intent(playbook="Support_Bounce_Swing", plan=reseal(capitals)),
                         self.intent(agent="periklis", ticker="OTHR", direction="short", plan=reseal(others)))
        yankos = intents_for_agent(p, "Yankos")
        self.assertEqual(list(yankos), [("TEST", "long", "support_bounce_swing")])
        self.assertEqual(list(intents_for_agent(p, "periklis")), [("OTHR", "short", PLAYBOOK)])
        self.assertEqual(intents_for_agent(p, "sokratis"), {})
        p = self.payload(self.intent())
        self.first(p)["ticker"] = " test "  # surrounding spaces are kept in the key: it would not match "TEST"
        self.assertEqual(list(intents_for_agent(p, "yankos")), [(" TEST ", "long", PLAYBOOK)])

    def test_c34_koulis_output_loads_into_the_consumers_map(self) -> None:
        row = {**self.row(), "fundamental_packet_hash": "p" * 64, "fundamental_thesis_id": f"thesis_{RUN}_TEST",
               "fundamental_thesis_hash": "t" * 64, "fundamental_gate_status": "pass", "execution_eligible": True}
        row["paper_trade_plan"] = self.plan()
        strategy = {"run_id": RUN, "agent_name": "yankos", "results": [row]}
        empty = {"run_id": RUN, "agent_name": "periklis", "results": []}
        preflight = {"block_trader_run": False, "snapshot_before": {"positions": [], "open_orders": []}}
        payload = koulis_risk_gate.build_gate(
            [("yankos", strategy), ("periklis", empty)], preflight, run_id=RUN, min_score=7.0,
            max_total_orders=10, notional_per_trade=250.0, max_total_notional=10000.0, max_short_orders=5,
            notional_source="default")
        self.assertEqual(payload["approved_count"], 1)
        validate_intent_payload(payload)  # Koulis dates the payload today (UTC), as the live flow does
        key = ("TEST", "long", PLAYBOOK)
        self.assertEqual(intents_for_agent(payload, "yankos")[key]["intent_id"],
                         stable_intent_id(RUN, "yankos", "TEST", "long", PLAYBOOK))
        self.assertTrue(math.isclose(intents_for_agent(payload, "yankos")[key]["notional_usd"], 250.0))


if __name__ == "__main__":
    unittest.main()
