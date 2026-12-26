"""short_universe_lab.py: the short edge on the lab's stocks against the tradable ones (RULES_REVIEW section 47)."""
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

import daily_strategies as ds
import exit_lab
import short_review_lab as srl
import short_universe_lab as lab


class GroupTests(unittest.TestCase):
    def test_lab_and_tradable_filters_and_the_part_of_the_lab_outside_tradable(self):
        close = np.array([4.0, 6.0, 6.0, 2.0])
        dv20 = np.array([9e6, 3e6, 9e6, 9e6])
        dv60 = np.array([9e6, 3e6, 9e6, 9e6])
        got = lab.groups(close, dv20, dv60)
        self.assertEqual(got["lab"].tolist(), [True, True, True, False])
        self.assertEqual(got["tradable"].tolist(), [False, False, True, False])
        self.assertEqual(got["outside"].tolist(), [True, True, False, False])

    def test_an_unknown_volume_puts_a_session_in_no_group_that_needs_it(self):
        got = lab.groups(np.array([9.0]), np.array([np.nan]), np.array([np.nan]))
        self.assertFalse(any(mask[0] for mask in got.values()))


class ScanTests(unittest.TestCase):
    def test_signals_are_the_live_rule_with_the_result_from_the_next_open(self):
        days = pd.bdate_range("2023-01-02", periods=330)
        rng = np.random.default_rng(4)
        close = 50 * np.exp(np.cumsum(rng.normal(0, 0.03, 330)))
        opened = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, 0.03, 330))
        stock = pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) * 1.01,
                              "Low": np.minimum(opened, close) * 0.99, "Close": close, "Volume": 1e6}, index=days)
        spy = 400 * np.exp(np.cumsum(rng.normal(0, 0.01, 330)))
        market = pd.DataFrame({"Open": spy, "High": spy, "Low": spy, "Close": spy, "Volume": 1e8}, index=days)
        with tempfile.TemporaryDirectory() as folder:
            for name, frame in (("AAA", stock), ("SPY", market)):
                frame.rename_axis("Date").to_csv(Path(folder) / f"{name}.csv.gz")
            lab.start(folder)
            events, average = lab.scan_symbol("AAA")
        fades = events[events["strategy"] == "gap_fade"]
        score = ds.score_history("gap_fade", stock)["short"]
        self.assertEqual(sorted(fades["date"]), sorted(score.index[(score >= srl.SHORT_THRESHOLD)
                                                                   & (np.arange(330) >= 59)]))
        self.assertGreater(len(fades), 3)
        first = fades.iloc[0]
        i = int(first["i"])
        self.assertAlmostEqual(first["raw5"], -(close[i + 5] / opened[i + 1] - 1) * 100, places=3)
        self.assertAlmostEqual(average["tradable"][5][200], events_beta(stock, market, 200, 5), places=6)


def events_beta(stock, market, i, horizon):
    beta = srl.rolling_beta(stock["Close"].pct_change().to_numpy(), market["Close"].pct_change().to_numpy())
    return srl.short_outcomes(stock["Open"].to_numpy(), stock["Close"].to_numpy(), market["Open"].to_numpy(),
                              market["Close"].to_numpy(), beta, horizon)["beta"][i]


class EdgeTests(unittest.TestCase):
    DAYS = pd.to_datetime(["2024-01-02", "2024-01-03"])

    def baseline(self, stocks=300):
        def totals(first, second):
            return np.array([[first * stocks, second * stocks], [stocks, stocks]], dtype=float)
        return {"index": self.DAYS, "totals": {("tradable", 5): totals(0.5, 1.0), ("outside", 5): totals(2.0, 2.0)}}

    def events(self):
        return pd.DataFrame({"strategy": "s", "symbol": ["A", "B", "C", "A"], "i": [0, 0, 0, 1],
                             "date": self.DAYS[[0, 0, 0, 1]], "dv60": [50e6, 8e6, 3e6, 50e6], "beta5": [3.0, 1.0, 9.0, 7.0],
                             "tradable": [True, True, False, True], "outside": [False, False, True, False]})

    def test_the_edge_is_over_the_same_day_average_of_its_own_group_and_the_net_one_after_costs(self):
        inside = lab.edges(self.events(), self.baseline(), "tradable", 5)
        self.assertEqual(list(inside["symbol"]), ["A", "B"])  # A's second signal overlaps its open trade
        self.assertEqual(list(inside["edge"]), [2.5, 0.5])
        self.assertEqual([round(x, 2) for x in inside["net"]], [2.3, 0.0])
        self.assertEqual(list(lab.edges(self.events(), self.baseline(), "outside", 5)["edge"]), [7.0])

    def test_a_thin_day_has_no_average_and_so_no_edge(self):
        self.assertTrue(lab.edges(self.events(), self.baseline(stocks=50), "tradable", 5)["edge"].isna().all())

    def test_the_gap_between_the_groups_is_paired_by_session(self):
        first = pd.DataFrame({"date": self.DAYS[[0, 0, 1]], "edge": [4.0, 6.0, 100.0]})
        second = pd.DataFrame({"date": self.DAYS[[0]], "edge": [2.0]})
        self.assertEqual(lab.paired_gap(first, second).tolist(), [3.0])  # the second day has one group only


