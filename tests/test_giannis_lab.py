"""Owner 2026-12-04: test every piece of Giannis's score on five years, point in time, before anything changes.

The live score (giannis_rule_based_from_shortlist.score_row) is the rule base + liquidity + catalyst + smart money -
penalties; only the rule base had five-year evidence. The lab rebuilds the pieces it can from the SEC facts filed by
each month start, and the shadow "Giannis v2" (proven parts only) the same way it will run live."""
from __future__ import annotations

from datetime import date
import unittest

import fundamental_lab as fl


def fact(val, end, filed, start=None, form="10-Q"):
    return {"val": val, "end": end, "filed": filed, "form": form, **({"start": start} if start else {})}


def raw(**concepts):
    return {"facts": {"us-gaap": {name: {"units": {"USD": rows}} for name, rows in concepts.items()}}}


class LivePiecesTests(unittest.TestCase):
    def test_liquidity_points_mirror_the_live_score(self):
        self.assertEqual(fl.liquidity_points(cash=10.0, debt=5.0, ocf=3.0, fcf=1.0), 4.0)  # 1.5 + 1 + 1 + 0.5
        self.assertEqual(fl.liquidity_points(cash=1.0, debt=5.0, ocf=-3.0, fcf=-4.0), 0.5)
        # live: an unknown input gives no points (net cash needs both cash and debt)
        self.assertEqual(fl.liquidity_points(cash=10.0, debt=None, ocf=None, fcf=None), 0.5)
        self.assertIsNone(fl.liquidity_points(cash=None, debt=None, ocf=None, fcf=None))  # nothing known: unknown

    def test_price_and_stale_penalties(self):
        self.assertEqual((fl.price_penalty(0.8), fl.price_penalty(1.5), fl.price_penalty(12.0)), (1.4, 0.5, 0.0))
        self.assertIsNone(fl.price_penalty(None))
        self.assertEqual(fl.stale_penalty(140, "10-Q"), 1.2)
        self.assertEqual(fl.stale_penalty(140, "20-F"), 0.0)  # a yearly filer
        self.assertIsNone(fl.stale_penalty(None, None))

    def test_the_price_of_the_day_undoes_a_later_split(self):
        def shares(*points):
            return {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
                {"val": v, "filed": f, "end": f} for f, v in points]}}}}}
        day = date(2024, 1, 2)
        # 1:20 reverse split later: the adjusted close shows 10.0, the real price that day was 0.5
        reverse = shares(("2023-11-01", 1e8), ("2024-05-01", 1.05e8), ("2024-08-01", 5.25e6))
        self.assertAlmostEqual(fl.real_price(10.0, fl.split_factor(reverse, day)), 0.5)
        self.assertEqual(fl.split_factor(shares(("2023-11-01", 1e8), ("2024-05-01", 1.05e8)), day), 1.0)  # no split
        self.assertEqual(fl.split_factor(shares(("2024-05-01", 1e8)), day), 1.0)  # nothing known by the day
        # review 2026-12-04: five-fold dilution in steps, no split - the adjusted close is the real price; one-step
        # comparison of the counts would have called it a split and priced the stock five times too high
        diluted = shares(*((f"202{3 + q // 4}-{(q % 4) * 3 + 2:02d}-01", 1e8 * 1.5 ** q) for q in range(5)))
        self.assertGreater(1.5 ** 4, fl.SPLIT_RATIO)
        self.assertEqual(fl.split_factor(diluted, date(2023, 2, 15)), 1.0)
        # dilution, then a 1:10 reverse split: only the split is undone
        both = shares(("2023-11-01", 1e8), ("2024-02-01", 1.5e8), ("2024-05-01", 2.2e8), ("2024-08-01", 2.2e7))
        self.assertAlmostEqual(fl.split_factor(both, day), 0.1)

    def test_inputs_use_only_the_facts_filed_by_the_day(self):
        facts = raw(
            CashAndCashEquivalentsAtCarryingValue=[fact(50.0, "2024-03-31", "2024-05-01"),
                                                   fact(80.0, "2024-06-30", "2024-08-01")],
            LongTermDebt=[fact(30.0, "2024-03-31", "2024-05-01")],
            NetCashProvidedByUsedInOperatingActivities=[
                fact(40.0, "2023-12-31", "2024-02-20", start="2023-01-01", form="10-K")],
            PaymentsToAcquirePropertyPlantAndEquipment=[
                fact(15.0, "2023-12-31", "2024-02-20", start="2023-01-01", form="10-K")])
        early = fl.giannis_inputs(facts, date(2024, 6, 3))
        self.assertEqual((early["cash"], early["debt"], early["ocf"], early["fcf"]), (50.0, 30.0, 40.0, 25.0))
        self.assertEqual(fl.giannis_inputs(facts, date(2024, 9, 3))["cash"], 80.0)
        self.assertIsNone(fl.giannis_inputs(facts, date(2024, 1, 2))["cash"])  # nothing filed yet
        self.assertIsNone(fl.giannis_inputs(facts, date(2026, 1, 2))["ocf"])   # a cash-flow statement this old

    def test_piotroski_reads_only_annual_reports_filed_by_the_day(self):
        annual = {"start": "2023-01-01", "form": "10-K"}
        facts = raw(NetIncomeLoss=[{**fact(10.0, "2023-12-31", "2024-02-20"), **annual},
                                   {**fact(5.0, "2022-12-31", "2023-02-20", start="2022-01-01", form="10-K")}],
                    Assets=[fact(100.0, "2023-12-31", "2024-02-20", form="10-K"),
                            fact(100.0, "2022-12-31", "2023-02-20", form="10-K")])
        self.assertIsNone(fl.piotroski_share(facts, date(2023, 1, 2)))  # no annual report filed yet
        share = fl.piotroski_share(facts, date(2024, 3, 1), min_known=2)
        self.assertIsNotNone(share)
        self.assertGreater(share, 0.0)


