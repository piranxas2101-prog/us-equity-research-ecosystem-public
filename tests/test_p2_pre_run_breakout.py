"""P2-PR1/P2-PR2 (owner 2026-12-12, RULES_REVIEW section 36): pre_run_breakout_confirmation long, the week held
against today's setup_gone exit, and the playbook's own squeeze as a tag (Bollinger width of the stock's own year),
with unknown kept unknown."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

import feature_registry as fr
import period_experiments as pe

ROOT = Path(__file__).resolve().parents[1]


def write_closes(folder: Path, symbol: str, closes: np.ndarray, start: str = "2025-06-02") -> pd.DatetimeIndex:
    index = pd.bdate_range(start, periods=len(closes), name="Date")
    frame = pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": 1e6}, index=index)
    path = folder / "data" / "price_history"
    path.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path / f"{symbol}.csv.gz")
    return index


def noisy(sd_by_day: np.ndarray, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return 50 * np.cumprod(1 + rng.normal(0.0, 1.0, len(sd_by_day)) * sd_by_day)


class OwnSqueezeTagTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        (self.root / "output").mkdir()

    def tearDown(self) -> None:
        self.folder.cleanup()

    def tags(self):
        return fr.bollinger_squeeze(self.root / "output")

    def test_a_quiet_last_month_after_a_loud_year_is_a_squeeze_and_the_reverse_is_not(self):
        quiet_end = write_closes(self.root, "QUIET", noisy(np.r_[np.full(280, 0.03), np.full(30, 0.003)]))
        write_closes(self.root, "LOUD", noisy(np.r_[np.full(280, 0.003), np.full(30, 0.03)]))
        session = quiet_end[-1].date() + timedelta(days=1)
        tags = self.tags()
        self.assertEqual(tags("QUIET", session), {"own_squeeze": "bottom_30pct"})
        self.assertEqual(tags("LOUD", session), {"own_squeeze": "above_30pct"})

    def test_too_little_history_a_stale_history_or_none_is_unknown(self):
        index = write_closes(self.root, "SHORT", noisy(np.full(120, 0.01)))  # 101 widths < 120
        write_closes(self.root, "OLD", noisy(np.full(300, 0.01)))
        tags = self.tags()
        self.assertEqual(tags("SHORT", index[-1].date() + timedelta(days=1)), {"own_squeeze": "unknown"})
        old_end = pd.bdate_range("2025-06-02", periods=300)[-1].date()
        self.assertEqual(tags("OLD", old_end + timedelta(days=fr.SQUEEZE_STALE_DAYS + 1)), {"own_squeeze": "unknown"})
        self.assertNotEqual(tags("OLD", old_end + timedelta(days=1)), {"own_squeeze": "unknown"})
        self.assertEqual(tags("NONE", old_end), {"own_squeeze": "unknown"})

    def test_the_session_itself_is_not_read(self):
        index = write_closes(self.root, "QUIET", noisy(np.r_[np.full(280, 0.03), np.full(30, 0.003)]))
        session = index[300].date()  # quiet days before it
        self.assertEqual(self.tags()("QUIET", session), {"own_squeeze": "bottom_30pct"})
        frame = pd.read_csv(self.root / "data" / "price_history" / "QUIET.csv.gz", index_col="Date", parse_dates=["Date"])
        frame.loc[frame.index[300]:, "Close"] *= np.linspace(1, 3, len(frame) - 300)  # a burst from the session on
        frame.to_csv(self.root / "data" / "price_history" / "QUIET.csv.gz")
        self.assertEqual(self.tags()("QUIET", session), {"own_squeeze": "bottom_30pct"})

    def test_the_rank_matches_the_labs_definition(self):
        index = write_closes(self.root, "MID", noisy(np.full(320, 0.015), seed=11))
        session = index[-1].date() + timedelta(days=1)
        closes = pd.read_csv(self.root / "data" / "price_history" / "MID.csv.gz", index_col="Date",
                             parse_dates=["Date"])["Close"]
        width = (4 * closes.rolling(20).std() / closes.rolling(20).mean() * 100).iloc[-fr.SQUEEZE_WINDOW:]
        rank = (width.iloc[:-1] < width.iloc[-1]).mean() * 100  # bb_width_20_pct ranked as in lab_an.py
        expected = "bottom_30pct" if rank <= fr.SQUEEZE_PCT else "above_30pct"
        self.assertEqual(self.tags()("MID", session), {"own_squeeze": expected})

    def test_the_registry_carries_the_provider(self):
        self.assertIn("bollinger_squeeze", [name for name, _, _ in fr.PROVIDERS])
        write_closes(self.root, "QUIET", noisy(np.r_[np.full(280, 0.03), np.full(30, 0.003)]))
        session = pd.bdate_range("2025-06-02", periods=310)[-1].date() + timedelta(days=1)
        self.assertEqual(fr.load(self.root / "output")("QUIET", session).get("own_squeeze"), "bottom_30pct")


class PreRegisteredTests(unittest.TestCase):
    def test_p2_holds_the_week_against_setup_gone_and_reads_the_squeeze_tag(self):
        p2 = pe.period_configs(pe.load_config(ROOT / "period_experiments.json"))[1]
        self.assertEqual(p2["period"]["start"], "2026-12-21")
        exps = {e["id"]: e for e in p2["experiments"]}
        hold, tag = exps["P2-PR1"], exps["P2-PR2"]
        cell = ("periklis", "pre_run_breakout_confirmation", "long")
        self.assertEqual((hold["agent"], hold["playbook"], hold["direction"]), cell)
        self.assertEqual((hold["kind"], hold["lean"], hold["beta_adjusted"]), ("hold_in_cell", "worse", True))
        self.assertEqual((hold["short"], hold["long"]),
                         ({"holding_class": "week", "rule": "thesis"}, {"holding_class": "week", "rule": "fixed"}))
        self.assertEqual(hold["lesson_ids"], ["lesson_7d6373351da761db57ebaa90"])
        self.assertNotIn("judge_date", hold)  # a week hold matures before P2's judge date
        self.assertEqual((tag["agent"], tag["playbook"], tag["direction"]), cell)
        self.assertEqual((tag["kind"], tag["tag"], tag["value"], tag["lean"], tag["beta_adjusted"]),
                         ("tag_in_cell", "own_squeeze", "bottom_30pct", "better", True))
        self.assertEqual(tag["lesson_ids"], ["lesson_0c2b791531178ab7d700f61e"])
        self.assertIn(("week", "thesis"), pe.measures(p2))

    def test_unknown_squeeze_is_in_neither_group(self):
        exp = {e["id"]: e for e in pe.period_configs(pe.load_config(ROOT / "period_experiments.json"))[1][
            "experiments"]}["P2-PR2"]
        cell = {"agent": "periklis", "playbook": "pre_run_breakout_confirmation", "direction": "long",
                "session_date": "2026-12-21"}
        rows = [{**cell, "record_id": str(i), "categories": {"own_squeeze": value}, "holds": {("week", "fixed"): 1.0},
                 "beta_holds": {}} for i, value in enumerate(("bottom_30pct", "above_30pct", "unknown"))]
        rows.append({**cell, "record_id": "x", "categories": {}, "holds": {("week", "fixed"): 1.0}, "beta_holds": {}})
        inside, rest = pe.groups(rows, exp)
        self.assertEqual(([r["record_id"] for r in inside], [r["record_id"] for r in rest]), (["0"], ["1"]))


if __name__ == "__main__":
    unittest.main()
