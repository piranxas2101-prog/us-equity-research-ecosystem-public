"""Babis's scan when Yahoo refuses (debug check 2026-12-27): an unanswered get_info is recorded, never silent.

The values stay unknown and the rules do not change: a company whose coverage falls below the minimum is still left
out, but the run now says that Yahoo failed for it, so a night of refusals cannot shrink the list unseen."""
from __future__ import annotations

import json
from pathlib import Path
import unittest
from unittest import mock

import pandas as pd

import us_equity_monitor as monitor

ROOT = Path(__file__).resolve().parents[1]
INFO = {"marketCap": 2e9, "totalRevenue": 1e9, "grossMargins": .4, "operatingMargins": .15, "profitMargins": .1,
        "revenueGrowth": .08, "earningsGrowth": .1, "returnOnEquity": .15, "returnOnAssets": .07, "trailingPE": 18,
        "forwardPE": 15, "priceToSalesTrailing12Months": 2, "priceToBook": 3, "pegRatio": 1.5, "totalCash": 3e8,
        "totalDebt": 2e8, "debtToEquity": 40, "freeCashflow": 1e8, "operatingCashflow": 1.5e8, "currentRatio": 1.8,
        "quickRatio": 1.2, "sharesOutstanding": 1e8, "netIncomeToCommon": 1e8, "currentPrice": 20}


class YahooRefusalTests(unittest.TestCase):
    def scan(self, refuse: set[str]) -> dict:
        config = json.loads((ROOT / "scanner_config.json").read_text(encoding="utf-8-sig"))
        rules = config.get("fundamental_rules") or (config.get("scan") or {}).get("fundamental_rules") or []

        class Ticker:
            fast_info: dict = {}
            news: list = []

            def __init__(self, symbol):
                self.symbol = symbol

            def get_info(self):
                if self.symbol in refuse:
                    raise RuntimeError("Too Many Requests. Rate limited. Try after a while.")
                return dict(INFO)

        def history(symbol, *args, **kwargs):
            days = pd.date_range("2026-01-01", periods=260, freq="D")
            return pd.DataFrame({c: [20.0] * 260 for c in ("Open", "High", "Low", "Close", "Volume")}, index=days), "alpaca", []

        with mock.patch.object(monitor, "fetch_sec_recent_filings", return_value=[]), \
                mock.patch.object(monitor, "fetch_history_with_routing", side_effect=history), \
                mock.patch.object(monitor.yf, "Ticker", Ticker), \
                mock.patch.object(monitor, "fetch_fred_macro_context", return_value={}):
            return monitor.scan_market_core(
                symbols=["AAA", "BBB", "CCC"], lookback_days=30, min_history_days=5, max_price=None,
                min_composite_score=None, min_fundamental_coverage=50.0, ma_rules=[], fundamental_rules=rules,
                ma_weight=0.0, fundamental_weight=1.0, data_sources_cfg={})

    def test_a_refused_get_info_is_counted_and_named_at_the_exclusion(self) -> None:
        payload = self.scan({"BBB", "CCC"})
        summary = payload["runtime_summary"]
        self.assertEqual(summary["fundamentals_provider_errors"], 2)
        self.assertEqual(summary["coverage_exclusions_after_provider_error"], ["BBB", "CCC"])
        self.assertEqual(payload["excluded_tickers"], {"BBB": "below_min_fundamental_coverage",
                                                        "CCC": "below_min_fundamental_coverage"})  # rules unchanged
        self.assertEqual([r["symbol"] for r in payload["results"]], ["AAA"])

    def test_a_quiet_night_says_zero(self) -> None:
        summary = self.scan(set())["runtime_summary"]
        self.assertEqual((summary["fundamentals_provider_errors"], summary["coverage_exclusions_after_provider_error"]),
                         (0, []))

    def test_the_snapshot_says_why_its_fields_are_empty(self) -> None:
        class Refusing:
            fast_info: dict = {}
            news: list = []

            def __init__(self, symbol):
                pass

            def get_info(self):
                raise RuntimeError("Too Many Requests")

        days = pd.date_range("2026-01-01", periods=260, freq="D")
        frame = pd.DataFrame({c: [20.0] * 260 for c in ("Open", "High", "Low", "Close", "Volume")}, index=days)
        with mock.patch.object(monitor, "fetch_history_with_routing", return_value=(frame, "alpaca", [])), \
                mock.patch.object(monitor.yf, "Ticker", Refusing), \
                mock.patch.object(monitor, "fetch_sec_recent_filings", return_value=[]):
            snapshot = monitor.fetch_snapshot("AAA", 30, 5, data_sources_cfg={})
        source = snapshot["source_base"]["fundamentals_source"]
        self.assertEqual((source["source"], source["status"]), ("yfinance", "provider_error"))
        self.assertIn("Too Many Requests", source["detail"])


if __name__ == "__main__":
    unittest.main()