def row(ticker, day, score, factors, forward=0.0, market_cap=1e9):
    return {"ticker": ticker, "date": day, "score": score, "factors": dict(factors), "market_cap": market_cap,
            "values": {}, "forward": {h: forward for h in fl.HORIZONS}}


class ScoreTests(unittest.TestCase):
    def test_partial_score_is_the_rebuildable_part_of_the_live_score(self):
        rows = [row("A", "2024-01-02", 100.0, {"giannis_liquidity_raw": 4.0, "giannis_price_penalty_raw": 0.0,
                                               "giannis_stale_penalty_raw": 0.0}),
                row("B", "2024-01-02", 50.0, {"giannis_liquidity_raw": 1.0, "giannis_price_penalty_raw": 1.4,
                                              "giannis_stale_penalty_raw": 1.2}),
                row("C", "2024-01-02", None, {"giannis_liquidity_raw": 4.0, "giannis_price_penalty_raw": 0.0,
                                              "giannis_stale_penalty_raw": 0.0})]
        fl.add_giannis(rows)
        self.assertEqual(rows[0]["factors"]["giannis_partial"], 8.0)        # 4 + 4
        self.assertAlmostEqual(rows[1]["factors"]["giannis_partial"], 0.4)  # 2 + 1 - 1.4 - 1.2
        self.assertIsNone(rows[2]["factors"]["giannis_partial"])           # no rule score: unknown, never 0
        self.assertEqual(rows[0]["factors"]["giannis_base"], 4.0)

    def test_v2_needs_three_of_its_four_parts(self):
        day = "2024-01-02"
        rows = [row(f"T{k}", day, 10.0 * k, {"long_quality": 10.0 * k, "avoid": 100 - 10.0 * k,
                                             "piotroski_share": k / 10}) for k in range(10)]
        rows.append(row("FEW", day, 50.0, {"long_quality": None, "avoid": None, "piotroski_share": 0.5}))
        fl.add_v2(rows)
        v2 = [r["factors"]["giannis_v2"] for r in rows]
        self.assertIsNone(v2[-1])
        self.assertLess(v2[0], v2[5])
        self.assertLess(v2[5], v2[9])  # every part better: v2 higher (avoid counts reversed)
        self.assertEqual(fl.V2_PARTS, ("rules_score", "long_quality", "avoid", "piotroski_share"))

    def test_the_report_has_every_piece_and_the_live_tier_buckets(self):
        rows = []
        for month in range(1, 13):
            day = f"2024-{month:02d}-01"
            for k in range(40):
                rows.append(row(f"T{k}", day, 2.5 * k, {
                    "giannis_liquidity_raw": float(k % 5), "giannis_price_penalty_raw": 0.0,
                    "giannis_stale_penalty_raw": 0.0, "long_quality": float(k), "avoid": 100.0 - k,
                    "piotroski_share": (k % 9) / 9, "liquidity_net_cash": k % 2 == 0, "liquidity_fcf": True,
                    "liquidity_ocf": k % 3 == 0, "liquidity_cash": True, "real_price": 1.5 if k < 5 else 20.0},
                    forward=0.001 * k))
        fl.add_excess(rows)
        fl.add_giannis(rows)
        fl.add_v2(rows)
        report = fl.analyse_giannis(rows)
        self.assertEqual(set(report["pieces"]), set(fl.GIANNIS_SIGNS))
        self.assertGreater(report["pieces"]["giannis_v2"]["60"]["rank_ic"]["ic"], 0)
        self.assertEqual([b["bucket"] for b in report["partial_tiers"]["60"]],
                         ["Avoid (< 4.5)", "Speculative (4.5-6)", "Selective (6-7.5)", "Core (>= 7.5)"])
        self.assertIn("net_cash", report["liquidity_conditions"])
        self.assertIn("under_2", report["price"])
        text = fl.render_giannis({"generated_at": "2026-12-04", "companies": 40, "observations": len(rows),
                                  "first_date": "2024-01-01", "last_date": "2024-12-01", "giannis": report})
        self.assertIn("Giannis", text)
        self.assertIn("v2", text)


