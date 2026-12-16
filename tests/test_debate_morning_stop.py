"""Code review 2026-12-13 (Y3): the morning debate never starts Ollama past its 14:30 Athens stop.

ensure_ollama(starter=...) ran before the stop was looked at, so a weekday nightly ending after 14:30 started Ollama,
which then stayed up during the session (CLAUDE.md: never during the session).
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

import debate_shadow
import jarvis

ATHENS = ZoneInfo("Europe/Athens")
LATE = datetime(2026, 12, 14, 14, 31, tzinfo=ATHENS)  # a Monday
EARLY = datetime(2026, 12, 14, 14, 29, tzinfo=ATHENS)


class DebateMorningStopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_main(self, now: datetime) -> tuple[int, mock.Mock]:
        starter = mock.Mock(return_value=False)

        def fake_ensure(_client, *, starter):
            starter()
            return False

        with mock.patch("jarvis_chat.start_ollama_server", starter), \
                mock.patch.object(debate_shadow, "ensure_ollama", side_effect=fake_ensure):
            code = debate_shadow.main(["run", "--root", str(self.root), "--session-date", "2026-12-14", "--morning"],
                                      now=lambda: now)
        return code, starter

    def test_past_the_stop_never_starts_ollama(self):
        code, starter = self.run_main(LATE)
        self.assertEqual(code, 0)
        starter.assert_not_called()

    def test_before_the_stop_may_start_ollama(self):
        code, starter = self.run_main(EARLY)
        self.assertEqual(code, 0)
        starter.assert_called_once()

    def test_jarvis_does_not_call_the_debate_past_the_stop(self):
        with mock.patch.object(debate_shadow, "main") as debate:
            jarvis.run_debate_morning(self.root, date(2026, 12, 14), now=LATE)
            debate.assert_not_called()
            jarvis.run_debate_morning(self.root, date(2026, 12, 14), now=EARLY)
            debate.assert_called_once()


class HolidayTests(unittest.TestCase):
    def mornings(self, day):
        import jarvis
        from unittest import mock

        with mock.patch("jarvis.keep_awake"), mock.patch("jarvis.nightly_day", return_value=day), \
                mock.patch("jarvis.run_pass", return_value={"open_proposals": 0, "problems": 0}), \
                mock.patch("jarvis.morning_session_day", return_value=day), \
                mock.patch("jarvis.run_coder_morning"), mock.patch("jarvis.run_debate_morning") as debate:
            jarvis.main(["after-nightly", "--root", "."])
        return debate.call_count

    def test_no_debate_on_an_exchange_holiday(self):
        from datetime import date
        from unittest import mock

        self.assertEqual(self.mornings(date(2026, 12, 25)), 0)   # a Friday without a session
        self.assertEqual(self.mornings(date(2026, 12, 24)), 1)
        self.assertEqual(self.mornings(date(2026, 12, 26)), 0)   # Saturday, as before
        with mock.patch("trading_clock.session", side_effect=ValueError("outside the calendar")):
            self.assertEqual(self.mornings(date(2026, 12, 25)), 1)  # unknown calendar: as on any weekday


if __name__ == "__main__":
    unittest.main()
