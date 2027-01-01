"""The nightly price update waits until Yahoo has the last close (bug fix, 2026-12-30)."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

import pandas as pd

import price_history_store as phs

ATHENS = ZoneInfo("Europe/Athens")
SYMBOLS = [f"S{i:03d}" for i in range(200)]


def frame(last: str) -> pd.DataFrame:
    days = pd.DatetimeIndex([d for d in pd.bdate_range("2026-12-21", last) if d != pd.Timestamp("2026-12-25")], name="Date")
    return pd.DataFrame({c: 20.0 for c in phs.COLUMNS}, index=days)


class WaitForCloseTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 30, 3, 20, tzinfo=ATHENS)  # Tuesday 12/29, 20:20 in New York
        self.asked: list[list[str]] = []

    def wait(self, answered_from: datetime | None, *, symbols=SYMBOLS, share: float = 1.0, stored: str | None = "2026-12-28",
             error: bool = False, behind: str | None = None) -> dict:
        """Yahoo has the close of 12/29 for ``share`` of the symbols from ``answered_from`` on."""
        def download(members, start):
            self.asked.append(list(members))
            if error:
                raise OSError("no answer")
            ready = answered_from is not None and self.now >= answered_from
            return {s: frame("2026-12-29" if ready and i < share * len(members) else "2026-12-28")
                    for i, s in enumerate(members)}

        def sleep(seconds):
            self.now += timedelta(seconds=seconds)

        with tempfile.TemporaryDirectory() as folder:
            if stored:
                for symbol in symbols:
                    phs._write(frame("2026-12-28" if symbol == behind else stored), symbol, Path(folder))
            return phs.wait_for_last_close(symbols, Path(folder), download=download, clock=lambda: self.now, sleep=sleep,
                                           progress=lambda _m: None)

    def test_it_waits_until_yahoo_has_the_close(self):
        result = self.wait(datetime(2026, 12, 30, 4, 55, tzinfo=ATHENS))
        self.assertEqual(result["result"], "ready")
        self.assertGreaterEqual(self.now, datetime(2026, 12, 30, 4, 55, tzinfo=ATHENS))
        self.assertLess(self.now, datetime(2026, 12, 30, 5, 10, tzinfo=ATHENS))
        self.assertEqual(result["waited_minutes"], round((self.now - datetime(2026, 12, 30, 3, 20, tzinfo=ATHENS)).seconds / 60))

    def test_it_asks_for_a_small_sample_only(self):
        self.wait(self.now)
        self.assertEqual(len(self.asked), 1)
        self.assertLessEqual(len(self.asked[0]), 25)
        self.assertEqual(len(set(self.asked[0])), len(self.asked[0]))

    def test_a_close_that_never_comes_ends_the_wait_at_23_00_new_york(self):
        result = self.wait(None)
        self.assertEqual(result["result"], "not_ready")
        self.assertEqual(self.now.astimezone(phs.tc.EASTERN).strftime("%H:%M"), "23:00")

    def test_half_the_symbols_are_not_enough(self):  # the night of 2026-12-18: a third still had no close
        self.assertEqual(self.wait(self.now, share=0.65)["result"], "not_ready")

    def test_a_failed_read_is_not_an_answer(self):
        self.assertEqual(self.wait(self.now, error=True)["result"], "not_ready")

    def test_a_run_after_the_limit_or_on_another_day_does_not_wait(self):
        for moment in (datetime(2026, 12, 30, 6, 30, tzinfo=ATHENS), datetime(2026, 12, 30, 12, 0, tzinfo=ATHENS)):
            self.now, self.asked = moment, []
            self.assertEqual(self.wait(None)["result"], "past_limit")  # never asked: not the same as "not ready"
            self.assertEqual((self.now, len(self.asked)), (moment, 0))

    def test_nothing_is_asked_when_the_store_already_has_the_close(self):
        self.assertEqual(self.wait(None, stored="2026-12-29")["result"], "not_needed")
        self.assertEqual(self.asked, [])

    def test_a_rerun_does_not_wait_for_one_symbol_yahoo_never_fills(self):  # code review 2026-12-30
        result = self.wait(None, stored="2026-12-29", behind=SYMBOLS[0])
        self.assertEqual((result, self.asked), ({"result": "not_needed", "waited_minutes": 0}, []))

    def test_without_the_calendar_it_does_not_wait(self):
        with mock.patch.object(phs.tc, "last_closed_session", return_value=None):
            self.assertEqual(self.wait(None)["result"], "not_needed")
        self.assertEqual(self.asked, [])


class CommandTests(unittest.TestCase):
    def test_only_the_nightly_shortlist_update_waits_and_the_status_says_so(self):
        waited = {"result": "ready", "waited_minutes": 90}
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            shortlist = folder / "babis.json"
            shortlist.write_text(json.dumps({"shortlist": [{"ticker": "ABC"}]}), encoding="utf-8")
            status = {"counts": {}, "seconds": 0.0}
            with mock.patch.object(phs, "wait_for_last_close", return_value=waited) as wait, \
                    mock.patch.object(phs, "update", return_value=status) as update, \
                    mock.patch.object(phs, "company_symbols", return_value=["ABC"]), mock.patch("builtins.print") as out:
                phs.main(["--shortlist", str(shortlist), "--dir", str(folder)])
                self.assertEqual((wait.call_count, update.call_count), (1, 1))
                self.assertEqual(json.loads(out.call_args.args[0])["waited_for_close"], waited)
                phs.main(["--dir", str(folder)])
                self.assertEqual((wait.call_count, update.call_count), (1, 2))


if __name__ == "__main__":
    unittest.main()