class PetrosPiecesTests(unittest.TestCase):
    """Owner 2026-12-04 (then Petros): his valuation and his gate, rebuilt the same way."""

    def test_dcf_upside_is_petros_base_scenario_and_unknown_stays_unknown(self):
        import deterministic_valuation as dv

        k = dv.dcf_value(1.0, 0.05, 0.11, 0.025)
        self.assertAlmostEqual(fl.dcf_upside(fcf=10.0, cash=50.0, debt=20.0, market_cap=200.0),
                               (k * 10.0 + 30.0) / 200.0 - 1.0)
        self.assertIsNone(fl.dcf_upside(fcf=-1.0, cash=50.0, debt=20.0, market_cap=200.0))  # Petros: not assessed
        self.assertIsNone(fl.dcf_upside(fcf=10.0, cash=None, debt=20.0, market_cap=200.0))  # never cash = 0
        self.assertIsNone(fl.dcf_upside(fcf=10.0, cash=50.0, debt=20.0, market_cap=None))

    def test_the_gate_is_the_partial_score_at_petros_limit(self):
        rows = [row("A", "2024-01-02", 100.0, {"giannis_liquidity_raw": 4.0, "giannis_price_penalty_raw": 0.0,
                                               "giannis_stale_penalty_raw": 0.0}),
                row("B", "2024-01-02", 40.0, {"giannis_liquidity_raw": 1.0, "giannis_price_penalty_raw": 0.0,
                                              "giannis_stale_penalty_raw": 0.0}),
                row("C", "2024-01-02", None, {})]
        fl.add_giannis(rows)
        self.assertEqual([r["factors"]["petros_gate"] for r in rows], [True, False, None])


