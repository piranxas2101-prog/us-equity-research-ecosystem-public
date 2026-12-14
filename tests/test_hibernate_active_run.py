"""hibernate_if_idle.ps1 must not mistake an unrelated program for an active run (2026-12-14: the fallback run of
11-12 was left in "running" and its PID had been given to another program, so the computer stayed on).

The script always runs with -DryRun, in a temporary copy: it decides and logs, it never hibernates the computer.
"""
from __future__ import annotations

from datetime import datetime, timedelta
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
FALLBACK = "fallback_research_latest.json"
NIGHTLY = "full_research_control_plane_background_latest.json"


@unittest.skipUnless(sys.platform == "win32" and POWERSHELL, "Windows PowerShell only")
class HibernateActiveRunTests(unittest.TestCase):
    def decide(self, name: str, pid: int, started_at: datetime) -> str:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for script in ("hibernate_if_idle.ps1", "run_pointer.ps1"):
                shutil.copy(ROOT / script, root / script)
            (root / "output").mkdir()
            (root / "scanner_config.json").write_text(json.dumps(
                {"power": {"hibernate_after_nightly": True, "hibernate_idle_minutes": 10_000_000}}), encoding="utf-8")
            (root / "output" / name).write_text(json.dumps(
                {"run_id": "run_x", "status": "running", "pid": pid, "started_at": started_at.astimezone().isoformat()}),
                encoding="utf-8")
            log = root / "log.txt"
            done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                   str(root / "hibernate_if_idle.ps1"), "-LogPath", str(log), "-Reason", "test",
                                   "-DryRun"], capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            return log.read_text(encoding="utf-8-sig")

    def test_a_reused_pid_is_not_an_active_fallback_run(self):
        # this very test process is a python that started long after the recorded run
        self.assertNotIn("still active", self.decide(FALLBACK, os.getpid(), datetime.now() - timedelta(days=32)))

    def test_a_program_that_is_not_python_is_not_the_fallback_run(self):
        other = subprocess.Popen(["cmd.exe", "/c", "pause"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        try:
            self.assertNotIn("still active", self.decide(FALLBACK, other.pid, datetime.now()))
        finally:
            other.communicate(b"\n")

    def test_a_live_fallback_run_keeps_the_computer_on(self):
        self.assertIn("Fallback research run_x is still active", self.decide(FALLBACK, os.getpid(), datetime.now()))

    def test_nightly_pointer_reused_pid_is_not_active_and_a_live_one_is(self):
        run = subprocess.Popen([POWERSHELL, "-NoProfile", "-Command", "[Console]::In.ReadLine()"],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        try:
            self.assertIn("Research run run_x is still active", self.decide(NIGHTLY, run.pid, datetime.now()))
            self.assertNotIn("still active", self.decide(NIGHTLY, run.pid, datetime.now() - timedelta(days=32)))
        finally:
            run.communicate(b"\n")


if __name__ == "__main__":
    unittest.main()
