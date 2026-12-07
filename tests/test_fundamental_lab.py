"""Fundamental rules lab (owner 2026-11-03, F1-F5): cross-section baseline, clipping, pass/fail spread, buckets."""
from __future__ import annotations

import unittest

import fundamental_lab as fl


def row(ticker, day, value, forward, pe=None):
    return {"ticker": ticker, "date": day, "values": {"roe": value, "trailing_pe": pe},
            "days_since_report": 40, "forward": {h: forward for h in fl.HORIZONS}}


class LabTests(unittest.TestCase):
    def test_excess_is_against_the_days_median_and_a_bad_print_is_clipped(self):
        rows = [row(f"T{k}", "2024-01-02", 0.2, 0.01 * k) for k in range(200)]
        rows.append(row("BAD", "2024-01-02", 0.2, 500.0))           # a reverse split read as +50,000%
        fl.add_excess(rows)
        self.assertAlmostEqual(rows[100]["excess"][60], 0.0)
        self.assertLess(rows[-1]["excess"][60], 2.0)

    def test_pass_against_fail_spread_per_date_and_unknown_in_neither_group(self):
        rows = []
        for month in range(1, 13):
            day = f"2024-{month:02d}-01"
            rows += [row(f"P{k}", day, 0.2, 0.05) for k in range(6)]
            rows += [row(f"F{k}", day, 0.05, 0.0) for k in range(6)]
            rows += [row(f"U{k}", day, None, 9.0) for k in range(6)]
        fl.add_excess(rows)
        result = fl.spread(rows, lambda r: r["values"]["roe"] is not None and r["values"]["roe"] >= 0.12,
                           lambda r: r["values"]["roe"] is not None and r["values"]["roe"] < 0.12, 60)
        self.assertEqual((result["dates"], result["n_pass"], result["n_fail"]), (12, 72, 72))
        self.assertAlmostEqual(result["spread_pct"], 5.0)
        self.assertEqual(result["years_positive"], "1/1")

    def test_negative_pe_is_its_own_bucket_never_below_35(self):
        rows = [row("L", "2024-01-02", None, 0.0, pe=-5.0), row("C", "2024-01-02", None, 0.0, pe=12.0)]
        fl.add_excess(rows)
        buckets = fl.by_bucket(rows, lambda r: (v if (v := r["values"]["trailing_pe"]) is None or v > 0 else -1.0),
                               fl.PE_BUCKETS, 60)
        self.assertEqual([b["n"] for b in buckets[:2]], [1, 1])


class FinraFactorRowsTests(unittest.TestCase):
    def test_company_rows_include_finra_factors(self):
        import gzip
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            facts = root / "CIK0000000001.json.gz"
            facts.write_bytes(gzip.compress(json.dumps({"facts": {"dei": {"EntityCommonStockSharesOutstanding": {
                "units": {"shares": [{"val": 100_000_000, "filed": "2026-01-02", "end": "2025-12-31"}]}}}}}).encode()))
            prices = root / "ABC.csv.gz"
            days = ["2026-10-01", "2026-11-02", "2026-12-01", "2026-12-02"]
            prices.write_bytes(gzip.compress(("date,open,high,low,close,volume\n" + "".join(
                f"{d},10,10,10,10,1000\n" for d in days)).encode()))
            finra_rows = [["2026-10-15", 4_000_000.0, None, 1e6, 4.0, 5.0, False, False, "Abc Inc"],
                          ["2026-11-13", 6_000_000.0, None, 1e6, 6.0, 50.0, False, False, "Abc Inc"]]
            out = fl.company_rows(("ABC", str(facts), str(prices), days[:3], None, None, finra_rows))
        by_day = {r["date"]: r["factors"] for r in out}
        self.assertIsNone(by_day["2026-10-01"]["days_to_cover"])  # the 10-15 report is published 10-27
        self.assertEqual(by_day["2026-11-02"]["days_to_cover"], 4.0)
        self.assertAlmostEqual(by_day["2026-11-02"]["short_interest_pct_shares"], 0.04)
        self.assertEqual(by_day["2026-12-01"]["days_to_cover"], 6.0)
        self.assertAlmostEqual(by_day["2026-12-01"]["short_interest_change_pct"], 0.5)
        self.assertNotIn("settlement_date", by_day["2026-12-01"])

    def test_finra_factors_have_negative_signs(self):
        for name in ("short_interest_pct_shares", "days_to_cover", "short_interest_change_pct"):
            self.assertEqual(fl.FACTOR_SIGNS[name], -1)
            self.assertNotIn(name, fl.EVENT_FACTORS)


