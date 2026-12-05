"""Owner 2026-12-04: do the traders' signals do better on companies Giannis v2 rates well? Five years, point in time."""
from __future__ import annotations

import gzip
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import fundamental_lab as fl
import trader_v2_lab as tv


class V2TableTests(unittest.TestCase):
    def test_the_lab_writes_known_v2_values_only(self):
        rows = [{"ticker": "A", "date": "2024-01-02", "factors": {"giannis_v2": 70.0}},
                {"ticker": "B", "date": "2024-01-02", "factors": {"giannis_v2": None}}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v2.csv.gz"
            fl.write_v2_table(rows, path)
            text = gzip.decompress(path.read_bytes()).decode("utf-8")
        self.assertEqual(text.splitlines(), ["ticker,date,v2", "A,2024-01-02,70.0"])


def signals(n_months=24, per_month=40):
    rows = []
    for m in range(n_months):
        day = (pd.Timestamp("2022-01-03") + pd.DateOffset(months=m)).strftime("%Y-%m-%d")
        for k in range(per_month):
            good = k % 2 == 0
            rows.append({"strategy": "momentum_12_1", "side": "long", "symbol": f"T{k}", "date": day,
                         "x10": 1.0 if good else -1.0, "x20": 2.0 if good else -2.0})
            rows.append({"strategy": "momentum_12_1", "side": "short", "symbol": f"T{k}", "date": day,
                         "x10": -1.0 if good else 1.0, "x20": -2.0 if good else 2.0})
    return pd.DataFrame(rows)


def v2_table(n_months=24, per_month=40):
    rows = []
    for m in range(n_months):
        day = (pd.Timestamp("2022-01-03") + pd.DateOffset(months=m)).strftime("%Y-%m-%d")
        for k in range(per_month):
            rows.append({"ticker": f"T{k}", "date": day, "v2": 90.0 if k % 2 == 0 else 10.0})
    return pd.DataFrame(rows)


class JoinTests(unittest.TestCase):
    def test_each_signal_takes_the_v2_known_on_its_day(self):
        sig = pd.DataFrame([{"strategy": "s", "side": "long", "symbol": "A", "date": "2024-02-15", "x10": 1.0, "x20": 1.0},
                            {"strategy": "s", "side": "long", "symbol": "A", "date": "2024-01-01", "x10": 1.0, "x20": 1.0}])
        table = pd.DataFrame([{"ticker": "A", "date": "2024-01-02", "v2": 40.0},
                              {"ticker": "A", "date": "2024-02-01", "v2": 80.0}])
        joined = tv.join(sig, table)
        by_date = dict(zip(joined["date"].dt.strftime("%Y-%m-%d"), joined["v2_rank"]))
        self.assertTrue(pd.isna(by_date["2024-01-01"]))  # before any v2 was known: unknown
        self.assertEqual(len(joined), 2)

    def test_longs_on_high_v2_and_shorts_on_low_v2_pass(self):
        result = tv.analyse(tv.join(signals(), v2_table()))
        cells = {(c["strategy"], c["side"]): c for c in result["cells"]}
        long_cell, short_cell = cells[("momentum_12_1", "long")], cells[("momentum_12_1", "short")]
        self.assertGreater(long_cell["20"]["spread_pct"], 0)   # top 40% minus the rest
        self.assertGreater(short_cell["20"]["spread_pct"], 0)  # bottom 40% minus the rest
        self.assertEqual(long_cell["verdict"], "passes")
        self.assertEqual(result["hypotheses"]["long"], "top 40% of v2 beats the rest")

    def test_the_pooled_cell_counts_a_shared_signal_once(self):
        # review 2026-12-04: legacy playbooks repeat the same signal; the pooled long cell keeps one copy
        base = tv.join(signals(), v2_table())
        copy = base[base["strategy"] == "momentum_12_1"].assign(strategy="copy_of_momentum")
        result = tv.analyse(pd.concat([base, copy], ignore_index=True))
        pooled = {c["side"]: c for c in result["cells"] if c["strategy"] == "all"}
        alone = {c["side"]: c for c in tv.analyse(base)["cells"] if c["strategy"] == "all"}
        self.assertEqual(pooled["long"]["signals"], alone["long"]["signals"])

    def test_report_in_greek(self):
        result = tv.analyse(tv.join(signals(), v2_table()))
        text = tv.render(result)
        self.assertIn("v2", text)
        self.assertIn("momentum_12_1", text)


if __name__ == "__main__":
    unittest.main()
