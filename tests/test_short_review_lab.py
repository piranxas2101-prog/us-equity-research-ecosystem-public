"""short_review_lab.py: the arithmetic of the review of two Yankos shorts (RULES_REVIEW), on small made-up series."""
import math
import unittest

import numpy as np
import pandas as pd

import short_review_lab as lab


class OutcomeTests(unittest.TestCase):
    def setUp(self):
        self.o = np.array([100.0, 100.0, 90.0, 80.0])
        self.c = np.array([100.0, 95.0, 85.0, 110.0])
        self.so = np.array([400.0, 400.0, 404.0, 408.0])
        self.sc = np.array([400.0, 404.0, 408.0, 416.0])

    def test_short_enters_at_the_next_open_and_leaves_at_the_close_of_session_h(self):
        out = lab.short_outcomes(self.o, self.c, self.so, self.sc, np.full(4, 2.0), 2)
        self.assertAlmostEqual(out["raw"][0], 15.0)            # 100 -> 85
        self.assertAlmostEqual(out["spy"][0], 15.0 + 2.0)      # a short's benchmark is short SPY: +2%
        self.assertAlmostEqual(out["beta"][0], 15.0 + 2 * 2.0)

    def test_one_session_is_open_to_close_of_the_entry_session(self):
        out = lab.short_outcomes(self.o, self.c, self.so, self.sc, np.full(4, 1.0), 1)
        self.assertAlmostEqual(out["raw"][0], 5.0)

    def test_no_future_bar_or_beta_is_unknown_never_zero(self):
        out = lab.short_outcomes(self.o, self.c, self.so, self.sc, np.array([np.nan, 1, 1, 1.0]), 2)
        self.assertTrue(np.isnan(out["beta"][0]))
        self.assertAlmostEqual(out["raw"][0], 15.0)
        self.assertTrue(np.isnan(out["raw"][2]) and np.isnan(out["raw"][3]))


class BetaTests(unittest.TestCase):
    def test_beta_uses_only_returns_up_to_the_signal_and_needs_120(self):
        rng = np.random.default_rng(1)
        market = rng.normal(0, 1, 300)
        stock = 1.5 * market
        stock[251:] = -9 * market[251:]  # the future differs
        beta = lab.rolling_beta(stock, market)
        self.assertAlmostEqual(beta[250], 1.5)
        self.assertTrue(np.isnan(beta[100]))


class LiveExitTests(unittest.TestCase):
    def test_widening_stop_closes_a_short_at_the_stop(self):
        o = np.array([100.0, 100, 100]); h = np.array([101.0, 120, 100]); c = np.array([100.0, 100, 100])
        price, held, why = lab.live_exit(o, h, c, 0, 3, 5.0, set())
        self.assertEqual((held, why), (2, "stop"))
        self.assertAlmostEqual(price, 100 * (1 + 0.055 * math.sqrt(2)))

    def test_an_open_beyond_the_stop_fills_at_the_open(self):
        o = np.array([100.0, 130, 100]); h = np.array([101.0, 131, 100]); c = np.array([100.0, 130, 100])
        self.assertEqual(lab.live_exit(o, h, c, 0, 3, 5.0, set()), (130.0, 2, "stop"))

    def test_market_shock_closes_at_that_close_and_the_horizon_ends_the_rest(self):
        flat = np.full(4, 100.0)
        self.assertEqual(lab.live_exit(flat, flat, flat, 0, 4, 5.0, {1})[1:], (2, "market_shock"))
        self.assertEqual(lab.live_exit(flat, flat, flat, 0, 4, 5.0, set())[1:], (4, "horizon"))

    def test_an_unfinished_window_is_unknown(self):
        flat = np.full(3, 100.0)
        self.assertIsNone(lab.live_exit(flat, flat, flat, 0, 4, 5.0, set()))