class MarketCapOfTheDayTests(unittest.TestCase):
    """Review 2026-12-08: the size of a past day must not know the dilution that came later."""

    def observation(self, shares, close=10.0):
        import gzip
        import json
        import tempfile
        from pathlib import Path

        income = {"val": 5_000_000, "start": "2022-01-01", "end": "2022-12-31", "filed": "2023-02-20", "form": "10-K"}
        with tempfile.TemporaryDirectory() as tmp:
            facts, prices = Path(tmp) / "facts.json.gz", Path(tmp) / "ABC.csv.gz"
            facts.write_bytes(gzip.compress(json.dumps({"facts": {
                "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
                    {"val": val, "filed": filed, "end": filed} for filed, val in shares]}}},
                "us-gaap": {"NetIncomeLoss": {"units": {"USD": [income]}}}}}).encode()))
            prices.write_bytes(gzip.compress(
                f"date,open,high,low,close,volume\n2023-03-01,{close},{close},{close},{close},1000\n".encode()))
            return fl.company_rows(("ABC", str(facts), str(prices), ["2023-03-01"]))[0]

    def test_later_dilution_does_not_enlarge_the_company(self):
        # 10M shares grow to 50.6M in steps of 1.5x, no split: the company was worth 10M x $10 on the day
        row = self.observation([("2023-02-20", 10e6), ("2023-05-10", 15e6), ("2023-08-10", 22.5e6),
                                ("2023-11-10", 33.75e6), ("2024-02-20", 50.625e6)])
        self.assertAlmostEqual(row["market_cap"], 100e6)
        self.assertAlmostEqual(row["values"]["trailing_pe"], 20.0)

    def test_dilution_then_a_reverse_split_undoes_only_the_split(self):
        # 10M -> 15M -> 22.5M, then 1:10. The adjusted close of $10 was $1 on the day: 10M x $1
        row = self.observation([("2023-02-20", 10e6), ("2023-05-10", 15e6), ("2023-08-10", 22.5e6),
                                ("2023-11-10", 2.25e6)])
        self.assertAlmostEqual(row["market_cap"], 10e6)
        self.assertAlmostEqual(row["values"]["trailing_pe"], 2.0)

    def test_a_reverse_split_hidden_by_dilution_is_still_undone(self):
        # 1:10, then ten-fold dilution in steps: today's count equals the day's, yet the real price was $1
        steps = [("2023-02-20", 10e6), ("2023-05-10", 1e6)] + [
            (f"{2023 + (7 + 3 * k) // 12}-{(7 + 3 * k) % 12 + 1:02d}-10", 1e6 * 10 ** ((k + 1) / 6)) for k in range(6)]
        self.assertAlmostEqual(self.observation(steps)["market_cap"], 10e6)

    def test_no_share_count_filed_by_the_day_is_unknown(self):
        row = self.observation([("2023-05-10", 10e6)])
        self.assertIsNone(row["market_cap"])
        self.assertIsNone(row["values"]["trailing_pe"])


