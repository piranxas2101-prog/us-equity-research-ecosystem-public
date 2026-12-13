"""Owner 2026-12-14: Petros's second DCF (WACC, averaged cash flow, diluted shares, mid-year), research only."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import unittest

import dcf_v2
import deterministic_valuation

DAY = date(2026, 3, 2)


def year(end_year, value, filed=None):
    return {"start": f"{end_year}-01-01", "end": f"{end_year}-12-31", "val": value, "form": "10-K",
            "filed": filed or f"{end_year + 1}-02-15"}


def company(ocf, capex, unit="USD", **shares):
    facts = {"NetCashProvidedByUsedInOperatingActivities": {"units": {unit: ocf}},
             "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {unit: capex}}}
    facts.update({name: {"units": {"shares": rows}} for name, rows in shares.items()})
    return {"facts": {"us-gaap": facts}}


class WaccTests(unittest.TestCase):
    def test_weights_and_bounds(self):
        self.assertAlmostEqual(dcf_v2.wacc(1.0, 100.0, 0.0), 0.0925)
        self.assertAlmostEqual(dcf_v2.wacc(1.0, 100.0, 100.0), (0.0925 + 0.0625 * 0.79) / 2)
        self.assertEqual(dcf_v2.wacc(-1.0, 100.0, 0.0), 0.07)
        self.assertEqual(dcf_v2.wacc(4.0, 100.0, 0.0), 0.15)

    def test_unknown_gives_no_rate(self):
        for args in ((None, 100.0, 0.0), (1.0, None, 0.0), (1.0, 100.0, None), (1.0, 0.0, 0.0)):
            self.assertIsNone(dcf_v2.wacc(*args))


class CashFlowTests(unittest.TestCase):
    def test_mean_of_the_trailing_year_and_the_two_before_it(self):
        raw = company([year(y, v) for y, v in ((2022, 900.0), (2023, 100.0), (2024, 200.0), (2025, 600.0))],
                      [year(y, 0.0) for y in (2022, 2023, 2024, 2025)])
        self.assertAlmostEqual(dcf_v2.normalised_fcf(raw, DAY), 300.0)  # 2022 is too old to enter

    def test_only_facts_filed_by_the_day(self):
        raw = company([year(2023, 100.0), year(2024, 200.0), year(2025, 600.0, filed="2026-03-03")],
                      [year(y, 0.0) for y in (2023, 2024)] + [year(2025, 0.0, filed="2026-03-03")])
        self.assertAlmostEqual(dcf_v2.normalised_fcf(raw, DAY), 150.0)

    def test_one_year_alone_or_another_currency_is_unknown(self):
        self.assertIsNone(dcf_v2.normalised_fcf(company([year(2025, 6.0)], [year(2025, 1.0)]), DAY))
        years = [year(2024, 2.0), year(2025, 6.0)]
        self.assertIsNone(dcf_v2.normalised_fcf(company(years, years, unit="EUR"), DAY))


class DilutionTests(unittest.TestCase):
    def ratio(self, diluted, basic):
        return dcf_v2.dilution(company([], [], **{dcf_v2.DILUTED: [year(2025, diluted)],
                                                  dcf_v2.BASIC: [year(2025, basic)]}), DAY)

    def test_ratio_never_below_one_and_a_unit_error_is_unknown(self):
        self.assertAlmostEqual(self.ratio(110.0, 100.0), 1.1)
        self.assertEqual(self.ratio(90.0, 100.0), 1.0)
        self.assertIsNone(self.ratio(100000.0, 100.0))
        self.assertIsNone(dcf_v2.dilution({}, DAY))


class UpsideTests(unittest.TestCase):
    def test_todays_assumptions_give_todays_value(self):
        today = deterministic_valuation.dcf_value(10.0, 0.05, 0.11, 0.025)
        got = dcf_v2.upside(fcf=10.0, cash=5.0, debt=2.0, market_cap=100.0, discount=0.11, mid_year=False)
        self.assertAlmostEqual(got, (today + 3.0) / 100.0 - 1)

    def test_mid_year_and_dilution(self):
        base = dict(fcf=10.0, cash=0.0, debt=0.0, market_cap=100.0, discount=0.09)
        flows = sum(10 * 1.05 ** t / 1.09 ** (t - 0.5) for t in range(1, 6))
        terminal = 10 * 1.05 ** 5 * 1.025 / (0.09 - 0.025) / 1.09 ** 4.5
        self.assertAlmostEqual(dcf_v2.upside(**base), (flows + terminal) / 100 - 1)
        self.assertAlmostEqual(dcf_v2.upside(**base, diluted=1.25) + 1, (dcf_v2.upside(**base) + 1) / 1.25)

    def test_unknown_or_negative_cash_flow_gives_no_value(self):
        base = dict(fcf=10.0, cash=0.0, debt=0.0, market_cap=100.0, discount=0.09)
        for key in base:
            self.assertIsNone(dcf_v2.upside(**{**base, key: None}), key)
        self.assertIsNone(dcf_v2.upside(**{**base, "fcf": -1.0}))


class AnalysisTests(unittest.TestCase):
    def rows(self, new_sign, today_sign):
        out = []
        for month in range(24):
            for k in range(50):
                ret = ((k * 7 + month * 11) % 50 + (k + month) % 3 * 5) / 1000
                out.append({"ticker": f"T{k}", "date": f"{2023 + month // 12}-{month % 12 + 1:02d}-01",
                            "forward": {h: ret for h in dcf_v2.lab.HORIZONS}, "market_cap": 5e9,
                            "factors": {dcf_v2.NEW: new_sign * ret + k % (month % 4 + 2) / 500,
                                        dcf_v2.TODAY: today_sign * ret + k % (month % 4 + 2) / 500,
                                        dcf_v2.WACC_ONLY: ret}, "wacc": 0.09, "diluted_known": True})
        return out

    def test_a_better_order_passes_and_the_same_order_does_not(self):
        self.assertEqual(dcf_v2.analyse(self.rows(1, -1))["verdict"], dcf_v2.PASSED)
        self.assertEqual(dcf_v2.analyse(self.rows(1, 1))["verdict"], "no clear gain")
        self.assertEqual(dcf_v2.analyse(self.rows(1, -1)[:50])["verdict"], "insufficient")

    def test_the_comparison_reads_only_companies_both_cover(self):
        rows = self.rows(1, -1)
        for row in rows[::2]:
            row["factors"][dcf_v2.TODAY] = None
        self.assertEqual(dcf_v2.analyse(rows)["common"], len(rows) // 2)

    def test_the_report_renders(self):
        payload = {"generated_at": "2026-12-14T00:00:00", "companies": 50, "first_date": "a", "last_date": "b",
                   "analysis": dcf_v2.analyse(self.rows(1, -1))}
        self.assertIn("DCF", dcf_v2.render(payload))

    def test_nothing_live_imports_it(self):
        root = Path(__file__).resolve().parents[1]
        users = [p.name for p in root.glob("*.py") if p.name != "dcf_v2.py"
                 and "import dcf_v2" in p.read_text(encoding="utf-8", errors="replace")]
        self.assertEqual(users, [])


if __name__ == "__main__":
    unittest.main()
