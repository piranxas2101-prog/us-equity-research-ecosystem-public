"""The page of one stock in one screen (owner 2027-01-01): the agents' own words in Greek, unknown stays unknown."""
from __future__ import annotations

import copy
import unittest

from symbol_summary import list_row, summarize


def trader(verdict, direction="flat", playbook="gap_fade"):
    return {"signal_verdict": verdict, "trade_direction": direction, "playbook_name": playbook}


RECORD = {
    "babis": {"facts": {"revenue_ttm": 20137000960.0, "net_income_ttm": -4.0, "cash": 9.0, "debt": 0.0},
              "unknown_fields": ["atm_shelf_warrants_convertibles", "debt"]},
    "giannis": {"giannis_tier": "Core Watchlist", "score_final": 8.18, "risk_level": "Low", "fundamental_coverage": 100.0,
                "financial_blockers": [], "unknown_fields": ["roe", "atm_shelf_warrants_convertibles"],
                "sec_analysis": {"currency": "USD"}},
    "petros": {"petros_verdict": "candidate", "petros_score": 8.03, "priced_in_status": "underpricing_candidate",
               "valuation_range": {"base": 552.8, "low": 321.5, "high": 909.1},
               "deterministic_valuation": {"current_price": 474.11}},
    "other_agents": {"yankos": [trader("reject"), trader("candidate", "long", "support_bounce_swing")],
                     "periklis": [trader("reject"), trader("watch", "long", "early_accumulation_swing"),
                                  trader("watch", "long", "momentum_12_1")]},
}
REPORT = {"session_date": "2026-12-31", "held_positions": [
    {"ticker": "AMP", "agent": "yankos", "direction": "long", "result_pct": -2.85, "stop_pct": 3.31, "sessions_held": 3,
     "horizon_sessions": 60, "playbook": "support_bounce_swing"},
    {"ticker": "AMP", "agent": "periklis", "direction": "short", "result_pct": None, "stop_pct": None},
    {"ticker": "XYZ", "agent": "yankos", "direction": "long"}]}


def agents(record):
    return {row["agent"]: row for row in summarize("AMP", record, REPORT)["agents"]}


