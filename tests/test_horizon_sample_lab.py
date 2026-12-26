"""Horizon sample lab: the fast rebuild is the exit lab's curve, and its designs do what the protocol says."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

import exit_lab
import horizon_sample_lab as lab

SESSIONS = pd.bdate_range("2024-01-02", periods=500)


def store(directory: Path) -> pd.DataFrame:
    """A small store (one stock with a hole, one too short, one absent) and its signals."""
    rng = np.random.default_rng(3)
    for name, sessions in {"SPY": SESSIONS, "AAA": SESSIONS, "B.B": SESSIONS[60:], "CCC": SESSIONS.delete(range(200, 210)),
                           "SHORT": SESSIONS[:50]}.items():
        close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, len(sessions))))
        frame = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1e6},
                             index=pd.Index(sessions, name="Date"))
        frame.to_csv(lab.phs._path(directory, name))
    rows = [(strategy, symbol, day, side) for strategy in ("gap_fade", "rsi2_mean_reversion") for side in ("long", "short")
            for symbol in ("AAA", "B.B", "CCC", "SHORT", "ABSENT", "NA") for day in SESSIONS[rng.random(len(SESSIONS)) < 0.5]]
    return pd.DataFrame(rows, columns=["strategy", "symbol", "date", "side"])


class CurveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        root = Path(cls.temporary.name)
        cls.prices, cls.out = root / "prices", root / "out"
        cls.prices.mkdir()
        cls.signals = store(cls.prices)
        cls.signals.to_csv(root / "signals.csv", index=False)
        lab.prepare(cls.prices, [root / "signals.csv"], cls.out, workers=1)
        cls.data = lab.load(cls.out)
        cls.addClassCleanup(cls.data.clear)  # lets go of the mapped file before the folder is deleted

    def tearDown(self):
        self.assertIsNone(self.data["last_row"])  # no test changes the shared arrays

    def slow(self, signals: pd.DataFrame, prices: Path, size: int) -> list[dict]:
        signals = signals.assign(symbol=signals["symbol"].replace("NA", np.nan))  # as exit_lab.main reads the file
        sampled = signals.sample(frac=1.0, random_state=7).groupby(["strategy", "side"]).head(size)
        with mock.patch.object(exit_lab, "rng", np.random.default_rng(11)):
            return exit_lab.summarize(exit_lab.collect(sampled, prices, classes=exit_lab.HORIZONS, rules=("fixed",)))

    def compare(self, slow: list[dict], fast: list[dict]) -> None:
        self.assertEqual(len(slow), len(fast))
        self.assertTrue(any("edge_p" in entry for entry in slow))
        for a, b in zip(slow, fast):
            for key in ("strategy", "side", "class", "years", "years_positive", "edge_verdict"):
                self.assertEqual(a.get(key), b.get(key), (a, b))
            for key in ("edge_vs_random_pct", "edge_p", "edge_q"):
                self.assertAlmostEqual(a[key], b[key], delta=0.0011)

    def test_the_rebuild_is_the_exit_labs_curve(self):
        with mock.patch.object(exit_lab, "MAX_PER_GROUP", 300):
            fast = lab.live_curve(self.data)
        self.compare(self.slow(self.signals, self.prices, 300), fast)

    def test_a_cut_store_is_the_store_of_that_day(self):
        day = SESSIONS[399]
        with tempfile.TemporaryDirectory() as temporary:
            earlier = Path(temporary)
            for path in self.prices.glob("*.csv.gz"):
                frame = pd.read_csv(path, index_col="Date", parse_dates=["Date"])
                frame[frame.index <= day].to_csv(earlier / path.name)
            slow = self.slow(self.signals, earlier, 300)
        with mock.patch.object(exit_lab, "MAX_PER_GROUP", 300):
            fast = lab.live_curve(lab.cut(self.data, str(day.date())))
        self.compare(slow, fast)

    def test_the_stock_mean_is_what_many_random_entries_average(self):
        chosen = lab.in_store(self.data, np.arange(len(self.data["pair"])))
        exact, _ = lab.tally(self.data, chosen, None, lab.stock_means(self.data))
        drawn = [lab.tally(self.data, chosen, lab.entries(self.data, chosen, seed)) for seed in range(150)]
        average = sum(s[:, 3].sum(1) for s, _ in drawn) / sum(n[:, 3].sum(1) for _, n in drawn)
        count = np.isfinite(self.data["excess"][3][self.data["row"][chosen]])
        exact = exact[:, 3].sum(1) / np.bincount(self.data["pair"][chosen][count])
        np.testing.assert_allclose(exact, average, atol=0.05)

    def test_a_signal_the_store_does_not_know_is_left_out_not_zero(self):
        absent = self.signals["symbol"].isin(["SHORT", "ABSENT", "NA"]).to_numpy()
        self.assertTrue((self.data["row"][absent] == -1).all())
        self.assertFalse(absent[lab.in_store(self.data, np.arange(len(absent)))].any())

    def test_the_sample_keeps_at_most_size_signals_of_each_pair(self):
        chosen = lab.choose(self.data, 100, 1)
        self.assertEqual(set(np.bincount(self.data["pair"][chosen])), {100})
        self.assertEqual(len(np.unique(chosen)), len(chosen))

    def test_each_source_of_chance_moves_alone(self):
        with mock.patch.dict(lab._DATA, self.data, clear=True), mock.patch.dict(
                lab.DESIGNS, {"live": (100, False, 50, 2)}):
            for name in lab.SOURCES:
                with mock.patch.object(lab, "results", side_effect=lab.results) as seen:
                    lab.draws((name, 0, 2))
                (one, two) = [call.args for call in seen.call_args_list]
                self.assertEqual(np.array_equal(one[1], two[1]), name == "only_bootstrap", name)


class PlanTests(unittest.TestCase):
    def entry(self, strategy, side, cls, edge, verdict="edge", years=(5, 5)):
        return {"strategy": strategy, "side": side, "class": cls, "rule": "fixed", "edge_vs_random_pct": edge, "n": 9,
                "edge_verdict": verdict, "years_positive": years[0], "years": years[1], "edge_ci": [0, 1]}

    def test_the_traders_own_rule_reads_the_curve(self):
        found = [self.entry("gap_fade", "short", "s7", 2.0), self.entry("gap_fade", "short", "s60", 3.0),
                 self.entry("momentum_12_1", "short", "s7", 2.0, "no clear edge"),
                 self.entry("support_bounce_swing", "long", "s3", 1.0, "no clear edge"),
                 self.entry("support_bounce_swing", "long", "s60", 9.0, "no clear edge")]
        planned = {pair: plan["sessions"] for pair, plan in lab.plans(found).items()}
        # the swing long stays inside its catalog range (1-5 sessions), the short without an edge is a same-day trade
        self.assertEqual(planned, {"gap_fade|short": 7, "momentum_12_1|short": None, "support_bounce_swing|long": 3})

    def test_moves_is_the_chance_that_two_draws_disagree(self):
        self.assertEqual(lab.moves([7, 7, 7]), 0)
        self.assertAlmostEqual(lab.moves([7, 7, None, 60]), 5 / 6)

    def test_the_choice_is_the_first_stable_design_of_the_live_pairs(self):
        table = {name: {"a": 0.5, "shadow": 0.9} for name in lab.DESIGNS}
        table["all"]["a"], table["all_mean"]["a"] = 0.10, 0.0
        self.assertEqual(lab.recommended(table, ["a"]), "all")
        table["all"]["a"], table["all_mean"]["a"] = 0.3, 0.2
        self.assertEqual(lab.recommended(table, ["a"]), "all_mean")

    def test_the_archived_plans_are_read_as_they_were_frozen(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "full_research_1" / "artifacts"
            folder.mkdir(parents=True)
            plan = {"playbook_id": "gap_fade", "direction": "short",
                    "holding_horizon": {"sessions": 5, "edge_pct": 2.1, "n": 9, "basis": "x"}}
            (folder / "yankos_strategy_latest.json").write_text(json.dumps(
                {"results": [{"paper_trade_plan": plan}, {"paper_trade_plan": None}, {}]}), encoding="utf-8")
            (folder / "strategy_backtest_latest.json").write_text("{}", encoding="utf-8")
            rows = lab.archived_plans(Path(temporary))
        self.assertEqual([(r["run"], r["pair"], r["sessions"], r["edge_pct"]) for r in rows],
                         [("full_research_1", "gap_fade|short", 5, 2.1)])


if __name__ == "__main__":
    unittest.main()
