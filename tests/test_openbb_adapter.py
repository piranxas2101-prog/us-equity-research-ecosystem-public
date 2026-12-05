"""openbb_adapter after the OpenBB 5.0 upgrade (owner 2026-12-01).

Share statistics come straight from yfinance (the fields OpenBB 4.7.2's yfinance provider read), Form 4 activity
from our own SEC insider index (owner: no openbb-sec), the FINRA OTC weekly data still through OpenBB. No network.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import sys
import types
import unittest
from unittest import mock

import openbb_adapter


def _fake_yfinance(info: dict, holders: dict | None = None, info_error: Exception | None = None):
    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol

        def get_info(self):
            if info_error:
                raise info_error
            return dict(info)

        def get_major_holders(self, as_dict=False):
            return {"Value": dict(holders or {})}

    return types.SimpleNamespace(Ticker=Ticker)


INFO = {
    "sharesOutstanding": 100_000_000, "floatShares": 80_000_000, "sharesShort": 4_000_000,
    "shortPercentOfFloat": 0.05, "shortRatio": 3.2, "dateShortInterest": 1_763_078_400,
    "heldPercentInsiders": 0.02, "heldPercentInstitutions": 0.71,
}
HOLDERS = {"institutionsFloatPercentHeld": 0.88, "institutionsCount": 912}


class ShareStatisticsTests(unittest.TestCase):
    def _call(self, info, holders=None, info_error=None):
        with mock.patch.dict(sys.modules, {"yfinance": _fake_yfinance(info, holders, info_error)}):
            return openbb_adapter._fetch_share_statistics("ABC")

    def test_share_statistics_maps_yfinance_fields(self):
        stats, err = self._call(INFO, HOLDERS)
        self.assertIsNone(err)
        self.assertEqual(stats["outstanding_shares"], 100_000_000.0)
        self.assertEqual(stats["float_shares"], 80_000_000.0)
        self.assertEqual(stats["short_interest"], 4_000_000.0)
        self.assertEqual(stats["days_to_cover"], 3.2)
        self.assertEqual(stats["insider_ownership"], 0.02)
        self.assertEqual(stats["institution_ownership"], 0.71)
        self.assertEqual(stats["institution_float_ownership"], 0.88)
        self.assertEqual(stats["institutions_count"], 912)
        self.assertEqual(stats["date"], datetime.fromtimestamp(1_763_078_400, timezone.utc).date().isoformat())
        self.assertEqual(stats["provider"], "yfinance")

    def test_share_statistics_short_float_stays_fraction(self):
        stats, _ = self._call(INFO, HOLDERS)
        self.assertEqual(stats["short_percent_of_float"], 0.05)

    def test_share_statistics_missing_field_is_none_not_zero(self):
        info = {k: v for k, v in INFO.items() if k not in {"shortPercentOfFloat", "shortRatio", "sharesShort"}}
        stats, err = self._call(info)
        self.assertIsNone(err)
        self.assertIsNone(stats["short_percent_of_float"])
        self.assertIsNone(stats["days_to_cover"])
        self.assertIsNone(stats["short_interest"])
        self.assertIsNone(stats["institutions_count"])
        self.assertEqual(stats["date"], datetime.fromtimestamp(1_763_078_400, timezone.utc).date().isoformat())

    def test_share_statistics_without_shares_outstanding_is_an_error(self):
        stats, err = self._call({"floatShares": 1.0})
        self.assertEqual(stats, {})
        self.assertIn("share-statistics", err)

    def test_share_statistics_other_provider_is_an_error(self):
        with mock.patch.dict(sys.modules, {"yfinance": _fake_yfinance(INFO, HOLDERS)}):
            stats, err = openbb_adapter._fetch_share_statistics("ABC", provider="fmp")
        self.assertEqual(stats, {})
        self.assertIn("fmp", err)

    def test_share_statistics_yfinance_failure_raises_for_the_caller(self):
        with self.assertRaises(RuntimeError):
            self._call({}, info_error=RuntimeError("rate limited"))


class FakeSource:
    def __init__(self, trades, coverage):
        self._trades, self.coverage = trades, coverage

    def trades(self, cik):
        return self._trades.get(str(int(cik)), [])


TRADES = {"123": [
    ["2026-01-10", "0000000001", "P", 1_000.0],      # before the 180-day window
    ["2026-10-01", "0000000001", "P", 50_000.0],
    ["2026-10-01", "0000000001", "P", 10_000.0],
    ["2026-11-02", "0000000002", "S", 20_000.0],
    ["2026-11-27", "0000000003", "S", 5_000.0],
]}


class InsiderActivityTests(unittest.TestCase):
    def _call(self, trades=TRADES, coverage=("2018-01-01", "2026-11-28"), today=date(2026, 12, 1),
              mapping=None, lookback_days=180):
        return openbb_adapter._fetch_insider_activity(
            "ABC", lookback_days=lookback_days, source=FakeSource(trades, list(coverage) if coverage else None),
            mapping={"ABC": "123"} if mapping is None else mapping, today=today)

    def test_insider_counts_open_market_trades_in_window(self):
        insider, err = self._call()
        self.assertIsNone(err)
        self.assertEqual(insider["provider"], "sec_insider_index")
        self.assertEqual(insider["recent_row_count"], 4)
        self.assertEqual(insider["open_market_buy_count"], 1)  # two lines of one filing count once
        self.assertEqual(insider["open_market_sell_count"], 2)
        self.assertEqual(insider["open_market_buy_value"], 60_000.0)
        self.assertEqual(insider["open_market_sell_value"], 25_000.0)
        self.assertEqual(insider["net_open_market_value"], 35_000.0)
        self.assertEqual(insider["latest_filing_date"], "2026-11-27")
        self.assertIsNone(insider["latest_transaction_date"])
        self.assertEqual(insider["recent_owner_names"], [])
        self.assertEqual(insider["as_of"], "2026-11-28")

    def test_insider_amendment_restating_a_trade_counts_once(self):
        trades = {"123": [["2026-10-01", "1", "P", 50_000.0], ["2026-10-06", "1", "P", 50_000.0],  # 4/A restates
                          ["2026-10-20", "1", "P", 7_000.0]]}
        insider, err = self._call(trades=trades)
        self.assertIsNone(err)
        self.assertEqual(insider["open_market_buy_count"], 2)
        self.assertEqual(insider["open_market_buy_value"], 57_000.0)
        self.assertEqual(insider["recent_row_count"], 2)

    def test_insider_same_amount_weeks_later_is_a_new_trade(self):
        trades = {"123": [["2026-09-01", "1", "S", 16_100.0], ["2026-10-15", "1", "S", 16_100.0]]}
        insider, err = self._call(trades=trades)
        self.assertIsNone(err)
        self.assertEqual(insider["open_market_sell_count"], 2)
        self.assertEqual(insider["open_market_sell_value"], 32_200.0)

    def test_insider_restatement_on_day_seven_still_counts_once(self):
        trades = {"123": [["2026-10-01", "1", "P", 9_000.0], ["2026-10-08", "1", "P", 9_000.0],
                          ["2026-10-09", "1", "P", 9_000.0]]}  # the third is 8 days after the first: a new trade
        insider, _ = self._call(trades=trades)
        self.assertEqual(insider["open_market_buy_count"], 2)
        self.assertEqual(insider["open_market_buy_value"], 18_000.0)

    def test_insider_identical_lines_of_one_filing_both_count_in_value(self):
        trades = {"123": [["2026-10-01", "1", "P", 5_000.0], ["2026-10-01", "1", "P", 5_000.0]]}
        insider, _ = self._call(trades=trades)
        self.assertEqual(insider["open_market_buy_count"], 1)
        self.assertEqual(insider["open_market_buy_value"], 10_000.0)

    def test_insider_share_class_symbol_finds_dash_cik(self):
        insider, err = openbb_adapter._fetch_insider_activity(
            "BRK.B", source=FakeSource(TRADES, ["2018-01-01", "2026-11-28"]), mapping={"BRK-B": "123"},
            today=date(2026, 12, 1))
        self.assertIsNone(err)
        self.assertEqual(insider["open_market_sell_count"], 2)

    def test_insider_no_trades_in_covered_window_is_a_known_zero(self):
        insider, err = self._call(trades={"123": [["2025-01-02", "1", "P", 5.0]]})
        self.assertIsNone(err)
        self.assertEqual(insider["recent_row_count"], 0)
        self.assertEqual(insider["open_market_buy_count"], 0)

    def test_insider_stale_index_is_unknown(self):
        insider, err = self._call(coverage=("2018-01-01", "2026-11-20"))
        self.assertEqual(insider, {})
        self.assertIn("stale", err)

    def test_insider_missing_index_is_unknown(self):
        insider, err = self._call(coverage=None)
        self.assertEqual(insider, {})
        self.assertIn("index", err)

    def test_insider_window_before_coverage_is_unknown(self):
        insider, err = self._call(coverage=("2026-09-01", "2026-11-28"))
        self.assertEqual(insider, {})
        self.assertIn("coverage", err)

    def test_insider_symbol_without_cik_is_unknown(self):
        insider, err = self._call(mapping={"XYZ": "9"})
        self.assertEqual(insider, {})
        self.assertIn("CIK", err)


class ResearchContextTests(unittest.TestCase):
    def test_research_context_partial_when_darkpool_missing(self):
        stats = {"short_percent_of_float": 0.05, "days_to_cover": 3.2}
        with mock.patch.object(openbb_adapter, "_set_session_credentials"), \
                mock.patch.object(openbb_adapter, "_fetch_share_statistics", return_value=(stats, None)), \
                mock.patch.object(openbb_adapter, "_fetch_insider_activity", return_value=({}, "stale")), \
                mock.patch.object(openbb_adapter, "_fetch_darkpool_otc", side_effect=AttributeError("no darkpool")):
            ctx = openbb_adapter.fetch_research_context("ABC", {"enabled": True})
        self.assertEqual(ctx["status"], "partial")
        self.assertTrue(any(e.startswith("darkpool_otc:") for e in ctx["errors"]))
        self.assertTrue(any(e.startswith("insider_trading:") for e in ctx["errors"]))
        self.assertIsNone(ctx["summary"]["darkpool_activity_ratio"])
        self.assertEqual(ctx["summary"]["short_percent_of_float"], 0.05)


class SummaryUnknownTests(unittest.TestCase):
    def test_summary_insider_fields_unknown_when_dataset_missing(self):
        summary, _notes = openbb_adapter._build_smart_money_summary({"short_percent_of_float": 0.05}, {}, {})
        for key in ("open_market_buy_count", "open_market_sell_count", "open_market_buy_value",
                    "open_market_sell_value", "net_open_market_value"):
            self.assertIsNone(summary[key], key)
        self.assertIsNone(summary["darkpool_activity_ratio"])
        self.assertEqual(summary["smart_money_signal"], "neutral")

    def test_summary_insider_known_zero_stays_zero(self):
        insider = {"open_market_buy_count": 0, "open_market_sell_count": 0, "open_market_buy_value": 0.0,
                   "open_market_sell_value": 0.0, "net_open_market_value": 0.0}
        summary, _ = openbb_adapter._build_smart_money_summary({}, insider, {})
        self.assertEqual(summary["open_market_buy_count"], 0)
        self.assertEqual(summary["net_open_market_value"], 0.0)

    def test_summary_insider_buying_scores_as_before(self):
        insider = {"open_market_buy_count": 2, "open_market_sell_count": 1, "open_market_buy_value": 60_000.0,
                   "open_market_sell_value": 25_000.0, "net_open_market_value": 35_000.0}
        summary, _ = openbb_adapter._build_smart_money_summary({}, insider, {})
        self.assertEqual(summary["smart_money_score"], 0.45)
        self.assertEqual(summary["smart_money_signal"], "bullish")


class CredentialsAndHistoryTests(unittest.TestCase):
    def test_set_session_credentials_skips_fields_the_installed_providers_lack(self):
        class Strict:
            def __setattr__(self, name, value):
                raise ValueError(f"no field {name}")

        fake = types.SimpleNamespace(obb=types.SimpleNamespace(user=types.SimpleNamespace(credentials=Strict())))
        with mock.patch.dict(sys.modules, {"openbb": fake}), \
                mock.patch.dict("os.environ", {"FMP_API_KEY": "x", "POLYGON_API_KEY": "y", "FRED_API_KEY": "z"}):
            openbb_adapter._set_session_credentials()  # must not raise

    def test_history_through_openbb_yfinance_is_refused_clearly(self):
        with mock.patch.dict(sys.modules, {"openbb": None}),                 mock.patch.object(openbb_adapter, "_set_session_credentials") as creds:
            with self.assertRaises(ValueError) as caught:
                openbb_adapter.fetch_equity_history("ABC", 30, {"openbb_provider": "yfinance"})
        self.assertIn("yfinance", str(caught.exception))
        creds.assert_not_called()


class InsiderInputsCacheTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.index = root / "sec_insider" / "insider_index.json.gz"
        self.index.parent.mkdir()
        self.tickers = root / "tickers.json"
        self.addCleanup(setattr, openbb_adapter, "_INSIDER_CACHE", None)
        openbb_adapter._INSIDER_CACHE = None

    def _write(self, coverage_end: str, ticker: str, stamp: int):
        import gzip
        import json
        import os
        self.index.write_bytes(gzip.compress(json.dumps(
            {"coverage": ["2018-01-01", coverage_end], "issuers": {}}).encode("utf-8")))
        self.tickers.write_text(json.dumps({"fields": ["cik", "name", "ticker", "exchange"],
                                            "data": [[123, "A", ticker, "NYSE"]]}), encoding="utf-8")
        for path in (self.index, self.tickers):
            os.utime(path, (stamp, stamp))

    def test_insider_inputs_cached_until_files_change(self):
        self._write("2026-11-20", "ABC", 1_700_000_000)
        source1, map1 = openbb_adapter._insider_inputs(self.index, self.tickers)
        source2, _ = openbb_adapter._insider_inputs(self.index, self.tickers)
        self.assertIs(source1, source2)
        self.assertIn("ABC", map1)
        self._write("2026-11-28", "XYZ", 1_700_000_500)
        source3, map3 = openbb_adapter._insider_inputs(self.index, self.tickers)
        self.assertIsNot(source1, source3)
        self.assertEqual(source3.coverage[1], "2026-11-28")
        self.assertIn("XYZ", map3)

    def test_insider_inputs_missing_index_is_unknown_not_an_exception(self):
        source, mapping = openbb_adapter._insider_inputs(self.index, self.tickers)
        self.assertIsNone(source.coverage)
        self.assertEqual(mapping, {})


if __name__ == "__main__":
    unittest.main()
