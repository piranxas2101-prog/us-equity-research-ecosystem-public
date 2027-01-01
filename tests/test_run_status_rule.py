"""The label of a finished nightly: completed, or completed with something to look at (run_status_rule.py)."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import tempfile
import unittest

import daily_agent_report
import run_performance_log
import run_status_rule as rule

GOOD = {"run_id": "full_research_now", "technical_errors": 0, "failed_error_checks": 0, "batch_failed": 0, "agent_audit": "pass",
        "after_run_warnings": None, "gaps_open": 1066, "gap_sector_evidence_partial": 830, "shortlist": 1231,
        "symbols_expected": 780, "symbols_judged": 778}
HISTORY = [{"run_id": f"r{i}", "status": "completed_review_required", "gaps_open": "420", "gap_sector_evidence_partial": "180",
            "shortlist": "1230"} for i in range(14)]


def codes(row, history=HISTORY):
    return [reason["code"] for reason in rule.judge(row, history)["reasons"]]


class JudgeTests(unittest.TestCase):
    def test_a_night_like_the_others_is_completed(self):
        self.assertEqual(rule.judge(GOOD, HISTORY), {"status": "completed", "reasons": []})

    def test_a_night_without_the_last_close_asks_for_a_look(self):
        judged = rule.judge({**GOOD, "symbols_judged": 6}, HISTORY)
        self.assertEqual(judged["status"], "completed_review_required")
        self.assertEqual([r["code"] for r in judged["reasons"]], ["missing_closes"])
        self.assertIn("774 από 780", judged["reasons"][0]["text"])

    def test_each_problem_has_its_own_reason(self):
        for change, code in (({"technical_errors": 2}, "technical_errors"), ({"failed_error_checks": 1}, "failed_error_checks"),
                             ({"batch_failed": 1}, "batch_failed"), ({"agent_audit": "fail"}, "agent_audit"),
                             ({"after_run_warnings": ["reports: exit code 1"]}, "after_run_warnings"),
                             ({"gaps_open": 1200}, "gaps")):
            self.assertEqual(codes({**GOOD, **change}), [code])

    def test_an_unknown_figure_never_counts_as_good(self):
        for change, code in (({"symbols_judged": None}, "missing_closes_unknown"), ({"symbols_expected": None}, "missing_closes_unknown"),
                             ({"symbols_expected": 0, "symbols_judged": 0}, "missing_closes_unknown"),
                             ({"technical_errors": None}, "technical_errors_unknown"), ({"batch_failed": None}, "batch_failed_unknown"),
                             ({"failed_error_checks": None}, "failed_error_checks_unknown"), ({"agent_audit": None}, "agent_audit"),
                             ({"shortlist": None}, "gaps_unknown"), ({"gap_sector_evidence_partial": ""}, "gaps_unknown")):
            self.assertEqual(codes({**GOOD, **change}), [code], change)
        self.assertEqual(codes(GOOD, HISTORY[:4]), ["gaps_unknown"])

    def test_gaps_grow_with_the_shortlist(self):
        self.assertEqual(codes({**GOOD, "gaps_open": 1100, "shortlist": 1400}), [])
        self.assertEqual(codes({**GOOD, "gaps_open": 1100}), ["gaps"])

    def test_a_failed_run_and_the_run_itself_are_no_history(self):
        odd = {"gaps_open": "9999", "gap_sector_evidence_partial": "0", "shortlist": "1"}
        extra = [{"run_id": f"f{i}", "status": "failed", **odd} for i in range(20)]
        extra.append({"run_id": GOOD["run_id"], "status": "completed", **odd})
        self.assertEqual(codes({**GOOD, "gaps_open": 1200}, HISTORY + extra), ["gaps"])


class CommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.art = self.root / "output" / "runs" / "full_research_now" / "artifacts"
        self.art.mkdir(parents=True)
        self.write(self.root / rule.POINTER, {"run_id": "full_research_now", "technical_errors": 0, "agent_audit_status": "pass"})
        self.write(self.root / "output" / "research_run_receipt_latest.json", {
            "run_id": "full_research_now", "gap_total_open": 1066, "review_reasons": {"failed_error_checks": 0},
            "gap_breakdown": [{"status": "open", "reason_code": "sector_evidence_partial", "count": 830},
                              {"status": "open", "reason_code": "no_data", "count": 236},
                              {"status": "closed", "reason_code": "sector_evidence_partial", "count": 5}]})
        self.write(self.art / "fundamental_control_plane_batch_latest.json", {"counts": {"failed": 0}})
        self.write(self.art / "babis_shortlist_latest.json", {"shortlist_total": 1231})
        self.trader("2026-12-30")
        with (self.root / "output" / run_performance_log.CSV_NAME).open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(HISTORY[0]))
            writer.writeheader()
            writer.writerows(HISTORY)

    def write(self, path, payload):
        path.write_text(json.dumps(payload), encoding="utf-8")

    def trader(self, session):
        self.write(self.art / "yankos_strategy_latest.json", {"results": [
            {"ticker": t, "strategy_expected_session": "2026-12-30", "strategy_session": session} for t in ("A", "A", "B")] + [{"ticker": "C"}]})

    def run_rule(self):
        self.assertEqual(rule.main(["--root", str(self.root), "--run-id", "full_research_now"]), 0)
        return json.loads((self.root / rule.OUTPUT).read_text(encoding="utf-8"))

    def test_the_files_of_the_run_give_the_label(self):
        result = self.run_rule()
        self.assertEqual((result["run_id"], result["status"], result["reasons"]), ("full_research_now", "completed", []))
        self.assertEqual((result["figures"]["symbols_expected"], result["figures"]["symbols_judged"]), (2, 2))
        self.trader("2026-12-29")
        self.assertEqual([r["code"] for r in self.run_rule()["reasons"]], ["missing_closes"])

    def test_files_of_another_run_are_unknown(self):
        self.write(self.root / "output" / "research_run_receipt_latest.json", {"run_id": "other", "gap_total_open": 0})
        self.write(self.root / rule.POINTER, {"run_id": "other", "technical_errors": 0, "agent_audit_status": "pass"})
        self.assertEqual({r["code"] for r in self.run_rule()["reasons"]},
                         {"technical_errors_unknown", "failed_error_checks_unknown", "agent_audit", "gaps_unknown"})


class ReportAndLauncherTests(unittest.TestCase):
    def test_the_daily_report_names_the_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            text = "\n".join(daily_agent_report._attention_section(Path(folder), None, {
                "status": "completed_review_required", "technical_errors": 2, "status_reasons": [
                    {"code": "technical_errors", "text": "τεχνικά σφάλματα: 2"},
                    {"code": "missing_closes", "text": "ο Yankos δεν μπορούσε να κρίνει 774 από 780 μετοχές"}]}))
        self.assertIn("- Ο Yankos δεν μπορούσε να κρίνει 774 από 780 μετοχές.", text)
        self.assertEqual(text.lower().count("τεχνικά σφάλματα: 2"), 1)

    def test_the_launcher_asks_for_a_look_unless_the_rule_says_completed(self):
        text = (rule.ROOT / "run_full_research_control_plane.ps1").read_text(encoding="utf-8-sig")
        step = text.index('Invoke-AfterRunStep $state "run_status"')
        self.assertGreater(step, text.index('Invoke-AfterRunStep $state "reports"'))
        default = text.index('$state.status = "completed_review_required"')
        self.assertLess(step, default)
        self.assertLess(default, text.index('$state.status = "completed" }'))


if __name__ == "__main__":
    unittest.main()
