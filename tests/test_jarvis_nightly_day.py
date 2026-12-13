"""Code review 2026-12-13 (Y1): the after-nightly pass of a long run takes the day the run started.

Run full_research_20261206_004405 took 20.5 h; the pass after it took its day from the clock (12 h back), named
2026-12-06, reported "no run started", lost the 12-05 report and skipped the Saturday checks.
"""
from __future__ import annotations

from datetime import date, datetime
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

import jarvis

ATHENS = ZoneInfo("Europe/Athens")
POINTER = Path("output") / "full_research_control_plane_background_latest.json"
STATE = Path("data") / "jarvis" / "pass_state.json"


class NightlyDayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, rel: Path, payload: dict) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")

    def test_long_run_takes_the_day_it_started(self):
        self.write(POINTER, {"run_id": "full_research_20261206_004405", "status": "completed",
                             "started_at": "2026-12-06T00:44:05+02:00"})
        self.write(STATE, {"after-nightly": {"day": "2026-12-04", "finished_at": "2026-12-05T10:00:00+02:00"}})
        day = jarvis.nightly_day(self.root, datetime(2026, 12, 6, 21, 15, tzinfo=ATHENS))
        self.assertEqual(day, date(2026, 12, 5))
        self.assertTrue(jarvis.is_saturday_nightly("after-nightly", day))

    def test_a_late_start_belongs_to_the_evening_before(self):
        # code review 2026-12-14 (F1): after 07:00 Athens New York already has the next date; two nights shared one day
        self.write(STATE, {"after-nightly": {"day": "2026-12-04", "finished_at": "2026-12-05T10:00:00+02:00"}})
        for started, now, day in (
                ("2026-12-06T00:44:00+02:00", datetime(2026, 12, 6, 21, 15, tzinfo=ATHENS), date(2026, 12, 5)),
                ("2026-12-14T00:33:00+02:00", datetime(2026, 12, 14, 9, 0, tzinfo=ATHENS), date(2026, 12, 13)),
                ("2026-12-14T09:00:00+02:00", datetime(2026, 12, 14, 17, 0, tzinfo=ATHENS), date(2026, 12, 13)),
                ("2026-12-15T00:33:00+02:00", datetime(2026, 12, 15, 9, 0, tzinfo=ATHENS), date(2026, 12, 14))):
            with self.subTest(started=started):
                self.write(POINTER, {"run_id": "r", "status": "completed", "started_at": started})
                self.assertEqual(jarvis.nightly_day(self.root, now), day)

    def test_failed_long_run_also_takes_the_day_it_started(self):
        self.write(POINTER, {"run_id": "r", "status": "failed", "started_at": "2026-12-06T00:44:05+02:00"})
        self.write(STATE, {"after-nightly": {"day": "2026-12-04", "finished_at": "2026-12-05T10:00:00+02:00"}})
        self.assertEqual(jarvis.nightly_day(self.root, datetime(2026, 12, 6, 21, 15, tzinfo=ATHENS)), date(2026, 12, 5))

    def test_pointer_older_than_the_last_pass_keeps_the_clock(self):
        # 2026-11-16 case: tonight's run did not start, the pointer still names the previous one
        self.write(POINTER, {"run_id": "old", "status": "completed", "started_at": "2026-11-16T01:30:00+02:00"})
        self.write(STATE, {"after-nightly": {"day": "2026-11-15", "finished_at": "2026-11-16T07:00:00+02:00"}})
        self.assertEqual(jarvis.nightly_day(self.root, datetime(2026, 11, 17, 7, 0, tzinfo=ATHENS)), date(2026, 11, 16))

    def test_running_run_keeps_the_clock(self):
        self.write(POINTER, {"run_id": "r", "status": "running", "started_at": "2026-12-06T00:44:05+02:00"})
        self.write(STATE, {"after-nightly": {"day": "2026-12-04", "finished_at": "2026-12-05T10:00:00+02:00"}})
        self.assertEqual(jarvis.nightly_day(self.root, datetime(2026, 12, 6, 21, 15, tzinfo=ATHENS)), date(2026, 12, 6))

    def test_no_previous_pass_keeps_the_clock(self):
        self.write(POINTER, {"run_id": "r", "status": "completed", "started_at": "2026-12-06T00:44:05+02:00"})
        self.assertEqual(jarvis.nightly_day(self.root, datetime(2026, 12, 6, 21, 15, tzinfo=ATHENS)), date(2026, 12, 6))

    def test_no_pointer_keeps_the_clock(self):
        self.assertEqual(jarvis.nightly_day(self.root, datetime(2026, 11, 17, 7, 0, tzinfo=ATHENS)), date(2026, 11, 16))

    def test_normal_night_gives_the_same_day_as_the_clock(self):
        self.write(POINTER, {"run_id": "r", "status": "completed", "started_at": "2026-11-17T01:30:00+02:00"})
        self.write(STATE, {"after-nightly": {"day": "2026-11-15", "finished_at": "2026-11-16T07:00:00+02:00"}})
        self.assertEqual(jarvis.nightly_day(self.root, datetime(2026, 11, 17, 7, 0, tzinfo=ATHENS)), date(2026, 11, 16))


if __name__ == "__main__":
    unittest.main()
