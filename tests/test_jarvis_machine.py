"""Owner 2026-12-07: a restart once a week, on Saturday, by the owner - Jarvis only reminds (the scheduled runs need the
owner signed in, so the ecosystem never restarts the computer)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

import jarvis_machine as jm
import jarvis_owner

ATHENS = ZoneInfo("Europe/Athens")


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=ATHENS)


FRIDAY_NIGHT, SATURDAY, SUNDAY, TUESDAY = (at("2026-12-11T23:30"), at("2026-12-12T11:00"), at("2026-12-13T11:00"),
                                           at("2026-12-15T11:00"))


class RestartReminderTests(unittest.TestCase):
    def text(self, now: datetime, uptime: float | None, free: float | None = 4.0) -> str | None:
        return jm.restart_reminder(now, uptime_days=uptime, free_gb=free)["text"]

    def test_from_friday_night_until_the_weekend_is_over(self) -> None:
        self.assertIn("αύριο Σάββατο", self.text(FRIDAY_NIGHT, 4.4))  # the last report before Saturday
        self.assertIn("σήμερα", self.text(SATURDAY, 4.9))
        self.assertIn("σήμερα", self.text(SUNDAY, 5.9))
        self.assertIsNone(self.text(at("2026-12-11T11:00"), 4.0))  # Friday morning: a session is coming
        self.assertIsNone(self.text(TUESDAY, 7.5))

    def test_a_recent_restart_is_enough(self) -> None:
        self.assertIsNone(self.text(SUNDAY, 1.0))
        self.assertIsNone(self.text(SATURDAY, 2.0))

    def test_a_missed_week_or_full_memory_is_said_on_any_day(self) -> None:
        self.assertIn("9 μέρες", self.text(TUESDAY, 9.2))
        self.assertIn("0,2 GB", self.text(TUESDAY, 3.0, free=0.2))
        self.assertIsNone(self.text(TUESDAY, 0.5, free=0.2))  # just restarted: another one would not help

    def test_it_says_when_and_to_sign_in_again(self) -> None:
        for now, uptime in ((FRIDAY_NIGHT, 5.0), (SATURDAY, 5.0), (TUESDAY, 9.0)):
            text = self.text(now, uptime)
            self.assertIn("αφού τελειώσουν το run και ο Jarvis", text)
            self.assertIn("συνδέσου ξανά στα Windows", text)

    def test_unknown_stays_unknown(self) -> None:
        result = jm.restart_reminder(SATURDAY, uptime_days=None, free_gb=None)
        self.assertIsNone(result["uptime_days"])
        self.assertIn("άγνωστο", result["text"])
        self.assertIsNone(self.text(TUESDAY, 3.0, free=None))

    @unittest.skipUnless(sys.platform == "win32", "Windows readings")
    def test_the_readings_of_this_computer(self) -> None:
        self.assertGreater(jm.uptime_days(), 0)
        self.assertGreater(jm.free_memory_gb(), 0)

    def test_it_never_restarts_anything(self) -> None:
        source = Path(jm.__file__).read_text(encoding="utf-8")
        for word in ("subprocess", "os.system", "shutdown", "ExitWindows", "Restart-Computer"):
            self.assertNotIn(word, source)


class OwnerListTests(unittest.TestCase):
    def test_the_reminder_is_beside_the_decisions_not_one_of_them(self) -> None:
        groups = [{"kind": "labs", "count": 0, "items": [], "where": ""}]
        self.assertEqual(jarvis_owner.story({"groups": groups, "restart": {"text": "Χ."}}), "Χ.")
        self.assertEqual(jarvis_owner.story({"groups": groups, "restart": {"text": None}}),
                         "Δεν περιμένει τίποτα από σένα αυτή τη στιγμή.")
        one = [{"kind": "labs", "count": 1, "items": ["T3"], "where": "εδώ"}]
        text = jarvis_owner.story({"groups": one, "restart": {"text": "Χ."}})
        self.assertTrue(text.startswith("Περιμένουν εσένα 1 είδος απόφασης") and text.endswith(" Χ."), text)

    def test_the_owner_list_carries_it(self) -> None:
        with mock.patch.object(jm, "current", return_value={"uptime_days": 9.0, "free_gb": 4.0, "text": "Χ."}):
            self.assertEqual(jarvis_owner.pending(Path("no-such-folder"))["restart"]["text"], "Χ.")


if __name__ == "__main__":
    unittest.main()