class CostTests(unittest.TestCase):
    def test_the_column_form_of_the_cost_is_the_review_labs_cost(self):
        volumes = np.array([1e6, 5e6, 19e6, 20e6, 9e8, np.nan])
        expected = [srl.round_trip_cost(v) for v in volumes]
        self.assertEqual([None if np.isnan(x) else x for x in lab.costs(volumes)], expected)


class VerdictTests(unittest.TestCase):
    def test_the_rule_written_before_the_run(self):
        self.assertEqual(lab.verdict({"mean": 0.8, "lo": 0.3, "hi": 1.3}, 0.01), "holds")
        self.assertEqual(lab.verdict({"mean": 0.1, "lo": -0.2, "hi": 0.4}, 1.0), "no useful edge")
        self.assertEqual(lab.verdict({"mean": -0.6, "lo": -1.0, "hi": -0.2}, 0.01), "no useful edge")
        self.assertEqual(lab.verdict({"mean": 0.4, "lo": -0.7, "hi": 1.5}, 0.9), "unproven")
        self.assertEqual(lab.verdict({"mean": 0.4, "lo": None, "hi": None}, 1.0), "unproven")

    def test_every_strategy_has_its_plan_and_its_claim_in_the_family(self):
        self.assertEqual({s for s, _ in lab.JUDGED}, set(lab.STRATEGIES))
        self.assertEqual(len(lab.JUDGED), 8)
        self.assertTrue(all(h in lab.HORIZONS for _, h in lab.JUDGED))


class CurveTests(unittest.TestCase):
    def test_only_signals_of_tradable_sessions_stay(self):
        days = pd.bdate_range("2024-01-01", periods=80)
        price = np.r_[np.full(70, 10.0), np.full(10, 4.0)]
        with tempfile.TemporaryDirectory() as folder:
            pd.DataFrame({"Open": price, "High": price, "Low": price, "Close": price, "Volume": 1e6},
                         index=days).rename_axis("Date").to_csv(Path(folder) / "AAA.csv.gz")
            signals = pd.DataFrame({"strategy": "s", "side": "short", "symbol": ["AAA", "AAA", "AAA", "GONE"],
                                    "date": [days[30], days[65], days[75], days[65]]})
            kept = signals[lab.tradable_mask(signals, Path(folder))]
        self.assertEqual(kept["date"].tolist(), [days[65]])  # day 30: no 60-day median yet; day 75: under $5

    def test_the_sample_is_the_exit_labs_and_the_filter_sits_before_the_cut(self):
        days = pd.bdate_range("2024-01-01", periods=90)
        signals = pd.DataFrame({"strategy": "s", "side": ["short", "long"] * 45, "symbol": "AAA", "date": days})
        live = signals.sample(frac=1.0, random_state=7).groupby(["strategy", "side"]).head(5)
        got = lab.sample(signals, 7, 5)
        self.assertEqual(got["date"].tolist(), live["date"].tolist())
        late = signals["date"] >= days[60]
        kept = lab.sample(signals, 7, 5, late)
        self.assertEqual(len(kept), 10)  # still five a side, all of them inside the filter
        self.assertTrue((kept["date"] >= days[60]).all())

    def test_the_fast_replay_gives_exactly_the_exit_labs_rows(self):
        days = pd.bdate_range("2023-01-02", periods=200)
        rng = np.random.default_rng(9)
        with tempfile.TemporaryDirectory() as folder:
            for name in ("SPY", "AAA", "BBB"):
                close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, 200)))
                frame = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                                      "Volume": 1e6}, index=days)
                if name == "BBB":
                    frame = frame.drop(days[50:60])
                if name == "SPY":
                    frame = frame.drop(days[120])  # an unknown benchmark day gives no row, in both
                frame.rename_axis("Date").to_csv(Path(folder) / f"{name}.csv.gz")
            picks = rng.integers(0, 200, 60)  # with sessions before the ATR exists and too near the end
            signals = pd.DataFrame({"strategy": "s", "side": np.where(np.arange(60) % 3, "short", "long"),
                                    "symbol": np.where(np.arange(60) % 2, "AAA", "BBB"), "date": days[picks]})
            slow = exit_lab.collect(signals, Path(folder), seed=6, classes=exit_lab.HORIZONS, rules=("fixed",))
            fast = lab.replays(signals, Path(folder), seed=6)
        keys = ["kind", "class", "symbol", "side", "date", "result"]
        slow, fast = (f.sort_values(keys).reset_index(drop=True)[list(slow.columns)] for f in (slow, fast))
        self.assertGreater(len(slow), 500)
        pd.testing.assert_frame_equal(slow, fast, check_dtype=False, rtol=1e-12)

    def test_the_decision_is_read_through_the_traders_own_rule(self):
        def entry(sessions, edge, verdict):
            return {"strategy": "gap_fade", "side": "short", "class": f"s{sessions}", "rule": "fixed", "n": 9,
                    "edge_vs_random_pct": edge, "edge_verdict": verdict, "edge_ci": [0, 1], "years": 5,
                    "years_positive": 5}
        report = {"horizons": {"s5": 5, "s20": 20},
                  "results": [entry(5, 2.0, "edge"), entry(20, 3.0, "edge")]}
        self.assertEqual(lab.decided(report, "gap_fade"), 5)
        report["results"][0]["edge_verdict"] = "no clear edge"
        self.assertEqual(lab.decided(report, "gap_fade"), 20)
        self.assertIsNone(lab.decided(report, "momentum_12_1"))  # same day


if __name__ == "__main__":
    unittest.main()
