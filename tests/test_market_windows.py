from __future__ import annotations

import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import alpaca_paper_trader
import miltos_entry_stalker


ATHENS = ZoneInfo("Europe/Athens")


class MarketWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = {
            "entry_allowed_from_eastern": "09:30",
            "entry_allowed_until_eastern": "15:00",
            "entry_allowed_from_athens": "16:30",
            "entry_allowed_until_athens": "22:00",
        }

    def test_us_eu_dst_mismatch_week_uses_eastern_canonical_time(self) -> None:
        open_now, reason = miltos_entry_stalker.entry_window_open(
            self.config,
            datetime(2026, 3, 16, 15, 45, tzinfo=ATHENS),
        )
        self.assertTrue(open_now)
        self.assertIn("15:30", reason)

    def test_normal_summer_offset_is_converted_at_runtime(self) -> None:
        open_now, reason = miltos_entry_stalker.entry_window_open(
            self.config,
            datetime(2026, 6, 15, 16, 45, tzinfo=ATHENS),
        )
        self.assertTrue(open_now)
        self.assertIn("16:30", reason)

    def test_weekend_is_closed(self) -> None:
        open_now, _ = miltos_entry_stalker.entry_window_open(
            self.config,
            datetime(2026, 6, 13, 17, 0, tzinfo=ATHENS),
        )
        self.assertFalse(open_now)

    def test_entry_window_is_not_finished_before_open(self) -> None:
        self.assertFalse(
            miltos_entry_stalker.entry_window_finished(
                self.config,
                datetime(2026, 6, 15, 16, 0, tzinfo=ATHENS),
            )
        )

    def test_entry_window_is_finished_after_cutoff(self) -> None:
        self.assertTrue(
            miltos_entry_stalker.entry_window_finished(
                self.config,
                datetime(2026, 6, 15, 22, 1, tzinfo=ATHENS),
            )
        )

    def test_broker_clock_blocks_closed_market(self) -> None:
        with patch.object(
            alpaca_paper_trader,
            "fetch_market_clock",
            return_value={
                "is_open": False,
                "timestamp": "2026-07-03T13:00:00-04:00",
                "next_open": "2026-07-06T09:30:00-04:00",
            },
        ):
            with self.assertRaisesRegex(RuntimeError, "market clock is closed"):
                alpaca_paper_trader.require_regular_market_open()

    def test_broker_clock_allows_open_market(self) -> None:
        clock = {"is_open": True, "timestamp": "2026-06-15T10:00:00-04:00"}
        with patch.object(alpaca_paper_trader, "fetch_market_clock", return_value=clock):
            self.assertIs(alpaca_paper_trader.require_regular_market_open(), clock)

    def test_entry_confirmation_rejects_prior_session_bars(self) -> None:
        bars = [
            {"t": "2026-08-24T14:00:00Z", "o": 10, "h": 11, "l": 9, "c": 10.5, "v": 100},
            {"t": "2026-08-24T14:15:00Z", "o": 10.5, "h": 12, "l": 10, "c": 11.5, "v": 120},
        ]
        with patch.object(alpaca_paper_trader, "fetch_intraday_bars", return_value=bars):
            result = alpaca_paper_trader.entry_confirmation(
                "APT", "long", "15Min", expected_session_date="2026-08-25"
            )

        self.assertFalse(result["entry_trigger_confirmed"])
        self.assertEqual(result["data_error_code"], "stale_last_bar")
        self.assertEqual(result["required_session_date"], "2026-08-25")

    def test_entry_confirmation_uses_only_current_session_bars(self) -> None:
        bars = [
            {"t": "2026-08-24T14:00:00Z", "o": 20, "h": 30, "l": 19, "c": 29, "v": 100},
            {"t": "2026-08-25T14:00:00Z", "o": 10, "h": 11, "l": 9, "c": 10, "v": 100},
            {"t": "2026-08-25T14:15:00Z", "o": 10, "h": 12, "l": 10, "c": 11.5, "v": 120},
        ]
        with patch.object(alpaca_paper_trader, "fetch_intraday_bars", return_value=bars), \
                patch.object(alpaca_paper_trader, "fetch_realtime_minutes", return_value=[]):
            result = alpaca_paper_trader.entry_confirmation(
                "APT", "long", "15Min", expected_session_date="2026-08-25"
            )

        # the trigger is there, but with three bars the 20-bar volume average is unknown: it waits (2026-10-24)
        self.assertFalse(result["entry_trigger_confirmed"])
        self.assertTrue(result["confirmation_checks"]["trigger"])
        self.assertIn("participation unknown", result["entry_trigger_reason"])
        self.assertEqual(result["bars_checked"], 2)
        self.assertEqual(result["latest_bar"]["t"], "2026-08-25T14:15:00Z")



