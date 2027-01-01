"""The page Ζωντανά (owner 2027-01-01): red only while the market is open, holidays known, unknown stays unknown."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import unittest
from zoneinfo import ZoneInfo

from live_summary import alarms, held, hours, next_session, phase

NY = ZoneInfo("America/New_York")
THU, FRI, MON = date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 4)


def at(day, h, m=0):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=NY)


def calendar(day):
    return None if day == FRI or day.weekday() >= 5 else (at(day, 9, 30), at(day, 16))


def source(key, moment, today=True):
    return {"key": key, "today": today, "updated_at": moment.isoformat() if moment else None}


class LiveSummaryTests(unittest.TestCase):
    def test_the_real_calendar_knows_new_years_day(self):
        self.assertIsNone(hours(FRI))
        self.assertEqual(hours(THU)[1], at(THU, 16))
        self.assertEqual(hours(date(1800, 1, 1)), "unknown")

    def test_the_next_session_skips_the_holiday_and_the_weekend(self):
        self.assertEqual(next_session(at(THU, 12), calendar)["date"], "2026-12-31")
        self.assertEqual(next_session(at(THU, 16), calendar)["date"], "2027-01-04")
        self.assertIsNone(next_session(at(THU, 12), lambda _day: "unknown"))

    def test_the_phase_of_the_day(self):
        said = [phase(THU, at(THU, 9), calendar), phase(THU, at(THU, 9, 30), calendar), phase(THU, at(THU, 16), calendar),
                phase(FRI, at(FRI, 12), calendar), phase(THU, at(THU, 12), lambda _day: "unknown")]
        self.assertEqual(said, ["before", "open", "after", "no_session", "unknown"])

    def test_red_only_while_the_market_is_open(self):
        now = at(THU, 12)
        window = {"entry_window_open": True, "entry_window_finished": False}
        good = [source("multi_day", now - timedelta(minutes=2)), source("miltos", now - timedelta(minutes=6)),
                source("periklis_trades", now - timedelta(hours=2))]
        self.assertEqual(alarms(THU, now, good, window, calendar), [])
        late = [source("multi_day", now - timedelta(minutes=25)), source("miltos", now - timedelta(minutes=20))]
        self.assertEqual(alarms(THU, now, late, window, calendar),
                         ["Ο έλεγχος των θέσεων έχει να γράψει 25 λεπτά", "Ο Miltos έχει να γράψει 20 λεπτά"])
        self.assertEqual(len(alarms(THU, now, late, {**window, "entry_window_finished": True}, calendar)), 1)
        for moment, read in ((at(THU, 9, 40), calendar), (at(THU, 16, 30), calendar), (now, lambda _day: "unknown")):
            self.assertEqual(alarms(THU, moment, late, window, read), [])
        self.assertEqual(alarms(THU, now, [source("koulis", None, False)], None, calendar), ["Η συνεδρία δεν ξεκίνησε"])
        self.assertEqual(alarms(THU, now, [source("koulis", now)], None, calendar), ["Ο έλεγχος των θέσεων δεν ξεκίνησε σήμερα"])

    def test_a_missing_result_is_not_a_zero(self):
        self.assertEqual(held([{"result_pct": 1.0}, {"result_pct": None}, {"result_pct": -3.0}]),
                         {"count": 3, "known": 2, "winners": 1, "losers": 1, "mean_pct": -1.0})
        self.assertIsNone(held([{"result_pct": None}])["mean_pct"])
        self.assertIsNone(held(None))


if __name__ == "__main__":
    unittest.main()
