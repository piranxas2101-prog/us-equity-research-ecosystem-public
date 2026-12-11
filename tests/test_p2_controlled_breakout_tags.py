"""P2-CB1/P2-CB2 (owner 2026-12-10, RULES_REVIEW section 28): the two tags the controlled_breakout long experiments
read - 126-day volatility from the stored price history, and Giannis v2 from the night's run - with unknown kept
unknown."""
from __future__ import annotations

from datetime import date
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

import feature_registry as fr
import paper_trade_ledger as ledger


def write_history(folder: Path, symbol: str, daily_sd: float, sessions: int = 200) -> None:
    rng = np.random.default_rng(7)
    returns = rng.normal(0.0, daily_sd, sessions)
    closes = 50 * np.cumprod(1 + returns)
    index = pd.bdate_range("2026-01-02", periods=sessions, name="Date")
    frame = pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": 1e6},
                         index=index)
    path = folder / "data" / "price_history"
    path.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path / f"{symbol}.csv.gz")


class VolatilityTagTests(unittest.TestCase):
    def test_split_at_fifty_percent_annualised_with_only_earlier_sessions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "output").mkdir()
            write_history(root, "CALM", 0.01)    # ~16% a year
            write_history(root, "WILD", 0.05)    # ~79% a year
            tags = fr.price_volatility(root / "output")
            session = date(2026, 10, 1)
            self.assertEqual(tags("CALM", session), {"vol_126d": "below_50pct"})
            self.assertEqual(tags("WILD", session), {"vol_126d": "50pct_plus"})
            # too little history before the session, or none stored: unknown, never a guess
            self.assertEqual(tags("WILD", date(2026, 3, 2)), {"vol_126d": "unknown"})
            self.assertEqual(tags("NONE", session), {"vol_126d": "unknown"})

    def test_the_session_itself_is_not_read(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "output").mkdir()
            write_history(root, "CALM", 0.01)
            frame = pd.read_csv(root / "data" / "price_history" / "CALM.csv.gz", index_col="Date", parse_dates=["Date"])
            session = frame.index[150].date()
            before = frame["Close"].iloc[:150].pct_change().dropna().iloc[-fr.VOL_WINDOW:]
            expected = float(before.std()) * math.sqrt(252)
            frame.loc[frame.index[150]:, "Close"] *= 3  # a jump on the session would make it volatile
            frame.to_csv(root / "data" / "price_history" / "CALM.csv.gz")
            self.assertLess(expected, fr.VOL_CUTOFF)
            self.assertEqual(fr.price_volatility(root / "output")("CALM", session), {"vol_126d": "below_50pct"})

    def test_the_registry_carries_the_provider(self):
        self.assertIn("price_volatility", [name for name, _, _ in fr.PROVIDERS])


class GiannisV2TagTests(unittest.TestCase):
    def test_band(self):
        self.assertEqual(ledger.giannis_v2_band({"score": 60.0}), "60_plus")
        self.assertEqual(ledger.giannis_v2_band({"score": 0.0}), "below_60")
        self.assertEqual(ledger.giannis_v2_band({"score": 59.9}), "below_60")
        for unknown in (None, {}, {"score": None}, {"score": "n/a"}, {"score": float("nan")}, "x"):
            self.assertEqual(ledger.giannis_v2_band(unknown), "unknown")

    def test_every_record_carries_it(self):
        row = {"trade_direction": "long", "signal_score": 8.0}
        cats = ledger.categories(row, {"giannis_v2": {"score": 71.2}}, {}, None, "calm", date(2026, 12, 21))
        self.assertEqual(cats["giannis_v2"], "60_plus")
        cats = ledger.categories(row, {}, {}, None, "calm", date(2026, 12, 21))
        self.assertEqual(cats["giannis_v2"], "unknown")


    def test_a_fallback_nights_v2_is_unknown(self):
        # code review 2026-12-11: v2 is a percentile inside the run; a fallback run (last good shortlist + held
        # positions) is another cross-section, so its "60_plus" must not join the nightly's in P2-CB2
        from tests.test_paper_learning import SESSION, session_files, write

        for giannis_run, expected in (("run_20261015_003655", "unknown"), ("full_research_20261015_003657", "60_plus"),
                                      (None, "unknown")):
            with self.subTest(run=giannis_run), tempfile.TemporaryDirectory() as folder:
                out = Path(folder)
                session_files(out)
                write(out, "giannis_rule_based_latest.json", {"run_id": giannis_run, "results": [
                    {"ticker": "PGY", "giannis_v2": {"score": 71.2}}]})
                write(out, "fallback_research_latest.json", {"run_id": "run_20261015_003655", "date": "2026-10-15"})
                records = [r for r in ledger.build_records(out, SESSION, orders=lambda day: []) if r["ticker"] == "PGY"]
                self.assertTrue(records)
                self.assertEqual({r["categories"]["giannis_v2"] for r in records}, {expected})


if __name__ == "__main__":
    unittest.main()