class EarlyCloseWindowTests(unittest.TestCase):
    """Miltos's entry windows on an early close (code review 2026-12-13, list A, A15; docs/agent_reviews/2026-12-12/
    miltos.md E6/E12). They pin today's behaviour; miltos_entry_stalker.py is not changed."""

    config = {"entry_allowed_from_eastern": "09:30", "entry_allowed_until_eastern": "15:00",
              "agent_horizon_entry_until_eastern": "15:45"}
    eastern = ZoneInfo("America/New_York")

    def test_the_horizon_window_ends_15_minutes_before_an_early_close(self) -> None:
        early = datetime(2026, 11, 27, 10, 0, tzinfo=self.eastern)          # NYSE closes 13:00
        window = miltos_entry_stalker.horizon_entry_window(self.config, early)
        self.assertEqual(window["entry_allowed_until_eastern"], "12:45")
        normal = datetime(2026, 12, 14, 10, 0, tzinfo=self.eastern)
        self.assertEqual(miltos_entry_stalker.horizon_entry_window(self.config, normal)["entry_allowed_until_eastern"],
                         "15:45")
        after = datetime(2026, 11, 27, 12, 50, tzinfo=self.eastern)
        self.assertFalse(miltos_entry_stalker.entry_window_open(window, after)[0])
        self.assertTrue(miltos_entry_stalker.entry_window_finished(window, after))

    def test_the_same_day_window_is_cut_on_an_early_close(self) -> None:
        # Miltos E6 (owner's yes 2026-12-13, branch claude/miltos-calendar-after-p1; was the known gap of 02f1e8f):
        # the same-day window also ends 15 minutes before an early close (ESTC entered 12:43 on 2026-11-27)
        before = datetime(2026, 11, 27, 12, 40, tzinfo=self.eastern)
        self.assertTrue(miltos_entry_stalker.entry_window_open(self.config, before)[0])
        for moment in (datetime(2026, 11, 27, 12, 50, tzinfo=self.eastern),
                       datetime(2026, 11, 27, 13, 30, tzinfo=self.eastern)):
            allowed, reason = miltos_entry_stalker.entry_window_open(self.config, moment)
            self.assertFalse(allowed)
            self.assertIn("12:45", reason)
            self.assertTrue(miltos_entry_stalker.entry_window_finished(self.config, moment))
        normal = datetime(2026, 12, 14, 14, 50, tzinfo=self.eastern)                # a full session keeps 15:00
        self.assertTrue(miltos_entry_stalker.entry_window_open(self.config, normal)[0])
        self.assertFalse(miltos_entry_stalker.entry_window_finished(self.config, normal))

    def test_no_window_on_an_exchange_holiday(self) -> None:
        # Miltos E7 (owner's yes 2026-12-13): the window follows the exchange calendar, not only the weekday
        # (Thanksgiving 2026-11-26 ran an afternoon session and wrote 195 approvals with no result)
        for day in (datetime(2026, 11, 26, 10, 0, tzinfo=self.eastern), datetime(2026, 12, 25, 10, 0, tzinfo=self.eastern)):
            for window in (self.config, miltos_entry_stalker.horizon_entry_window(self.config, day)):
                allowed, reason = miltos_entry_stalker.entry_window_open(window, day)
                self.assertFalse(allowed)
                self.assertIn("exchange is closed", reason)
                self.assertTrue(miltos_entry_stalker.entry_window_finished(window, day))

if __name__ == "__main__":
    unittest.main()
