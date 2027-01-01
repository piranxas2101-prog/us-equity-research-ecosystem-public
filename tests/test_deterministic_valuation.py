import unittest
import deterministic_valuation as valuation

class DeterministicValuationTests(unittest.TestCase):
    def test_fails_closed_without_positive_fcf(self):
        result = valuation.assess({"share_price": 10, "shares_outstanding": 100, "free_cash_flow_ttm": -2})
        self.assertEqual(result["status"], "not_assessed")

    def test_unknown_cash_or_debt_is_not_read_as_zero(self):
        # review 2026-12-12: unknown stays unknown; the equity bridge needs both
        base = {"share_price": 10, "shares_outstanding": 100, "free_cash_flow_ttm": 100, "financial_currency": "USD"}
        for row in ({**base, "debt": 10}, {**base, "cash": 20}, {**base, "cash": None, "debt": None}):
            result = valuation.assess(row)
            self.assertEqual(result["status"], "not_assessed")
            self.assertNotIn("valuation_range", result)
        self.assertIn("cash", valuation.assess({**base, "debt": 10})["missing"])
        known_zero = valuation.assess({**base, "cash": 0, "debt": 0})
        self.assertEqual(known_zero["status"], "assessed")  # a known 0 is a value

    def test_amounts_in_another_currency_give_no_value(self):
        row = {"share_price": 26.4, "shares_outstanding": 100, "free_cash_flow_ttm": 100, "cash": 20, "debt": 10}
        self.assertEqual(valuation.assess({**row, "financial_currency": "usd"})["status"], "assessed")
        self.assertEqual(valuation.assess({**row, "financial_currency": "USD"})["currency"], "USD")
        for currency, reason in (("JPY", "financials_not_in_price_currency"), (None, "financial_currency_unknown"),
                                 ("", "financial_currency_unknown")):
            result = valuation.assess({**row, "financial_currency": currency})
            self.assertEqual((result["status"], result["reason"]), ("not_assessed", reason))
            self.assertEqual(result["missing"], ["financials_in_price_currency"])
            self.assertNotIn("valuation_range", result)

    def test_a_foreign_company_still_says_its_cash_flow_is_not_positive(self):
        # petros_gate_candidate reads this from ``missing``
        result = valuation.assess({"share_price": 10, "shares_outstanding": 1, "free_cash_flow_ttm": -2, "cash": 1,
                                   "debt": 1, "financial_currency": "EUR"})
        self.assertIn("positive_free_cash_flow", result["missing"])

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
                                   "cash": 20, "debt": 10, "financial_currency": "USD", "risk_free_rate": .04, "beta": 1.1,
                                   "market_cap": 1000, "interest_expense": 1, "effective_tax_rate": .2})
        self.assertEqual(result["status"], "assessed")
        self.assertLess(result["valuation_range"]["low"], result["valuation_range"]["high"])
        self.assertEqual(result["wacc"]["status"], "assessed")
        self.assertEqual(result["monte_carlo"]["simulations"], 1000)
        self.assertIn(result["reverse_dcf"]["status"], {"assessed", "outside_solvable_range"})
        self.assertFalse(result["execution_authority"])
