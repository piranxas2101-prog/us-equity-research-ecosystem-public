import unittest
import deterministic_valuation as valuation

class DeterministicValuationTests(unittest.TestCase):
    def test_fails_closed_without_positive_fcf(self):
        result = valuation.assess({"share_price": 10, "shares_outstanding": 100, "free_cash_flow_ttm": -2})
        self.assertEqual(result["status"], "not_assessed")

    def test_unknown_cash_or_debt_is_not_read_as_zero(self):
        # review 2026-12-12: unknown stays unknown; the equity bridge needs both
        base = {"share_price": 10, "shares_outstanding": 100, "free_cash_flow_ttm": 100}
        for row in ({**base, "debt": 10}, {**base, "cash": 20}, {**base, "cash": None, "debt": None}):
            result = valuation.assess(row)
            self.assertEqual(result["status"], "not_assessed")
            self.assertNotIn("valuation_range", result)
        self.assertIn("cash", valuation.assess({**base, "debt": 10})["missing"])
        known_zero = valuation.assess({**base, "cash": 0, "debt": 0})
        self.assertEqual(known_zero["status"], "assessed")  # a known 0 is a value

    def test_peer_ev_sales_needs_known_cash_and_debt(self):
        peers = [{"enterprise_to_sales": 2}, {"enterprise_to_sales": 3}, {"trailing_pe": 15}]
        row = {"shares_outstanding": 100, "revenue_ttm": 1000, "net_income_ttm": 50}
        result = valuation.peer_multiples(row, peers)
        self.assertNotIn("ev_sales_fair_value", result["values"])
        self.assertIn("pe_fair_value", result["values"])
        both = valuation.peer_multiples({**row, "cash": 0, "debt": 0}, peers)
        self.assertIn("ev_sales_fair_value", both["values"])

    def test_scenarios_are_ordered_and_auditable(self):
        result = valuation.assess({"share_price": 10, "shares_outstanding": 100, "free_cash_flow_ttm": 100,
                                   "cash": 20, "debt": 10, "risk_free_rate": .04, "beta": 1.1,
                                   "market_cap": 1000, "interest_expense": 1, "effective_tax_rate": .2})
        self.assertEqual(result["status"], "assessed")
        self.assertLess(result["valuation_range"]["low"], result["valuation_range"]["high"])
        self.assertEqual(result["wacc"]["status"], "assessed")
        self.assertEqual(result["monte_carlo"]["simulations"], 1000)
        self.assertIn(result["reverse_dcf"]["status"], {"assessed", "outside_solvable_range"})
        self.assertFalse(result["execution_authority"])
