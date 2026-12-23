"""The afternoon session's wait for a research run (owner's yes 2026-12-22).

On 2026-12-21 the fallback research died at 11:12, seconds after it began, and its files stayed "running". The session
waited for it until 14:00 New York and the 146 held positions had no monitor from the open until then. A run whose
process is gone is no longer waited for, and the held positions are watched from 09:35 New York whatever is waited for.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which("powershell.exe") or shutil.which("powershell")
SESSION = (ROOT / "start_trader_afternoon_session.ps1").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
GONE_PID = 2 ** 31 - 4  # no Windows process has it


@unittest.skipUnless(POWERSHELL and sys.platform == "win32", "needs Windows PowerShell")
class SessionWaitTests(unittest.TestCase):
    def wait(self, *, pid: int | None, hour: float = 9.0, state: str | None = "running", ends_after: int | None = None,
             late_run: bool = False, monitor_fails: bool = False, registry_fails: bool = False) -> dict:
        """The script's own wait steps (0 and 0b) and its order decision, on a clock that each sleep moves forward."""
        steps = SESSION[SESSION.index("    # 0. One-off"):SESSION.index("    # 1. Pre-open check")]
        start = SESSION.index("\n    if ($null -ne $fallbackState -and [string]") + 1
        stand_in = SESSION[start:SESSION.index("\n    }\n", start) + 7]
        helpers = ""
        if "function Start-HeldWatch" in SESSION:
            at = SESSION.index("$script:heldWatchStarted")
            helpers = SESSION[at:SESSION.index("\n}\n", SESSION.index("function Start-HeldWatch")) + 3]
        now = datetime.now().astimezone()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copy(ROOT / "run_pointer.ps1", root / "run_pointer.ps1")
            output = root / "output"
            (output / "pipeline_runs" / "run_x").mkdir(parents=True)
            (root / "scanner_config.json").write_text(json.dumps({"paper_session": {
                "fallback_research": "off" if late_run else "on",
                "wait_for_late_run_date": f"{now:%Y-%m-%d}" if late_run else ""}}), encoding="utf-8")
            (output / "full_research_control_plane_background_latest.json").write_text(json.dumps(
                {"run_id": "nightly", "status": "running_pipeline" if late_run else "failed", "pid": pid,
                 "started_at": now.isoformat(), "finished_at": ""}), encoding="utf-8")
            (output / "fallback_research_latest.json").write_text(json.dumps(
                {"date": f"{now:%Y-%m-%d}", "run_id": "run_x", "reason": "test", "status": "running", "pid": pid,
                 "started_at": now.isoformat()}), encoding="utf-8")
            state_path = output / "pipeline_runs" / "run_x" / "pipeline_state.json"
            if state:
                state_path.write_text(json.dumps({"run_id": "run_x", "status": state}), encoding="utf-8")
            (root / "start_multi_day_monitor_today.ps1").write_text(
                'param([string]$PythonExe, [switch]$UntilClose)\n'
                + ('throw "no monitor"\n' if monitor_fails else
                   '"until close: $UntilClose" | Add-Content (Join-Path $PSScriptRoot "monitor.txt")\n'), encoding="utf-8")
            finish = (f'if ($script:sleeps -eq {ends_after}) {{ \'{{"run_id":"run_x","status":"completed","finished_at":"x"}}\''
                      f' | Set-Content -LiteralPath "{state_path}" }}') if ends_after else ""
            (root / "h.ps1").write_text(
                '$ErrorActionPreference = "Stop"\n'
                f'$projectRoot = "{root}"\n$python = "py"\n$log = Join-Path $projectRoot "run.log"\n'
                '. (Join-Path $projectRoot "run_pointer.ps1")\n'
                '$script:sleeps = 0; $script:seconds = 0\n'
                # the session's limits on a normal day (market_day.py): the waits end at 14:00 New York
                '$waitUntil = 14.0; $waitLabel = "14:00"; $marketClose = 16.0\n'
                'function Write-Log([string]$Text) { $Text | Add-Content -LiteralPath $log }\n'
                'function Show-Notice($a, $b) { }\n'
                + ('function Test-Registry([string]$When) { throw "no python" }\n' if registry_fails else
                   'function Test-Registry([string]$When) { $When | Add-Content (Join-Path $projectRoot "registry.txt") }\n') +
                'function Invoke-Logged([scriptblock]$Block) { & $Block | Out-Null; return 0 }\n'
                f'function Get-Eastern {{ (Get-Date).Date.AddHours({hour}).AddSeconds($script:seconds) }}\n'
                'function Start-Sleep([int]$Seconds) { $script:sleeps++; $script:seconds += $Seconds\n'
                f' {finish}\n if ($script:sleeps -gt 400) {{ throw "waited too long" }} }}\n'
                + helpers + steps +
                '$pointer = [pscustomobject]@{ run_id = "nightly"; status = "failed"; finished_at = "" }\n' + stand_in +
                '@{ status = $pointer.status; run_id = $pointer.run_id; minutes = $script:seconds / 60 } |'
                ' ConvertTo-Json -Compress\n', encoding="utf-8")
            done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(root / "h.ps1")],
                                  capture_output=True, text=True, errors="replace", timeout=120)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            result = json.loads(done.stdout.strip().splitlines()[-1])
            watched = root / "monitor.txt"
            result["monitor"] = watched.read_text(encoding="utf-8-sig").splitlines() if watched.is_file() else []
            checked = root / "registry.txt"
            result["registry"] = checked.read_text(encoding="utf-8-sig").splitlines() if checked.is_file() else []
            result["log"] = (root / "run.log").read_text(encoding="utf-8-sig", errors="replace")
            return result

    def test_a_dead_fallback_is_not_waited_for_and_gives_no_orders(self):
        got = self.wait(pid=GONE_PID)
        self.assertLessEqual(got["minutes"], 5)
        self.assertEqual((got["run_id"], got["status"]), ("run_x", "interrupted"))
        self.assertIn("process is gone", got["log"])
        self.assertEqual(got["monitor"], [])  # before 09:35: the normal steps start it

    def test_a_pid_taken_by_another_program_is_a_dead_fallback(self):
        other = subprocess.Popen(["cmd.exe", "/c", "pause"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        try:
            self.assertEqual(self.wait(pid=other.pid)["status"], "interrupted")
        finally:
            other.communicate(b"\n")

    def test_a_fallback_that_died_before_its_first_state_file(self):
        self.assertEqual(self.wait(pid=GONE_PID, state=None)["status"], "interrupted")

    def test_a_run_that_ends_while_its_process_closes_is_read_as_finished(self):
        self.assertEqual(self.wait(pid=GONE_PID, ends_after=1)["status"], "completed")

    def test_a_live_fallback_is_waited_for_and_the_held_positions_are_watched_meanwhile(self):
        got = self.wait(pid=os.getpid())  # this python, started before the record
        self.assertEqual(got["status"], "running")
        self.assertGreaterEqual(got["minutes"], 299)  # 09:00 -> 14:00 New York, as the owner chose
        self.assertEqual(got["monitor"], ["until close: True"])  # once
        # an unreadable registry is told at 09:35, not only after the wait (code review 2026-12-22)
        self.assertEqual(got["registry"], ["during the research wait"])  # once

    def test_a_live_fallback_before_0935_starts_no_monitor(self):
        got = self.wait(pid=os.getpid(), ends_after=20)
        self.assertEqual((got["status"], got["monitor"], got["registry"]), ("completed", [], []))

    def test_the_monitor_failing_to_start_does_not_end_the_session(self):
        got = self.wait(pid=os.getpid(), monitor_fails=True)
        self.assertEqual(got["status"], "running")
        self.assertIn("could not start", got["log"])

    def test_a_registry_check_that_fails_does_not_end_the_session(self):
        got = self.wait(pid=os.getpid(), registry_fails=True)
        self.assertEqual((got["status"], got["monitor"]), ("running", ["until close: True"]))
        self.assertIn("could not start", got["log"])

    def test_the_wait_for_a_late_nightly_watches_them_too(self):
        run = subprocess.Popen([POWERSHELL, "-NoProfile", "-Command", "[Console]::In.ReadLine()"],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        try:
            self.assertEqual(self.wait(pid=run.pid, late_run=True)["monitor"], ["until close: True"])
        finally:
            run.communicate(b"\n")


if __name__ == "__main__":
    unittest.main()
