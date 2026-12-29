"""Held positions are watched whatever happens to the new orders, and again after a restart (owner's yes 2026-12-16).

Before, a blocked preflight, a failed Koulis or a failed trader ended the launcher before any monitor started, and a
second start on the same day ("paper trading already started today") started none either."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SESSION = (ROOT / "start_trader_afternoon_session.ps1").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
LAUNCHER = (ROOT / "start_trader_paper_trading_today.ps1").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
MONITORS = (ROOT / "start_trader_position_monitors_today.ps1").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
POWERSHELL = shutil.which("powershell.exe") or shutil.which("powershell")


def function(name: str) -> str:
    start = SESSION.index(f"function {name}")
    return SESSION[start:SESSION.index("\n}\n", start) + 3]


@unittest.skipUnless(POWERSHELL and sys.platform == "win32", "needs Windows PowerShell")
class WatchTests(unittest.TestCase):
    def watch(self, reports: dict[str, dict], *, hour: float = 11.0, running: str = "") -> list[str]:
        """What Start-Watch starts, with stand-ins for the two monitor scripts."""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "output").mkdir()
            for agent, report in reports.items():
                (folder / "output" / f"{agent}_paper_trades_latest.json").write_text(json.dumps(report), encoding="utf-8")
            (folder / "start_trader_position_monitors_today.ps1").write_text(
                'param([string]$PythonExe, [string[]]$Agents)\n"day monitors: $($Agents -join \',\')"\n', encoding="utf-8")
            (folder / "start_multi_day_monitor_today.ps1").write_text(
                'param([string]$PythonExe, [switch]$UntilClose)\n"multi-day monitor until close: $UntilClose"\n',
                encoding="utf-8")
            harness = folder / "h.ps1"
            process = ('[pscustomobject]@{ CommandLine = "python.exe .\\alpaca_paper_position_monitor.py --open-report '
                       f'output\\{running}_paper_trades_latest.json" }}') if running else ""
            harness.write_text(
                f'$ErrorActionPreference = "Stop"\n$projectRoot = "{folder}"\n$python = "py"\n$marketClose = 16.0\n'
                'function Write-Log([string]$Text) { Write-Host "LOG $Text" }\n'
                'function Test-Registry([string]$When) { Write-Host "REGISTRY CHECKED ($When)" }\n'
                'function Invoke-Logged([scriptblock]$Block) { & $Block | ForEach-Object { Write-Host $_ }; return 0 }\n'
                f'function Get-CimInstance {{ {process} }}\n'
                f'function Get-Eastern {{ [datetime]::Today.AddHours({hour}) }}\n'
                f'{function("Start-Watch")}\nStart-Watch "a test"\n', encoding="utf-8")
            done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                                  capture_output=True, text=True, errors="replace", timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout.splitlines()

    def report(self, days: int = 0, openings: int = 1) -> dict:
        from datetime import datetime, timedelta

        when = datetime.now().astimezone() - timedelta(days=days)
        return {"run_timestamp": when.isoformat(), "openings": [{"ticker": "ABC"}] * openings}

    def test_the_held_positions_monitor_starts_even_with_no_report(self):
        out = self.watch({})
        self.assertIn("REGISTRY CHECKED (a test)", out)
        self.assertIn("multi-day monitor until close: True", out)
        self.assertFalse([x for x in out if x.startswith("day monitors")])

    def test_day_monitors_only_for_traders_with_openings_of_today(self):
        out = self.watch({"yankos": self.report(), "periklis": self.report(days=1)})
        self.assertIn("day monitors: yankos", out)
        self.assertIn("day monitors: yankos,periklis", self.watch({"yankos": self.report(), "periklis": self.report()}))
        out = self.watch({"yankos": self.report(openings=0)})
        self.assertFalse([x for x in out if x.startswith("day monitors")])

    def test_running_day_monitors_are_not_doubled(self):
        out = self.watch({"yankos": self.report()}, running="yankos")
        self.assertFalse([x for x in out if x.startswith("day monitors")])
        self.assertIn("multi-day monitor until close: True", out)

    def test_only_the_missing_trader_gets_its_monitor_back(self):
        # code review 2026-12-16 (B): one trader's monitor survived, the other's is gone
        out = self.watch({"yankos": self.report(), "periklis": self.report()}, running="yankos")
        self.assertIn("day monitors: periklis", out)

    def test_nothing_starts_after_the_close(self):
        self.assertFalse([x for x in self.watch({"yankos": self.report()}, hour=16.1) if "monitor" in x.split(":")[0]
                          and not x.startswith("LOG")])


@unittest.skipUnless(POWERSHELL and sys.platform == "win32", "needs Windows PowerShell")
class AfterCloseTests(unittest.TestCase):
    """2026-12-28: every step after the close ended with 0xC0000142 and the day was still marked as done, so a second
    start would have said "nothing to resume" and left the day without a report, ledger, learning and Jarvis."""

    def after_close(self, *, report_written: bool = True, **codes: int) -> tuple[bool, list[str]]:
        """Whether Invoke-AfterClose marked the day as done, and what it said, with stand-ins for the programs."""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            session = folder / "output" / "paper_session"
            session.mkdir(parents=True)
            day = "2026-12-28" if report_written else "2026-12-24"  # the report of the session before is still there
            (session / "session_report_latest.json").write_text(
                json.dumps({"session_date": day, "day_result": {"positions": 1, "average_result_pct": 0.5}}), encoding="utf-8")
            table = "; ".join(f'"{step.replace("_", " ")}" = {code}' for step, code in codes.items())
            harness = folder / "h.ps1"
            harness.write_text(
                f'$ErrorActionPreference = "Stop"\n$projectRoot = "{folder}"\n$python = "py"\n$log = "x.log"\n'
                f'$codes = @{{ {table} }}\n'
                'function Write-Log([string]$Text) { Write-Host "LOG $Text" }\n'
                'function Show-Notice([string]$Title, [string]$Text) { Write-Host "NOTICE $Title | $Text" }\n'
                'function Test-Registry([string]$When) { }\n'
                'function Invoke-Retried([string]$Name, [scriptblock]$Block) {\n'
                '    Write-Host "STEP $Name"; if ($codes.ContainsKey($Name)) { return $codes[$Name] }; return 0 }\n'
                'function Get-Eastern { [datetime]"2026-12-28T16:12:00" }\n'
                f'{function("Invoke-AfterClose")}\nInvoke-AfterClose $false\n', encoding="utf-8")
            done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                                  capture_output=True, text=True, errors="replace", timeout=120)
            marked = (session / "after_close_done_20261228.txt").exists()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        out = done.stdout.splitlines()
        self.assertEqual([x for x in out if x.startswith("STEP")],  # one that failed never keeps the next from running
                         ["STEP Session report", "STEP Ledger", "STEP Learning evaluation", "STEP Jarvis"])
        return marked, out

    def test_a_day_whose_steps_all_ran_is_done(self):
        marked, out = self.after_close()
        self.assertTrue(marked)
        self.assertTrue([x for x in out if x.startswith("NOTICE Jarvis")])
        self.assertFalse([x for x in out if "PROSOCHI" in x])

    def test_a_step_that_did_not_run_leaves_the_day_open_and_is_named(self):
        for step in ("Session report", "Ledger", "Learning evaluation", "Jarvis"):
            for code in (-1073741502, 1):
                with self.subTest(step=step, code=code):
                    marked, out = self.after_close(**{step.replace(" ", "_"): code})
                    self.assertFalse(marked)
                    self.assertTrue([x for x in out if x.startswith("NOTICE") and "PROSOCHI" in x and step in x])
                    self.assertTrue([x for x in out if x.startswith("LOG") and "not done" in x and step in x])

    def test_a_report_of_another_day_is_not_todays(self):
        self.assertFalse(self.after_close(report_written=False)[0])

    def test_jarvis_is_not_announced_as_ready_when_it_did_not_run(self):
        self.assertFalse([x for x in self.after_close(Jarvis=1)[1] if x.startswith("NOTICE Jarvis")])


class FlowTests(unittest.TestCase):
    def test_every_way_the_orders_can_stop_leads_to_the_watch(self):
        failed = SESSION.index("if ($tradeExit -ne 0)")
        self.assertLess(SESSION.index("$tradeExit = Invoke-Logged"), failed)
        self.assertIn("Start-Watch", SESSION[failed:failed + 400])
        self.assertIn("Show-Notice", SESSION[failed:failed + 400])
        self.assertIn("Start-Watch", SESSION[SESSION.index("Afternoon session stopped by an error"):])

    def test_a_second_start_resumes_before_any_other_step(self):
        resume = SESSION.index("# 0c. Started again on a day")
        self.assertLess(SESSION.index("Wait-Eastern 9 0\n"), resume)
        for later in ("# 0. One-off", '"preopen_check.py"', '"alpaca_account_preflight.py"'):
            self.assertLess(resume, SESSION.index(later), later)
        block = SESSION[resume:SESSION.index("# 0. One-off")]
        self.assertIn("if ($null -eq $sessionLock)", block)  # another copy runs: leave it alone
        self.assertIn("Start-Watch", block)
        self.assertNotIn("miltos", block.lower().replace("miltos is not started", ""))

    def test_a_restart_tries_the_lock_again_before_it_stands_aside(self):
        # code review 2026-12-16 (A): three failed tries are not proof that another copy runs
        block = SESSION[SESSION.index("# 0c. Started again on a day"):SESSION.index("# 0. One-off")]
        retry = block.index("$sessionLock = Get-SessionLock")
        self.assertLess(retry, block.index("Another copy of today's session is running"))
        self.assertIn("function Get-SessionLock", SESSION)

    def test_a_restart_finishes_the_after_close_steps_not_only_the_report(self):
        # code review 2026-12-16 (C): a stop between the report and Jarvis left the ledger unwritten
        block = SESSION[SESSION.index("# 0c. Started again on a day"):SESSION.index("# 0. One-off")]
        self.assertIn("after_close_done_", block)
        self.assertNotIn("session_report_latest.json", block)
        after = function("Invoke-AfterClose")
        self.assertGreater(after.index("after_close_done_"), after.index('"jarvis.py" "after-session"'))

    def test_the_launcher_marks_the_day_before_the_first_order(self):
        mark = LAUNCHER.index('Save-Run "orders_starting"')
        self.assertLess(LAUNCHER.index("$approvedIntentCount = [int]$approvedPayload.approved_count"), mark)
        self.assertLess(mark, LAUNCHER.index('".\\alpaca_paper_trader.py"'))
        self.assertIn('Save-Run "started"', LAUNCHER[mark:])

    def test_the_monitors_script_takes_a_list_of_traders(self):
        self.assertIn('[string[]]$Agents = @("yankos", "periklis")', MONITORS)
        self.assertIn("$Agents -contains $_.Name", MONITORS)


if __name__ == "__main__":
    unittest.main()
