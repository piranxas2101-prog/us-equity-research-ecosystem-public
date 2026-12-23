"""The afternoon script holds logs/afternoon_session.lock open while it lives, so that an install can tell for certain
that it runs (owner's yes 2026-12-16). Windows releases the file when the script ends, also after a crash."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "start_trader_afternoon_session.ps1"
POWERSHELL = shutil.which("powershell.exe") or shutil.which("powershell")


def free(lock: Path) -> bool:
    try:
        with lock.open("r+b"):
            return True
    except PermissionError:
        return False


@unittest.skipUnless(POWERSHELL and sys.platform == "win32", "needs Windows PowerShell")
class SessionLockTests(unittest.TestCase):
    def start(self, folder: Path, tail: str, before: str = "") -> subprocess.Popen:
        text = SCRIPT.read_text(encoding="utf-8-sig")
        start = text.index("$lockBusy = $false")
        block = text[start:text.index("$sessionLock = Get-SessionLock\n", start) + 31]
        aside = text.index("# A second copy stands aside")
        block += "\n" + text[aside:text.index("\n}\n", aside) + 3]
        harness = folder / f"h{len(list(folder.glob('h*.ps1')))}.ps1"
        harness.write_text(f'$ErrorActionPreference = "Stop"\n$logDir = "{folder}"\n'
                           f'function Write-Log([string]$Text) {{ Write-Host "LOG $Text" }}\n'
                           f'function Show-Notice($a, $b) {{ Write-Host "NOTICE $b" }}\n{before}{block}\n{tail}\n', encoding="utf-8")
        return subprocess.Popen([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")

    def test_held_while_alive_readable_and_released_when_killed(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            first = self.start(folder, '[GC]::Collect(); "HELD"; Start-Sleep -Seconds 60')
            try:
                self.assertEqual(first.stdout.readline().strip(), "HELD")
                lock = folder / "afternoon_session.lock"
                self.assertFalse(free(lock))
                self.assertIn("pid=", lock.read_text(encoding="utf-8"))
                # owner 2026-12-21: a second copy stands aside, with a notice, and does nothing else
                out, _ = self.start(folder, '"GOES ON"').communicate(timeout=60)
                self.assertIn("LOG Another copy of the afternoon session holds the lock", out)
                self.assertIn("NOTICE", out)
                self.assertNotIn("GOES ON", out)
            finally:
                first.kill()
                first.communicate()
            for _ in range(50):
                if free(lock):
                    break
                time.sleep(0.1)
            self.assertTrue(free(lock))

    def test_a_moment_when_an_install_holds_the_file_does_not_lose_the_lock(self):
        # debug check 2026-12-16: the deploy command opens the file for an instant to see whether the session runs
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            # inside the harness, so that the timing does not depend on how fast PowerShell starts: the first wait ends it
            run = self.start(folder, '"taken $($null -ne $sessionLock)"', before=(
                '$other = [System.IO.File]::Open((Join-Path $logDir "afternoon_session.lock"), "OpenOrCreate", '
                '"ReadWrite", "ReadWrite")\nfunction Start-Sleep { $other.Dispose() }\n'))
            out, _ = run.communicate(timeout=60)
        self.assertIn("taken True", out)
        self.assertNotIn("not taken", out)

    def test_a_lock_held_by_another_program_does_not_stop_the_day(self):
        # code review 2026-12-21: a sync or backup tool holding the file is not a second session
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            with (folder / "afternoon_session.lock").open("w+b") as other:
                other.write(f"pid={os.getpid()} started=x".encode())
                other.flush()
                out, _ = self.start(folder, '"GOES ON"').communicate(timeout=60)
        self.assertIn("LOG Session lock not taken", out)
        self.assertIn("is not a session", out)
        self.assertIn("GOES ON", out)

    def test_an_old_pid_given_to_a_new_powershell_does_not_stop_the_day(self):
        # code review 2026-12-21: the file keeps the pid of an earlier session; Windows may give it to another program
        newer = subprocess.Popen([POWERSHELL, "-NoProfile", "-Command", "Start-Sleep -Seconds 60"])
        try:
            with tempfile.TemporaryDirectory() as name:
                folder = Path(name)
                with (folder / "afternoon_session.lock").open("w+b") as other:
                    other.write(f"pid={newer.pid} started=2026-01-01T09:00:00".encode())
                    other.flush()
                    out, _ = self.start(folder, '"GOES ON"').communicate(timeout=60)
        finally:
            newer.kill()
            newer.wait()
        self.assertIn("is not a session", out)
        self.assertIn("GOES ON", out)

    def test_a_lock_that_fails_for_another_reason_does_not_stop_the_day(self):
        # no other copy runs: the day goes on without the lock, as before (a whole session lost would be worse)
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "afternoon_session.lock").mkdir()  # cannot be opened as a file: not "in use"
            out, _ = self.start(folder, '"GOES ON"').communicate(timeout=60)
        self.assertIn("LOG Session lock not taken", out)
        self.assertIn("GOES ON", out)

    def test_a_worker_left_running_does_not_keep_the_lock(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            out = folder / "o.txt"
            (folder / "nap.py").write_text("import time\ntime.sleep(15)\n", encoding="utf-8")
            run = self.start(folder, f'$p = Start-Process -FilePath "{sys.executable}" -ArgumentList "nap.py" '
                                     f'-WorkingDirectory "{folder}" -PassThru -WindowStyle Hidden '
                                     f'-RedirectStandardOutput "{out}" -RedirectStandardError "{out}.err"; '
                                     '"worker $($p.Id)"; [Environment]::Exit(0)')
            worker = int(run.stdout.readline().split()[1])
            run.wait(timeout=60)
            self.assertTrue(free(folder / "afternoon_session.lock"))
            alive = subprocess.run(["tasklist", "/FI", f"PID eq {worker}"], capture_output=True, text=True, errors="replace")
            self.assertIn(str(worker), alive.stdout, "the worker must still run for this test to say anything")
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(worker)], capture_output=True)
            time.sleep(1)  # its folder goes next
            run.stdout.close()

    def test_taken_before_the_weekend_and_calendar_checks(self):
        text = SCRIPT.read_text(encoding="utf-8-sig")
        self.assertLess(text.index("$sessionLock = Get-SessionLock"), text.index("Weekend in New York"))
        self.assertLess(text.index("$sessionLock = Get-SessionLock"), text.index("$marketDay = Get-MarketDay"))


if __name__ == "__main__":
    unittest.main()
