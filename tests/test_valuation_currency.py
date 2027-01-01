"""Petros never sets amounts in a company's own currency against a price in dollars (owner's yes 2027-01-01)."""
from datetime import date
import unittest

from giannis_rule_based_from_shortlist import score_row
from petros_agent import score_petros_fundamental
import research_readiness
from sec_fundamental_ratios import statement_currency
from stage1_info_cache import PRICE_SCALED_FIELDS, STORED_FIELDS
import us_equity_monitor

AS_OF = date(2026, 12, 31)


def facts(**by_unit):
    rows = {unit: [{"start": f"{end[:4]}-01-01", "end": end, "val": 1.0, "form": "20-F", "filed": "2026-04-01"}]
            for unit, end in by_unit.items()}
    return {"facts": {"ifrs-full": {"Revenue": {"units": rows}}}}


class StatementCurrencyTests(unittest.TestCase):
    def test_a_dollar_translation_is_not_the_reporting_currency(self):
        self.assertEqual(statement_currency(facts(TWD="2025-12-31", USD="2025-12-31"), AS_OF), "TWD")

    def test_the_newest_period_decides(self):
        self.assertEqual(statement_currency(facts(EUR="2020-12-31", USD="2025-12-31"), AS_OF), "USD")
        self.assertEqual(statement_currency(facts(JPY="2025-12-31", USD="2012-03-31"), AS_OF), "JPY")

    def test_no_facts_or_two_foreign_currencies_stay_unknown(self):
        self.assertIsNone(statement_currency({"facts": {}}, AS_OF))
        self.assertIsNone(statement_currency(facts(CNY="2025-12-31", EUR="2025-12-31"), AS_OF))


class CurrencyHandoffTests(unittest.TestCase):
    def test_yahoo_currency_is_stored_and_never_rescaled(self):
        self.assertIn("financialCurrency", STORED_FIELDS)
        self.assertNotIn("financialCurrency", PRICE_SCALED_FIELDS)

    def test_the_scan_row_keeps_it(self):
        row = us_equity_monitor.build_scan_row({"symbol": "SONY", "fundamentals": {"financial_currency": "JPY"}})
        self.assertEqual(row["financial_currency"], "JPY")

    def test_giannis_takes_yahoo_first_and_the_sec_statements_second(self):
        row = {"ticker": "TLK", "share_price": 11.0}
        self.assertEqual(score_row({**row, "financial_currency": "IDR", "sec_reporting_currency": "USD"})
                         ["financial_currency"], "IDR")
        self.assertEqual(score_row({**row, "sec_reporting_currency": "SEK"})["financial_currency"], "SEK")
        self.assertIsNone(score_row(row)["financial_currency"])


class PetrosCurrencyTests(unittest.TestCase):
    def decide(self, currency):
        row = {"ticker": "SONY", "share_price": 26.4, "score_final": 8.5, "risk_level": "Low",
               "instrument_type": "common", "fresh_primary_data": True, "fundamentals_fresh": True,
               "forward_pe": 22.0, "trailing_pe": 20.0, "price_to_sales": 0.01, "price_to_book": 2.8,
               "revenue_growth": 0.1, "profit_margin": 0.1, "operating_margin": 0.1, "earnings_growth": 0.1,
               "shares_outstanding": 6e9, "free_cashflow": 1.6e12, "cash": 1e12, "debt": 1e12,
               "catalyst_scoring_status": "advisory_v1", "catalyst_category_id": "earnings",
               "source_base": {"snapshot_time": "2026-12-31T03:00:00+00:00"}, "financial_currency": currency}
        decision = score_petros_fundamental(row, None, run_id="r", run_timestamp="2026-12-31T04:00:00+00:00")
        return decision, research_readiness.assess(decision, source_row=row)

    def test_foreign_amounts_leave_valuation_and_price_to_sales_unknown(self):
        for currency in ("JPY", None):
            decision, _ = self.decide(currency)
            self.assertEqual(decision["deterministic_valuation"]["status"], "not_assessed")
            self.assertIsNone(decision["valuation_range"])
            self.assertIsNone(decision["price_to_sales"])
            self.assertNotIn("price_to_sales", decision["priced_in_assessment"]["valuation_inputs"])
            self.assertTrue(decision["valuation_currency"]["problem"])

    def test_dollar_amounts_are_valued_as_before(self):
        decision, _ = self.decide("USD")
        self.assertEqual(decision["deterministic_valuation"]["status"], "assessed")
        self.assertEqual(decision["price_to_sales"], 0.01)
        self.assertIsNone(decision["valuation_currency"]["problem"])

    def test_score_verdict_and_gate_do_not_move(self):
        (foreign, foreign_gate), (dollars, dollars_gate) = self.decide("JPY"), self.decide("USD")
        self.assertEqual(foreign["petros_score"], dollars["petros_score"])
        self.assertEqual(foreign["petros_verdict"], dollars["petros_verdict"])
        self.assertTrue(dollars_gate["execution_ready"])
        self.assertEqual(foreign_gate["execution_ready"], dollars_gate["execution_ready"])


if __name__ == "__main__":
    unittest.main()