class SymbolSummaryTests(unittest.TestCase):
    def test_each_agent_says_its_verdict_in_greek_with_its_own_score(self):
        rows = agents(RECORD)
        self.assertEqual(list(rows), ["Giannis", "Petros", "Yankos", "Periklis"])
        self.assertEqual([r["verdict"] for r in rows.values()],
                         ["Στις κορυφαίες", "Υποψήφια", "Υποψήφια για long", "Παρακολουθεί"])
        self.assertEqual([r["score"] for r in rows.values()], [8.18, 8.03, None, None])
        self.assertEqual(rows["Giannis"]["why"], "Χαμηλό ρίσκο, κάλυψη κανόνων 100%")
        self.assertEqual(rows["Petros"]["why"], "Δείκτες τιμής: ίσως φτηνή")
        self.assertEqual(rows["Yankos"]["why"], "Αναπήδηση από στήριξη")
        self.assertEqual(rows["Periklis"]["why"], "Πρώιμη συσσώρευση και 1 ακόμη")

    def test_opposite_directions_are_both_said(self):
        record = copy.deepcopy(RECORD)
        record["other_agents"]["periklis"] = [trader("candidate", "short", "momentum_12_1"), trader("candidate", "long", "early_accumulation_swing")]
        row = agents(record)["Periklis"]
        self.assertEqual(row["verdict"], "Υποψήφια για long και για short")
        self.assertEqual(row["why"], "long: Πρώιμη συσσώρευση, short: Ορμή 12 μηνών")

    def test_no_strategy_no_look_and_not_recorded_are_three_different_things(self):
        record = copy.deepcopy(RECORD)
        record["other_agents"] = {"yankos": [trader("reject"), trader("reject")], "periklis": []}
        rows = agents(record)
        self.assertEqual((rows["Yankos"]["verdict"], rows["Periklis"]["verdict"]),
                         ("Καμία στρατηγική δεν ταιριάζει", "Δεν την εξέτασε"))
        record["other_agents"] = {}
        self.assertEqual(agents(record)["Yankos"]["verdict"], "άγνωστο")

    def test_a_missing_value_is_unknown_and_a_true_zero_is_zero(self):
        self.assertEqual([f["value"] for f in summarize("AMP", RECORD, REPORT)["figures"]], [20137000960.0, -4.0, 9.0, 0.0])
        empty = summarize("AMP", {}, REPORT)
        self.assertEqual([f["value"] for f in empty["figures"]], [None] * 4)
        self.assertEqual([r["verdict"] for r in empty["agents"]], ["άγνωστο"] * 4)
        self.assertEqual(empty["valuation"], {"price": None, "low": None, "base": None, "high": None, "currency": None})

    def test_coverage_is_of_the_rules_and_a_missing_figure_is_said_beside_it(self):
        record = copy.deepcopy(RECORD)
        record["babis"]["facts"]["cash"] = None
        self.assertEqual(agents(record)["Giannis"]["why"], "Χαμηλό ρίσκο, κάλυψη κανόνων 100%, λείπουν βασικά νούμερα")

    def test_a_value_without_a_greek_word_is_shown_as_written(self):
        record = copy.deepcopy(RECORD)
        record["giannis"].update(giannis_tier="New Tier", risk_level="Extreme", fundamental_coverage=89.47,
                                 financial_blockers=["stale_income_statement_period", "new_blocker"])
        record["other_agents"]["yankos"] = [trader("reject"), trader("new_verdict", "long", "new_playbook")]
        rows = agents(record)
        self.assertEqual(rows["Giannis"]["verdict"], "New Tier")
        self.assertEqual(rows["Giannis"]["why"], "Ρίσκο: Extreme, κάλυψη κανόνων 89%, παλιά κατάσταση αποτελεσμάτων, new blocker")
        self.assertEqual((rows["Yankos"]["verdict"], rows["Yankos"]["why"]), ("new verdict", "new playbook"))

    def test_the_currency_is_named_only_when_the_filings_say_it(self):
        self.assertEqual(summarize("AMP", RECORD, REPORT)["currency"], "USD")
        record = copy.deepcopy(RECORD)
        record["giannis"]["sec_analysis"] = {}
        self.assertIsNone(summarize("AMP", record, REPORT)["currency"])

    def test_every_held_position_is_listed_and_no_report_is_not_a_no(self):
        held = summarize("AMP", RECORD, REPORT)["held"]
        self.assertEqual((held["session_date"], [p["agent"] for p in held["positions"]]), ("2026-12-31", ["yankos", "periklis"]))
        self.assertIsNone(held["positions"][1]["result_pct"])
        self.assertEqual(summarize("NONE", RECORD, REPORT)["held"]["positions"], [])
        self.assertIsNone(summarize("AMP", RECORD, None)["held"]["positions"])
        self.assertIsNone(summarize("AMP", RECORD, {"session_date": "2026-12-31"})["held"]["positions"])

    def test_what_is_unknown_is_named_once(self):
        self.assertEqual(summarize("AMP", RECORD, REPORT)["unknown"],
                         ["πιθανή έκδοση νέων μετοχών", "χρέος", "απόδοση ιδίων κεφαλαίων"])

    def test_the_list_says_the_same_in_short_words(self):
        row = list_row(RECORD, [{"result_pct": -2.85}, {"result_pct": None}])
        self.assertEqual(row, {"yankos": "long", "periklis": "παρακολουθεί", "trader_candidate": True,
                               "petros_candidate": True, "held": [-2.85, None]})
        record = {"petros": {"petros_verdict": "watch"}, "other_agents": {"yankos": [trader("reject")], "periklis": []}}
        self.assertEqual(list_row(record, None), {"yankos": "καμία", "periklis": "δεν την εξέτασε",
                                                  "trader_candidate": False, "petros_candidate": False, "held": None})
        both = {"other_agents": {"periklis": [trader("candidate", "short"), trader("candidate", "long")]}}
        self.assertEqual((list_row(both, [])["yankos"], list_row(both, [])["periklis"]), ("άγνωστο", "long και short"))

    def test_a_company_without_analysis_has_no_agents_but_keeps_its_positions(self):
        result = summarize("AMP", None, REPORT)
        self.assertEqual((result["agents"], result["figures"], len(result["held"]["positions"])), ([], [], 2))


if __name__ == "__main__":
    unittest.main()
