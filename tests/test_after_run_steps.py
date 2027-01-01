"""After the research is complete, a failed learning or report step is a warning: it must not mark the run failed and
start the fallback research in its place (owner 2026-12-16)."""
import json
import os
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


@unittest.skipUnless(os.name == "nt" and os.path.exists(POWERSHELL), "Windows PowerShell 5.1 is required")
class AfterRunStepTests(unittest.TestCase):
    def run_steps(self, body: str) -> dict:
        script = ("$ErrorActionPreference = 'Stop'; $state = [ordered]@{}; "
                  f". '{ROOT / 'after_run_steps.ps1'}'; {body}; "
                  "'JSON:' + ($state | ConvertTo-Json -Depth 5 -Compress)")
        result = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.startswith("JSON:"))
        return json.loads(line[5:])

    def test_a_step_that_succeeds_records_its_time_and_no_warning(self):
        state = self.run_steps("$state.ok = Invoke-AfterRunStep $state 'reports' { cmd /c exit 0 }")
        self.assertIs(state["ok"], True)
        self.assertGreaterEqual(state["after_run_seconds"]["reports"], 0)
        self.assertNotIn("after_run_warnings", state)

    def test_a_failing_program_is_a_named_warning_and_the_next_step_runs(self):
        state = self.run_steps("$state.first = Invoke-AfterRunStep $state 'learning_record' { cmd /c exit 3 }; "
                               "$state.second = Invoke-AfterRunStep $state 'reports' { cmd /c exit 0 }")
        self.assertEqual((state["first"], state["second"]), (False, True))
        self.assertEqual(state["after_run_warnings"], ["learning_record: exit code 3"])
        self.assertEqual(set(state["after_run_seconds"]), {"learning_record", "reports"})

    def test_an_exception_is_a_warning_too(self):
        state = self.run_steps("[void](Invoke-AfterRunStep $state 'learning_evaluation' { throw 'no file' })")
        self.assertEqual(state["after_run_warnings"], ["learning_evaluation: no file"])

    def test_the_second_program_of_a_step_does_not_hide_the_first_failure(self):
        state = self.run_steps("[void](Invoke-AfterRunStep $state 'reports' { cmd /c exit 4 } { cmd /c exit 0 })")
        self.assertEqual(state["after_run_warnings"], ["reports: exit code 4"])

    def test_every_failure_of_a_step_is_named(self):
        state = self.run_steps("[void](Invoke-AfterRunStep $state 'reports' { cmd /c exit 4 } { cmd /c exit 5 })")
        self.assertEqual(state["after_run_warnings"], ["reports: exit code 4; exit code 5"])

    def test_a_harmless_line_on_stderr_is_no_failure_when_the_caller_merges_the_streams(self):
        # the launcher sends its streams to files, where this does not happen; a caller with *>&1 met it (debug 2026-12-16)
        state = self.run_steps("$state.ok = $false; & { $state.ok = Invoke-AfterRunStep $state 'reports' "
                               "{ cmd /c 'echo warn 1>&2' } } *>&1 | Out-Null")
        self.assertIs(state["ok"], True)
        self.assertNotIn("after_run_warnings", state)

    def test_what_a_program_prints_stays_out_of_the_result(self):
        state = self.run_steps("$state.ok = Invoke-AfterRunStep $state 'reports' { cmd /c echo hello }")
        self.assertIs(state["ok"], True)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        text = (ROOT / "run_full_research_control_plane.ps1").read_text(encoding="utf-8-sig")
        self.before, self.after = text.split("# AFTER THE RESEARCH", 1)

    def test_the_completeness_guards_still_fail_the_run(self):
        for guard in ("Full-universe guard failed", "All-listed guard failed", "Routing guard failed", "Incomplete scan",
                      "Research run receipt failed"):
            self.assertIn(f'throw "{guard}', self.before)

    def test_a_run_with_a_failed_step_asks_for_a_look_and_does_not_claim_an_evaluation(self):
        # run_status_rule.py reads the failed steps from the pointer (tests/test_run_status_rule.py), so the launcher
        # writes them there right before it asks, and the default stays "needs a look"
        before_rule = self.after.split('Invoke-AfterRunStep $state "run_status"', 1)[0].rstrip().splitlines()
        self.assertIn("Set-Content -LiteralPath $pointer", before_rule[-2])
        self.assertIn('$state.status = "completed_review_required"', self.after)
        self.assertIn('elseif (-not $recorded) { "no_episodes" }', self.after)

    def test_only_a_changed_decision_fails_the_run_after_the_research(self):
        body = self.after.split("} catch {", 1)[0]
        throws = [line.strip() for line in body.splitlines() if "throw " in line and "#" not in line.split("throw")[0]]
        self.assertEqual(len(throws), 1, throws)
        self.assertIn("contract failed", throws[0])
        for program in ("record_agent_learning_run.py", "fundamental_learning_evaluator.py", "outcome_evaluator.py",
                        "trader_calibration.py", "agent_learning_control_plane.py", "analyst_report.py",
                        "research_portal.py"):
            self.assertIn(program, body)


if __name__ == "__main__":
    unittest.main()