class SplitsFromVolumeTests(unittest.TestCase):
    """Review 2026-12-08: FINRA's average volume is as traded, the price store's is split-adjusted; their ratio is the
    split, even when the company also issued shares in the same quarter (the share counts alone cannot tell)."""

    SETTLED = ["2023-01-31", "2023-02-15", "2023-02-28", "2023-03-15", "2023-03-31", "2023-04-14", "2023-04-28"]

    def market_cap(self, adv, **kwargs):
        return self.row(adv, **kwargs)["market_cap"]

    def row(self, adv, volume=1000, shares=(("2023-02-20", 10e6), ("2023-05-10", 0.5e6)), day="2023-03-01",
            flagged=(), settled=None):
        import gzip
        import json
        import tempfile
        from datetime import date, timedelta
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            facts, prices = Path(tmp) / "facts.json.gz", Path(tmp) / "ABC.csv.gz"
            facts.write_bytes(gzip.compress(json.dumps({"facts": {"dei": {"EntityCommonStockSharesOutstanding": {
                "units": {"shares": [{"val": val, "filed": filed, "end": filed} for filed, val in shares]}}}}}).encode()))
            days = [date(2023, 1, 17) + timedelta(days=k) for k in range(110)]
            prices.write_bytes(gzip.compress(("Date,Open,High,Low,Close,Adj Close,Volume\n" + "".join(
                f"{d},100,100,100,100,100,{volume}\n" for d in days if d.weekday() < 5)).encode()))
            rows = [[end, 5e5, None, value, 1.0, None, False, end in flagged, "Abc Inc"]
                    for end, value in zip(settled or self.SETTLED, adv)]
            return fl.company_rows(("ABC", str(facts), str(prices), [day], None, None, rows))[0]

    def test_a_reverse_split_with_dilution_in_the_same_quarter(self):
        # 1:100 in April and five-fold dilution by May: the counts say 1:20. The $100 adjusted close was $1
        self.assertAlmostEqual(self.market_cap([1e5] * 5 + [1e3] * 2), 10e6)

    def test_the_price_is_put_on_the_basis_of_the_share_count(self):
        # day after the split, share count from before it: 10M old shares x the old-basis price of $1
        self.assertAlmostEqual(self.market_cap([1e5] * 5 + [1e3] * 2, day="2023-04-20"), 10e6)

    def test_small_differences_in_volume_are_not_a_split(self):
        self.assertAlmostEqual(self.market_cap([1030.0] * 7, shares=(("2023-02-20", 10e6),)), 1e9)

    def test_a_jump_in_the_share_count_without_a_split_is_dilution(self):
        # a merger doubles the count; the volumes show no split
        self.assertAlmostEqual(self.market_cap([1e3] * 7, shares=(("2023-02-20", 10e6), ("2023-05-10", 20e6))), 1e9)

    def test_a_split_that_cannot_be_measured_leaves_the_size_unknown(self):
        self.assertIsNone(self.market_cap([1e5] * 7, volume=0))                         # adjusted volume rounded away
        self.assertIsNone(self.market_cap([1e5, 1e5, 4e4, 1e3, 1e3, 1e3, 1e3]))       # split inside the count's window

    def test_the_window_of_a_split_says_nothing_about_a_count_inside_it(self):
        # BYND 2026-08: FINRA restates the whole window's volume after the split, the count is from before it
        adv, shares = [1e5] * 3 + [1e3] * 4, (("2023-03-10", 10e6), ("2023-05-10", 0.1e6))
        self.assertIsNone(self.market_cap(adv, shares=shares, day="2023-03-20", flagged=("2023-03-15",)))

    def test_a_window_without_a_measure_between_two_that_agree(self):
        self.assertAlmostEqual(self.market_cap([1e3, 1e3, 3e3, 1e3, 1e3, 1e3, 1e3], shares=(("2023-02-20", 10e6),)), 1e9)

    def test_before_the_finra_history_the_counts_must_be_steady(self):
        # CBUS 2022: the history starts at a rename, after the reverse split that the counts show
        late = {"settled": self.SETTLED[3:], "day": "2023-03-01"}
        self.assertIsNone(self.market_cap([1e3] * 4, shares=(("2023-02-20", 10e6), ("2023-03-20", 1e6)), **late))
        self.assertAlmostEqual(self.market_cap([1e3] * 4, shares=(("2023-02-20", 10e6), ("2023-03-20", 11e6)), **late), 1e9)

    def test_a_split_before_the_count_itself_does_not_matter(self):
        # NVDA 2021-11: 4:1 in July, the August count is already on the new basis, the FINRA history starts in October
        shares = (("2023-01-10", 2.5e6), ("2023-02-20", 10e6), ("2023-05-10", 10e6))
        self.assertAlmostEqual(self.market_cap([1e3] * 4, shares=shares, settled=self.SETTLED[3:]), 1e9)

    def test_a_count_filed_in_thousands_is_unknown_not_a_giant(self):
        # BEEM 2022: 10,075,569,000 shares filed for 10,075,569
        self.assertIsNone(self.market_cap([1e3] * 7, shares=(("2023-02-20", 10e9), ("2023-05-10", 10.1e6))))

    def test_the_traded_price_comes_from_the_same_measure(self):
        # $100 adjusted was $1 before the 1:100 split; the counts alone (1:20) would say $5
        row = self.row([1e5] * 5 + [1e3] * 2)
        self.assertAlmostEqual(row["factors"]["real_price"], 1.0)
        self.assertIsNone(self.row([1e5] * 7, volume=0)["factors"]["real_price"])
        self.assertIsNone(self.row([1e5] * 7, volume=0)["factors"]["giannis_price_penalty_raw"])


if __name__ == "__main__":
    unittest.main()
