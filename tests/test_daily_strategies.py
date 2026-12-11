"""Daily-bar strategies, the trader bridge and the price store: rules fire where they should, never on missing data."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import tempfile
import unittest

import numpy as np
import pandas as pd

import daily_strategies as ds
import price_history_store as phs
import strategy_signals


def bars(closes, *, volume=1_000_000, opens=None, highs=None, lows=None, start="2024-01-02"):
    index = pd.bdate_range(start, periods=len(closes))
    closes = np.asarray(closes, dtype=float)
    opens = closes if opens is None else np.asarray(opens, dtype=float)
    highs = np.maximum(opens, closes) * 1.005 if highs is None else np.asarray(highs, dtype=float)
    lows = np.minimum(opens, closes) * 0.995 if lows is None else np.asarray(lows, dtype=float)
    vol = np.full(len(closes), float(volume)) if np.isscalar(volume) else np.asarray(volume, dtype=float)
    return pd.DataFrame({"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vol}, index=index)


class StrategyRuleTests(unittest.TestCase):
    def test_momentum_fires_long_in_a_steady_uptrend_and_not_without_history(self):
        trend = bars(100 * np.cumprod(np.full(300, 1.0015)))
        self.assertGreaterEqual(ds.score_latest("momentum_12_1", trend)["long_score"], 7.25)
        self.assertIsNone(ds.score_latest("momentum_12_1", trend.iloc[:100]))  # too short: no judgement

    def test_rsi2_buys_a_sharp_dip_inside_an_uptrend(self):
        closes = list(100 * np.cumprod(np.full(250, 1.002))) + [None] * 0
        closes[-3:] = [closes[-4] * 0.97, closes[-4] * 0.94, closes[-4] * 0.92]
        self.assertGreaterEqual(ds.score_latest("rsi2_mean_reversion", bars(closes))["long_score"], 7.25)

    def test_failed_breakdown_needs_a_close_back_above_the_old_low(self):
        closes = np.full(80, 50.0)
        frame = bars(closes)
        frame.iloc[-1, frame.columns.get_loc("Low")] = 45.0   # undercut the 20-day low intraday
        frame.iloc[-1, frame.columns.get_loc("High")] = 50.6
        frame.iloc[-1, frame.columns.get_loc("Close")] = 50.4  # closed back near the high
        self.assertGreaterEqual(ds.score_latest("failed_breakdown_reclaim", frame)["long_score"], 7.25)
        frame.iloc[-1, frame.columns.get_loc("Close")] = 45.5  # stayed broken: no signal
        self.assertEqual(ds.score_latest("failed_breakdown_reclaim", frame)["long_score"], 0.0)

    def test_gap_continuation_and_gap_fade_read_the_same_gap_differently(self):
        closes = list(np.full(80, 20.0))
        opens = list(closes)
        volume = list(np.full(80, 1e6))
        opens[-1], closes[-1], volume[-1] = 22.0, 22.8, 3e6   # +10% gap that held on 3x volume
        held = bars(closes, opens=opens, volume=volume)
        self.assertGreaterEqual(ds.score_latest("gap_continuation", held)["long_score"], 7.25)
        self.assertEqual(ds.score_latest("gap_fade", held)["short_score"], 0.0)
        closes[-1] = 20.4                                       # the same gap faded into the close
        faded = bars(closes, opens=opens, volume=volume, highs=[c * 1.005 for c in opens])
        self.assertGreaterEqual(ds.score_latest("gap_fade", faded)["short_score"], 7.35)

    def test_long_only_strategies_never_score_a_short(self):
        frame = bars(100 * np.cumprod(np.full(300, 0.998)))
        for name in ("high_52w_breakout", "failed_breakdown_reclaim"):
            self.assertEqual(ds.score_history(name, frame)["short"].max(), 0.0)

    def test_every_strategy_belongs_to_a_trader_and_intraday_ones_are_kept_apart(self):
        for strategy in ds.STRATEGIES.values():
            self.assertIn(strategy.trader, ("yankos", "periklis"))
        self.assertFalse(set(ds.INTRADAY_ONLY) & set(ds.STRATEGIES))


class TraderBridgeTests(unittest.TestCase):
    def test_a_current_history_is_scored_and_a_missing_one_is_stated(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            history = bars(100 * np.cumprod(np.full(300, 1.0015)), start="2025-08-01")
            history.index.name = "Date"
            history.to_csv(folder / "ABC.csv.gz", compression="gzip")
            today = history.index.max().date()
            playbook = strategy_signals.playbooks_for("periklis")[0]
            scored = strategy_signals.score({**playbook, "name": "momentum_12_1"}, {"ticker": "ABC"},
                                            directory=folder, today=today)
            self.assertGreaterEqual(scored.long_score, 7.25)
            self.assertEqual(scored.meta["strategy_session"], str(today))
            missing = strategy_signals.score({"name": "momentum_12_1"}, {"ticker": "XYZ"}, directory=folder, today=today)
            self.assertEqual((missing.long_score, missing.short_score), (0.0, 0.0))
            self.assertIn("cannot be judged", missing.long_rationale[0])
            stale = strategy_signals.score({"name": "momentum_12_1"}, {"ticker": "ABC"}, directory=folder,
                                           today=date(today.year + 1, 1, 15))
            self.assertEqual(stale.long_score, 0.0)

    def _store_ending(self, folder: Path, last: str) -> None:
        index = pd.bdate_range(end=last, periods=300)
        history = bars(100 * np.cumprod(np.full(300, 1.0015)))
        history.index = index
        history.index.name = "Date"
        history.to_csv(folder / "ABC.csv.gz", compression="gzip")

    def _score_at(self, folder: Path, athens: str):
        moment = datetime.fromisoformat(athens).replace(tzinfo=ZoneInfo("Europe/Athens"))
        return strategy_signals.score({"name": "momentum_12_1"}, {"ticker": "ABC"}, directory=folder, now=moment)

    def test_prices_one_session_behind_are_not_scored(self):
        # 2026-11-25 nightly (00:38 Athens = 17:38 New York on Tuesday 11/24): Yahoo had no close for 11/24, the store
        # ended on Monday 11/23 and every daily strategy scored Monday's bar as if it were Tuesday's
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self._store_ending(folder, "2026-11-23")
            stale = self._score_at(folder, "2026-11-25T00:38:16")
            self.assertEqual((stale.long_score, stale.short_score), (0.0, 0.0))
            self.assertIsNone(stale.meta["strategy_session"])
            self.assertTrue(stale.meta["strategy_stale_prices"])
            self.assertEqual(stale.meta["strategy_expected_session"], "2026-11-24")
            self.assertIn("2026-11-23", stale.long_rationale[0])
            self.assertIn("2026-11-24", stale.short_rationale[0])
            self._store_ending(folder, "2026-11-24")
            current = self._score_at(folder, "2026-11-25T00:38:16")
            self.assertEqual(current.meta["strategy_session"], "2026-11-24")
            self.assertFalse(current.meta["strategy_stale_prices"])
            self.assertGreaterEqual(current.long_score, 7.25)

    def test_weekends_holidays_and_the_hours_before_the_close_are_not_stale(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            cases = (("2026-11-20", "2026-11-23T00:37:29"),   # Monday night run: Friday is the last session
                     ("2026-11-25", "2026-11-27T00:39:36"),   # Thanksgiving 11/26: Wednesday is the last session
                     ("2026-11-23", "2026-11-24T15:00:03"))   # pre-open on Tuesday: Monday is the last closed one
            for last, athens in cases:
                with self.subTest(last=last, at=athens):
                    self._store_ending(folder, last)
                    scored = self._score_at(folder, athens)
                    self.assertEqual(scored.meta["strategy_session"], last)
                    self.assertEqual(scored.meta["strategy_expected_session"], last)

    def test_a_bar_of_a_session_not_yet_closed_is_not_scored(self):
        # code review 2026-12-11: the fallback runs until 14:00 New York; yfinance then hands over the half bar of the
        # running session, and the strategy scored it as if it were closed
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self._store_ending(folder, "2026-11-24")
            scored = self._score_at(folder, "2026-11-24T20:00:00")  # 13:00 New York on Tuesday
            self.assertEqual(scored.meta["strategy_expected_session"], "2026-11-23")
            self.assertEqual(scored.meta["strategy_session"], "2026-11-23")

    def test_playbook_entries_split_the_strategies_between_the_traders(self):
        names = {p["name"] for p in strategy_signals.playbooks_for("yankos")} | {
            p["name"] for p in strategy_signals.playbooks_for("periklis")}
        self.assertEqual(names, set(ds.STRATEGIES))


class PriceStoreTests(unittest.TestCase):
    def test_new_days_are_merged_and_a_split_triggers_a_full_refetch(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            first = bars([10.0, 10.5, 11.0], start="2026-10-01")
            calls = []

            def download(symbols, start):
                calls.append(start)
                return {"ABC": first if len(calls) == 1 else bars([5.0, 5.25, 5.5, 5.6], start="2026-10-01")}

            # retry=False: this test counts the downloads (the second read is tested on its own below)
            phs.update(["ABC"], folder, today=date(2026, 10, 8), download=download, pause=0, progress=lambda _m: None,
                       retry=False)
            self.assertEqual(len(phs.load("ABC", folder)), 3)
            status = phs.update(["ABC"], folder, today=date(2026, 10, 12), download=download, pause=0,
                                progress=lambda _m: None, retry=False)
            stored = phs.load("ABC", folder)
            self.assertEqual(status["counts"].get("refetched_after_split"), 1)  # halved prices: a 2-for-1 split
            self.assertAlmostEqual(float(stored["Close"].iloc[0]), 5.0)


    def test_a_session_not_yet_closed_is_not_stored(self):
        # code review 2026-12-11: a run inside the session stored its half bar, and the skip rule kept it there
        moment = datetime(2026, 11, 24, 13, 0, tzinfo=ZoneInfo("America/New_York"))
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            calls = []

            def download(symbols, start):
                calls.append(list(symbols))
                return {"ABC": bars([10.0, 10.5, 11.0], start="2026-11-20")}  # 11/20, 11/23 and the running 11/24

            status = phs.update(["ABC"], folder, now=moment, download=download, pause=0, progress=lambda _m: None)
            self.assertEqual(str(phs.load("ABC", folder).index.max().date()), "2026-11-23")
            self.assertEqual((status["last_closed_session"], status["behind_last_closed"]), ("2026-11-23", 0))
            phs.update(["ABC"], folder, now=moment, download=download, pause=0, progress=lambda _m: None)
            self.assertEqual(len(calls), 1)  # it already reaches the last closed session: nothing to read

    def test_symbols_short_of_the_last_closed_session_are_read_again_and_counted(self):
        # code review 2026-12-11: on the nights Yahoo answered without the last close every daily strategy came out
        # 0/0 and only each signal's payload said why
        moment = datetime(2026, 11, 25, 0, 38, tzinfo=ZoneInfo("Europe/Athens"))  # Tuesday 11/24 evening in New York
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            calls = []

            def download(symbols, start):
                calls.append(sorted(symbols))
                return {"ABC": bars([10.0, 10.5, 11.0], start="2026-11-20"),  # through 11/24
                        "XYZ": bars([20.0, 20.5], start="2026-11-20")}        # Yahoo without 11/24

            status = phs.update(["ABC", "XYZ"], folder, now=moment, download=download, pause=0,
                                progress=lambda _m: None)
            self.assertEqual(calls, [["ABC", "XYZ"], ["XYZ"]])  # one second read, for the one behind only
            self.assertEqual((status["last_closed_session"], status["behind_last_closed"], status["behind"]),
                             ("2026-11-24", 1, ["XYZ"]))
            self.assertEqual(status["counts"]["retried"], 1)


if __name__ == "__main__":
    unittest.main()