class BabisPiecesTests(unittest.TestCase):
    """Owner 2026-12-04 (then Babis): his risk level and his membership band, rebuilt the same way."""

    def test_risk_level_mirrors_the_live_rule(self):
        self.assertEqual(fl.babis_risk(dte=200.0, current_ratio=0.8, ocf=-1.0, fcf=-2.0, price=5.0)[0], "High")
        self.assertEqual(fl.babis_risk(dte=50.0, current_ratio=0.8, ocf=1.0, fcf=2.0, price=5.0)[0], "Medium")
        self.assertEqual(fl.babis_risk(dte=50.0, current_ratio=1.5, ocf=1.0, fcf=2.0, price=5.0)[:2], ("Low", []))
        level, flags, known = fl.babis_risk(dte=None, current_ratio=None, ocf=None, fcf=None, price=0.5)
        self.assertEqual((level, flags, known), ("Medium", ["sub_1usd_price"], 1))  # live: an unknown input raises no flag
        self.assertIsNone(fl.babis_risk(dte=None, current_ratio=None, ocf=None, fcf=None, price=None)[0])
        # review 2026-12-04: flag by flag, an unknown input is unknown - never counted as "without the flag"
        checks = fl.babis_checks(dte=None, current_ratio=1.5, ocf=-1.0, fcf=None, price=0.5)
        self.assertEqual(checks, {"high_debt_to_equity": None, "weak_current_ratio": False, "negative_ocf": True,
                                  "negative_fcf": None, "sub_1usd_price": True})

    def test_the_babis_report_has_risk_levels_flags_and_the_band(self):
        rows = []
        for month in range(1, 13):
            day = f"2024-{month:02d}-01"
            for k in range(60):
                level = ("Low", "Medium", "High")[k % 3]
                rows.append(row(f"T{k}", day, float(k * 1.6), {"babis_risk_level": level,
                                                               "babis_flag_negative_ocf": k % 3 == 2},
                                forward=0.001 * (2 - k % 3)))
        fl.add_excess(rows)
        report = fl.analyse_babis(rows)
        self.assertEqual([b["bucket"] for b in report["risk_levels"]["60"]], ["Low", "Medium", "High"])
        self.assertGreater(report["low_vs_high"]["60"]["spread_pct"], 0)
        self.assertIn("negative_ocf", report["flags"])
        self.assertEqual(set(report["membership"]), {"member_vs_band", "member_vs_below_40", "band_vs_below_55"})
        text = fl.render_babis({"generated_at": "2026-12-04", "companies": 60, "observations": len(rows),
                                "first_date": "2024-01-01", "last_date": "2024-12-01", "babis": report})
        self.assertIn("Babis", text)