class SampleTests(unittest.TestCase):
    def test_a_repeated_signal_waits_until_the_earlier_trade_has_closed(self):
        keep = lab.non_overlapping(["A", "A", "A", "B"], [10, 12, 15, 11], 5)
        self.assertEqual(list(keep), [True, False, True, True])

    def test_block_bootstrap_is_wider_when_neighbouring_sessions_move_together(self):
        rng = np.random.default_rng(3)
        steps = np.repeat(rng.normal(0, 1, 40), 10)
        one = lab.block_test(steps, block=1)
        many = lab.block_test(steps, block=20)
        self.assertGreater(many["hi"] - many["lo"], 2 * (one["hi"] - one["lo"]))

    def test_too_few_blocks_give_no_interval(self):
        self.assertIsNone(lab.block_test(np.ones(30), block=20)["p"])

    def test_holm(self):
        self.assertEqual([round(p, 3) for p in lab.holm([0.01, 0.04, 0.03])], [0.03, 0.06, 0.06])


class CostTests(unittest.TestCase):
    def test_thin_stocks_cost_more_and_an_unknown_volume_has_no_cost(self):
        self.assertLess(lab.round_trip_cost(50e6), lab.round_trip_cost(8e6))
        self.assertLess(lab.round_trip_cost(8e6), lab.round_trip_cost(3e6))
        self.assertIsNone(lab.round_trip_cost(None))

    def test_break_even_borrow_fee_is_yearly(self):
        self.assertAlmostEqual(lab.break_even_fee(1.0, 21), 12.0)
        self.assertEqual(lab.break_even_fee(-1.0, 21), 0.0)


class SplitTests(unittest.TestCase):
    def test_a_reverse_split_not_adjusted_in_the_store_is_flagged(self):
        o = np.array([1.0, 1.0, 20.1, 20.0]); c = np.array([1.0, 1.0, 20.0, 20.0])
        self.assertEqual(list(lab.split_like(o, c)), [False, False, True, False])

    def test_an_ordinary_big_gap_is_not(self):
        o = np.array([10.0, 14.0]); c = np.array([10.0, 14.0])
        self.assertFalse(lab.split_like(o, c).any())


class ReportTests(unittest.TestCase):
    def events(self):
        days = pd.to_datetime(["2024-01-02", "2024-01-02", "2024-01-03"])
        return pd.DataFrame({"strategy": "s", "symbol": ["A", "B", "A"], "i": [0, 0, 1], "date": days,
                             "dv60": [50e6, 8e6, np.nan], "lab": True, "tradable": [True, True, False],
                             "beta5": [3.0, 1.0, 9.0], "own_tradable5": [1.0, 0.0, 0.0]})

    def baseline(self, stocks=300):
        sums = np.array([[0.5 * stocks, 1.0 * stocks], [stocks, stocks]], dtype=float)
        return {"index": pd.to_datetime(["2024-01-02", "2024-01-03"]), "totals": {("tradable", 5): sums}}

    def test_edges_subtract_the_same_day_and_the_same_stock_average_and_the_cost(self):
        cell = lab.with_edges(self.events(), self.baseline(), "tradable", 5)
        self.assertEqual(list(cell["symbol"]), ["A", "B"])  # the third is outside the universe
        self.assertEqual(list(cell["edge_day"]), [2.5, 0.5])
        self.assertEqual(list(cell["edge_own"]), [2.0, 1.0])
        self.assertEqual([round(x, 2) for x in cell["net_edge_day"]], [2.3, 0.0])

    def test_a_thin_day_has_no_same_day_average(self):
        cell = lab.with_edges(self.events(), self.baseline(stocks=50), "tradable", 5)
        self.assertTrue(cell["edge_day"].isna().all())

    def test_a_day_with_many_signals_counts_once(self):
        cell = pd.DataFrame({"date": pd.to_datetime(["2024-01-02"] * 3 + ["2024-01-03"]), "x": [1.0, 1.0, 1.0, 5.0]})
        self.assertEqual(lab.per_session(cell, "x").tolist(), [1.0, 5.0])

    def test_a_signal_without_a_result_is_counted_as_unknown(self):
        cell = pd.DataFrame({"date": pd.to_datetime(["2024-01-02", "2024-01-03"]), "x": [1.0, np.nan]})
        self.assertEqual(lab.per_session(cell, "x").tolist(), [1.0])


if __name__ == "__main__":
    unittest.main()
