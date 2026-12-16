"""The held positions' monitor reads each trader's board once, not once per position (owner's yes 2026-12-16).

On 2026-12-15 a cycle meant to take one minute took 5.3 with 116 positions: every position read a 75 or 60 MB file
again. The rules are unchanged; only the repeated reading is gone."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import alpaca_multi_day_monitor as mdm


class BoardCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "yankos_strategy_latest.json"

    def write(self, run_id: str, *tickers: str, stamp: int = 1_000) -> None:
        rows = [{"ticker": t, "playbook_name": "gap_fade", "risk_level": "Low", "huge": "x"} for t in tickers]
        self.path.write_text(json.dumps({"run_id": run_id, "results": rows}), encoding="utf-8")
        os.utime(self.path, (stamp, stamp))

    def test_many_positions_read_the_board_once(self):
        self.write("run_a", "ABC", "XYZ")
        with mock.patch.object(mdm, "load_json", wraps=mdm.load_json) as read:
            answers = [mdm.board_rows("yankos", t, self.folder) for t in ("ABC", "XYZ", "GONE", "ABC")]
        self.assertEqual(read.call_count, 1)
        self.assertEqual([a[0] for a in answers], ["run_a"] * 4)
        self.assertEqual(answers[0][1][0]["playbook_name"], "gap_fade")
        self.assertNotIn("huge", answers[0][1][0])
        self.assertIsNone(answers[2][1], "a stock that is not on the board stays None")

    def test_a_new_board_is_read_at_once(self):
        self.write("run_a", "ABC")
        self.assertEqual(mdm.board_rows("yankos", "ABC", self.folder)[0], "run_a")
        self.write("run_b", "XYZ", stamp=2_000)
        self.assertEqual(mdm.board_rows("yankos", "ABC", self.folder), ("run_b", None))

    def test_a_half_written_board_fails_the_cycle_and_is_never_kept(self):
        self.write("run_a", "ABC")
        mdm.board_rows("yankos", "ABC", self.folder)
        self.path.write_text('{"run_id": "run_b", "resu', encoding="utf-8")
        os.utime(self.path, (2_000, 2_000))
        for _ in range(2):
            with self.assertRaises(ValueError):
                mdm.board_rows("yankos", "ABC", self.folder)
        self.write("run_b", "ABC", stamp=3_000)
        self.assertEqual(mdm.board_rows("yankos", "ABC", self.folder)[0], "run_b")

    def test_a_board_without_a_run_id_is_never_kept(self):
        # "Ecosystem debug (production)": a board that answers empty for a moment must not last until the next run
        self.write("run_a", "ABC")
        with mock.patch.object(mdm, "load_json", return_value={}):
            self.assertEqual(mdm.board_rows("yankos", "ABC", self.folder), (None, None))
        self.assertEqual(mdm.board_rows("yankos", "ABC", self.folder)[0], "run_a")

    def test_every_row_of_a_stock_is_kept(self):
        self.write("run_a", "ABC", "XYZ", "ABC")
        self.assertEqual(len(mdm.board_rows("yankos", "ABC", self.folder)[1]), 2)

    def test_a_caller_cannot_change_the_kept_rows(self):
        self.write("run_a", "ABC")
        mdm.board_rows("yankos", "ABC", self.folder)[1][0]["risk_level"] = "High"
        self.assertEqual(mdm.board_rows("yankos", "ABC", self.folder)[1][0]["risk_level"], "Low")


if __name__ == "__main__":
    unittest.main()