class SectorKpiTests(unittest.TestCase):
    """Owner 2026-12-04 (then the sector agents): their numeric KPIs, five years, point in time."""

    def test_kpis_from_the_facts_filed_by_the_day(self):
        year = {"start": "2023-01-01", "form": "10-K"}
        prior = {"start": "2022-01-01", "form": "10-K"}
        facts = raw(
            Revenues=[{**fact(100.0, "2023-12-31", "2024-02-20"), **year},
                      {**fact(80.0, "2022-12-31", "2023-02-20"), **prior}],
            ShareBasedCompensation=[{**fact(10.0, "2023-12-31", "2024-02-20"), **year}],
            InventoryNet=[fact(30.0, "2023-12-31", "2024-02-20", form="10-K"),
                          fact(20.0, "2022-12-31", "2023-02-20", form="10-K")],
            CashAndCashEquivalentsAtCarryingValue=[fact(50.0, "2023-12-31", "2024-02-20", form="10-K")],
            NetCashProvidedByUsedInOperatingActivities=[{**fact(-25.0, "2023-12-31", "2024-02-20"), **year}],
            RevenueRemainingPerformanceObligation=[fact(120.0, "2023-12-31", "2024-02-20", form="10-K"),
                                                   fact(100.0, "2022-12-31", "2023-02-20", form="10-K")])
        k = fl.sector_kpis(facts, date(2024, 3, 1))
        self.assertAlmostEqual(k["sbc_to_revenue"], 0.10)
        self.assertAlmostEqual(k["cash_runway_years"], 2.0)          # 50 cash / 25 burnt a year
        self.assertAlmostEqual(k["inventory_vs_sales"], 0.50 - 0.25)  # inventory +50%, revenue +25%
        self.assertAlmostEqual(k["rpo_growth"], 0.20)
        self.assertIsNone(k["premium_growth"])                        # not reported: unknown, never 0
        self.assertIsNone(fl.sector_kpis(facts, date(2024, 1, 2))["sbc_to_revenue"])  # nothing filed yet

    def test_runway_only_for_companies_burning_cash(self):
        year = {"start": "2023-01-01", "form": "10-K"}
        facts = raw(CashAndCashEquivalentsAtCarryingValue=[fact(50.0, "2023-12-31", "2024-02-20", form="10-K")],
                    NetCashProvidedByUsedInOperatingActivities=[{**fact(25.0, "2023-12-31", "2024-02-20"), **year}])
        self.assertIsNone(fl.sector_kpis(facts, date(2024, 3, 1))["cash_runway_years"])

    def test_runway_and_inventory_use_one_period(self):
        # review 2026-12-04: cash a year older than the burn, or inventory a year off the sales, is not combined
        year = {"start": "2023-01-01", "form": "10-K"}
        facts = raw(CashAndCashEquivalentsAtCarryingValue=[fact(50.0, "2022-12-31", "2023-02-20", form="10-K")],
                    NetCashProvidedByUsedInOperatingActivities=[{**fact(-25.0, "2023-12-31", "2024-02-20"), **year}],
                    Revenues=[{**fact(100.0, "2023-12-31", "2024-02-20"), **year},
                              {**fact(80.0, "2022-12-31", "2023-02-20"), "start": "2022-01-01", "form": "10-K"}],
                    InventoryNet=[fact(30.0, "2022-12-31", "2023-02-20", form="10-K"),
                                  fact(20.0, "2021-12-31", "2022-02-20", form="10-K")])
        k = fl.sector_kpis(facts, date(2024, 3, 1))
        self.assertIsNone(k["cash_runway_years"])
        self.assertIsNone(k["inventory_vs_sales"])

    def test_a_small_subcategory_gets_no_rank(self):
        rows = [{**row(f"T{k}", "2024-01-01", 50.0, {"sbc_to_revenue": float(k)}), "node": "energy.coal.mining"}
                for k in range(fl.MIN_SUB_ROWS - 1)]
        fl.add_sector_ranks(rows)
        self.assertTrue(all(r["factors"]["sbc_to_revenue_in_sub"] is None for r in rows))

    def test_within_subcategory_ranks_and_the_report(self):
        rows = []
        for month in range(1, 13):
            day = f"2024-{month:02d}-01"
            for k in range(60):
                node = "technology.software.applications" if k % 2 else "healthcare.therapeutics.biotech"
                rows.append({**row(f"T{k}", day, 50.0, {"sbc_to_revenue": float(k), "cash_runway_years": float(k),
                                                        "inventory_vs_sales": None, "rpo_growth": None,
                                                        "premium_growth": None}, forward=-0.001 * k),
                             "node": node})
        fl.add_excess(rows)
        fl.add_sector_ranks(rows)
        self.assertIsNotNone(rows[0]["factors"]["sbc_to_revenue_in_sub"])
        report = fl.analyse_sector_kpis(rows)
        self.assertGreater(report["factors"]["sbc_to_revenue"]["60"]["rank_ic"]["ic"], 0)  # less SBC did better
        self.assertIn("technology.software", report["by_subcategory"]["sbc_to_revenue"])
        text = fl.render_sector_kpis({"generated_at": "2026-12-04", "companies": 60, "observations": len(rows),
                                      "first_date": "2024-01-01", "last_date": "2024-12-01", "sector_kpis": report})
        self.assertIn("κλάδων", text)


if __name__ == "__main__":
    unittest.main()
