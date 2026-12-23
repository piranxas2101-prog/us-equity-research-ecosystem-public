"""The afternoon session and the exchange calendar (owner 2026-12-16: a holiday must not run for nothing).

On Thanksgiving 2026-11-26 the whole session ran on a closed market: 195 approvals, six closes sent, 731 learning
records. On 2026-11-27 the market closed at 13:00 New York and the report still waited until 16:10."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import market_day

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "start_trader_afternoon_session.ps1"
POWERSHELL = shutil.which("powershell.exe") or shutil.which("powershell")


class MarketDayTests(unittest.TestCase):
    def test_holidays_are_closed(self):
        for day in (date(2026, 11, 26), date(2026, 12, 25), date(2027, 1, 1), date(2027, 1, 18)):
            with self.subTest(day=day):
                self.assertEqual(market_day.read(day), {"date": day.isoformat(), "session": "closed", "close": None,
                                                       "report_at": None})

    def test_normal_day_reports_ten_minutes_after_the_close(self):
        self.assertEqual(market_day.read(date(2026, 12, 23)),
                         {"date": "2026-12-23", "session": "open", "close": "16:00", "report_at": "16:10"})

    def test_early_close_reports_ten_minutes_after_the_early_close(self):
        day = market_day.read(date(2026, 12, 24))
        self.assertEqual((day["close"], day["report_at"]), ("13:00", "13:10"))

    def test_without_the_exchange_calendar_the_day_is_unknown(self):
        with mock.patch.object(market_day.trading_clock, "_calendar", return_value=None):
            self.assertEqual(market_day.read(date(2026, 12, 25))["session"], "unknown")

    def test_a_calendar_error_is_unknown(self):
        with mock.patch.object(market_day.trading_clock, "session", side_effect=ValueError("out of range")):
            self.assertEqual(market_day.read(date(2026, 12, 23))["session"], "unknown")


@unittest.skipUnless(POWERSHELL and sys.platform == "win32", "needs Windows PowerShell")
class AfternoonLauncherTests(unittest.TestCase):
    """The launcher's own lines, run with a stand-in for market_day.py and for every step that waits or rests."""

    def run_launcher_start(self, answer: str, seconds: int = 60, day: str = "2026-12-16") -> str:
        text = SCRIPT.read_text(encoding="utf-8-sig")
        start = text.index("function Get-MarketDay")
        function = text[start:text.index("\n}\n", start) + 3]
        start = text.index("    # 0a. Exchange calendar")
        block = text[start:text.index("    # 0. One-off", start)]
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "market_day.py").write_text(answer, encoding="utf-8")
            harness = folder / "harness.ps1"
            harness.write_text(
                f'$ErrorActionPreference = "Stop"\nSet-Location "{folder}"\n$python = "{sys.executable}"\n'
                'function Write-Log([string]$Text) { "LOG $Text" }\n'
                'function Show-Notice([string]$Title, [string]$Text) { "NOTICE" }\n'
                'function Invoke-Rest([string]$Reason, [string]$WaitFor = "") { "REST" }\n'
                'function Wait-Eastern([int]$Hour, [int]$Minute) { "WAIT ${Hour}:$Minute" }\n'
                f'function Get-Eastern {{ [datetime]"{day}" }}\n'
                f'{function.replace("[int]$Seconds = 60", f"[int]$Seconds = {seconds}")}\n{block}\n"GOES ON, report at $($reportAt[0]):$($reportAt[1]), '
                'close $marketClose, waits until $waitUntil, label $waitLabel"\n', encoding="utf-8")
            done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                                  capture_output=True, text=True, errors="replace", timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def test_a_closed_day_rests_before_any_step(self):
        out = self.run_launcher_start('print(\'{"date": "2026-12-16", "session": "closed", "report_at": null}\')')
        self.assertIn("No paper orders today: the New York exchange is closed", out)
        self.assertIn("REST", out)
        self.assertNotIn("WAIT", out)
        self.assertNotIn("GOES ON", out)

    def test_an_early_close_moves_the_report(self):
        out = self.run_launcher_start('print(\'{"date": "2026-12-16", "session": "open", "close": "13:00", "report_at": "13:10"}\')')
        self.assertIn("WAIT 9:0", out)
        self.assertIn("GOES ON, report at 13:10, close 13, waits until 13", out)

    def test_an_unknown_calendar_runs_as_before(self):
        # a real session is never skipped because the calendar could not be read
        for answer in ('print(\'{"session": "unknown", "report_at": null}\')', "raise SystemExit(3)",
                       "import sys; sys.stderr.write('warning'); print('not json')"):
            with self.subTest(answer=answer):
                out = self.run_launcher_start(answer)
                self.assertIn("calendar unknown", out)
                self.assertIn("GOES ON, report at 16:10, close 16, waits until 14", out)

    def test_a_stuck_calendar_never_holds_the_session(self):
        # debug check 2026-12-16: without a time limit a hang meant no closes, no orders, no watch on held positions
        for first in ("", 'print(\'{"date": "2026-12-16", "session": "closed"}\', flush=True); '):
            with self.subTest(first=first):
                out = self.run_launcher_start(first + "import time; time.sleep(20)", seconds=3)
                self.assertIn("calendar unknown (no answer in 3 seconds)", out)
                self.assertIn("GOES ON, report at 16:10", out)

    def test_closed_needs_a_clean_exit_and_todays_date(self):
        closed = 'print(\'{"date": "2026-12-16", "session": "closed"}\')'
        self.assertIn("calendar unknown (exit code 3", self.run_launcher_start(closed + "; raise SystemExit(3)"))
        self.assertIn("calendar unknown (answer for 2026-12-16)", self.run_launcher_start(closed, day="2026-12-17"))

    def test_the_log_says_why_the_calendar_is_unknown(self):
        out = self.run_launcher_start("raise ImportError('no calendar here')")
        self.assertIn("calendar unknown (exit code 1: ImportError: no calendar here)", out)

    def test_the_wait_is_written_as_a_clock_time(self):
        out = self.run_launcher_start('print(\'{"date": "2026-12-16", "session": "open", "close": "13:30", '
                                      '"report_at": "13:40"}\')')
        self.assertIn("label 13:30", out)

    def entry_reason(self, close: float, hour: float) -> str:
        text = SCRIPT.read_text(encoding="utf-8-sig")
        start = text.index("    # Entry cutoff")
        block = text[start:text.index("    if ($null -ne $reason) {", start)]
        harness = (f'$ErrorActionPreference = "Stop"\n$reason = $null\n$marketClose = {close}\n'
                   f'function Get-Eastern {{ (Get-Date).Date.AddHours({hour}) }}\n{block}\n"reason=$reason"\n')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "harness.ps1"
            path.write_text(harness, encoding="utf-8")
            done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)],
                                  capture_output=True, text=True, errors="replace", timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout.strip().splitlines()[-1]

    def test_no_orders_once_the_market_has_closed_early(self):
        # code review 2026-12-16: 12-24, the fallback research ends at 13:30 and the traders would start after the close
        self.assertIn("has closed", self.entry_reason(13.0, 13.5))
        self.assertIn("has closed", self.entry_reason(13.0, 13.0))
        self.assertEqual(self.entry_reason(13.0, 12.5), "reason=")

    def test_the_normal_entry_cutoff_is_unchanged(self):
        self.assertEqual(self.entry_reason(16.0, 14.9), "reason=")
        self.assertIn("15:00 New York entry cutoff", self.entry_reason(16.0, 15.1))

    def test_both_waits_for_research_end_at_the_early_close(self):
        text = SCRIPT.read_text(encoding="utf-8-sig")
        self.assertEqual(text.count(".Date.AddHours($waitUntil)"), 2)
        self.assertNotIn(".Date.AddHours(14)", text)

    def test_the_holiday_rest_waits_for_the_morning_jarvis_pass(self):
        # code review 2026-12-16: after a late nightly its Jarvis pass may still run when the task starts at 15:00
        line = next(x for x in SCRIPT.read_text(encoding="utf-8-sig").splitlines()
                    if 'Invoke-Rest "The New York exchange is closed today"' in x)
        self.assertIn('"jarvis\\.py"', line)

    def test_jarvis_reads_the_holiday_line_as_a_day_without_orders(self):
        # jarvis_health finds this sentence in the log; rewording it would turn the holiday into "the session ran"
        import jarvis_health

        text = SCRIPT.read_text(encoding="utf-8-sig")
        line = next(x for x in text.splitlines() if "exchange is closed (holiday)" in x)
        message = line.split('Write-Log "', 1)[1].rsplit('"', 1)[0]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "logs").mkdir()
            (root / "logs" / "afternoon_session_20261225_150000.log").write_text(
                f"2026-12-25T15:00:02 {message}\n", encoding="utf-8")
            step = next(s for s in jarvis_health.session_health(root, "2026-12-25") if s.name == "session")
        self.assertEqual(step.state, "ok")
        self.assertIn("exchange is closed", step.detail)

    def test_the_calendar_is_read_before_anything_reaches_the_broker(self):
        text = SCRIPT.read_text(encoding="utf-8-sig")
        check = text.index("$marketDay = Get-MarketDay")
        for step in ('"preopen_check.py"', '"alpaca_account_preflight.py"', '"alpaca_short_gate_data.py"',
                     "Start-Watch \"the launcher", '"fallback_research_latest'):
            if step in text:
                self.assertLess(check, text.rindex(step), step)
        self.assertIn("Wait-Eastern $reportAt[0] $reportAt[1]", text)
        self.assertNotIn("Wait-Eastern 16 10", text)


if __name__ == "__main__":
    unittest.main()
