"""Babis's SEC requests in a line of their own: same answers in the same places, one request at a time (owner 2026-12-16)."""
from __future__ import annotations

import threading
import time
import unittest
from unittest import mock

import pandas as pd

from sec_lane import SecLane, switched_on
import us_equity_monitor as monitor


class LaneTests(unittest.TestCase):
    def lane(self, fetch, symbols, ahead=3) -> SecLane:
        lane = SecLane(fetch, symbols, ahead=ahead)
        self.addCleanup(lane.close)
        return lane

    def test_the_answers_belong_to_their_symbols_and_each_is_asked_once_in_order(self) -> None:
        asked = []
        symbols = [f"S{i}" for i in range(12)]
        lane = self.lane(lambda s: asked.append(s) or f"filings of {s}", symbols)
        got = []
        for symbol in symbols:
            lane.prepare(symbol)
            got.append(lane.get(symbol))
        self.assertEqual(got, [f"filings of {s}" for s in symbols])
        self.assertEqual(asked, symbols)

    def test_never_two_requests_at_the_same_time(self) -> None:
        running, most = [], []

        def fetch(symbol):
            running.append(symbol)
            most.append(len(running))
            time.sleep(0.005)
            running.remove(symbol)

        symbols = [f"S{i}" for i in range(10)]
        lane = self.lane(fetch, symbols)
        for symbol in symbols:
            lane.prepare(symbol)
            lane.get(symbol)
        self.assertEqual(max(most), 1)

    def test_an_error_comes_at_the_turn_of_its_symbol(self) -> None:
        def fetch(symbol):
            if symbol == "BAD":
                raise ValueError("no SEC identity")
            return [symbol]

        lane = self.lane(fetch, ["A", "BAD", "C"])
        lane.prepare("A")
        self.assertEqual(lane.get("A"), ["A"])
        lane.prepare("BAD")
        with self.assertRaisesRegex(ValueError, "no SEC identity"):
            lane.get("BAD")
        self.assertEqual(lane.get("C"), ["C"])

    def test_it_works_only_a_little_ahead_and_forgets_what_was_skipped(self) -> None:
        asked = []
        symbols = [f"S{i}" for i in range(30)]
        lane = self.lane(lambda s: asked.append(s) or s, symbols, ahead=2)
        lane.prepare("S0")
        lane.get("S0")
        for symbol in symbols[1:20]:  # no prices for these: their turn passes without asking for the answer
            lane.prepare(symbol)
        self.assertEqual(lane.get("S19"), "S19")
        self.assertLessEqual(len(lane.waiting), 3)
        self.assertNotIn("S25", asked)

    def test_a_symbol_outside_the_list_is_asked_too(self) -> None:
        self.assertEqual(self.lane(str.lower, ["A"]).get("NEW"), "new")

    def test_closing_drops_the_waiting_requests(self) -> None:
        gate, asked = threading.Event(), []
        lane = SecLane(lambda s: asked.append(s) or gate.wait(5), [f"S{i}" for i in range(9)], ahead=8)
        lane.prepare("S0")
        lane.close()
        gate.set()
        time.sleep(0.05)
        self.assertLessEqual(len(asked), 1)


class SwitchTests(unittest.TestCase):
    def test_only_the_word_on_switches_it_on(self) -> None:
        for value, expected in ((None, False), ("off", False), ("ON", True), (True, False), ("shadow", False)):
            with self.subTest(value):
                self.assertEqual(switched_on({"pipeline": {"stage1_sec_lane": value}}), expected)
        self.assertFalse(switched_on({}))


class ScanTests(unittest.TestCase):
    """The whole scan with and without the lane gives the same result."""

    def scan(self, lane: bool) -> tuple[dict, list[str]]:
        symbols = [f"T{i:02d}" for i in range(15)] + ["FUND", "NOPRICE"]
        routes = {"FUND": {"ticker": "FUND", "company_fundamental_eligible": False}}
        asked: list[str] = []

        def filings(symbol, cfg):
            asked.append(symbol)
            if symbol == "T03":
                raise RuntimeError("SEC 503")
            return [{"form": "10-Q", "filing_date": "2026-12-01", "url": symbol}]

        def history(symbol, *args, **kwargs):
            if symbol == "NOPRICE":
                raise monitor.MarketDataCollectionError("none", code="all_providers_exhausted", attempts=[], retryable=True,
                                                        details={})
            days = pd.date_range("2026-01-01", periods=230, freq="D")
            return pd.DataFrame({c: [10.0] * 230 for c in ("Open", "High", "Low", "Close", "Volume")}, index=days), "test", []

        ticker = mock.Mock(get_info=lambda: {"longName": "x"}, fast_info={}, news=[])
        with mock.patch.object(monitor, "fetch_sec_recent_filings", side_effect=filings), \
                mock.patch.object(monitor, "fetch_history_with_routing", side_effect=history), \
                mock.patch.object(monitor.yf, "Ticker", return_value=ticker), \
                mock.patch.object(monitor, "fetch_fred_macro_context", return_value={}):
            payload = monitor.scan_market_core(
                symbols=symbols, lookback_days=30, min_history_days=5, max_price=None, min_composite_score=None,
                min_fundamental_coverage=None, ma_rules=[], fundamental_rules=[], ma_weight=0.0, fundamental_weight=1.0,
                data_sources_cfg={}, symbol_routes=routes, **({"sec_lane": True} if lane else {}))
        return payload, asked

    def test_the_lane_changes_nothing_in_the_result(self) -> None:
        plain, asked_plain = self.scan(lane=False)
        laned, asked_laned = self.scan(lane=True)

        def view(payload):
            return [(r["symbol"], r["sec_recent_filings"], r["source_base"]["sec_filings_error"]) for r in payload["results"]]

        self.assertEqual(view(laned), view(plain))
        self.assertEqual([e.get("symbol") or e.get("ticker") for e in laned["errors"]],
                         [e.get("symbol") or e.get("ticker") for e in plain["errors"]])
        self.assertEqual(len(view(plain)), 15)
        self.assertNotIn("FUND", asked_laned)  # not a company: the SEC is not asked for it
        self.assertEqual([s for s in asked_laned if s != "NOPRICE"], asked_plain)
        self.assertEqual(monitor.SEC_MIN_INTERVAL_SECONDS, 0.0)  # the pacing of the lane ends with the scan


if __name__ == "__main__":
    unittest.main()
