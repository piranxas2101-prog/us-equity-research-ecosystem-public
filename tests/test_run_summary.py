"""The Run page (owner 2027-01-01): what went wrong in words, the step that runs now, unknown stays unknown."""
from __future__ import annotations

import unittest

from daily_pipeline import BLOCKS, STEPS
from run_summary import figures, nights, problems, steps


def state(status, *stages):
    return {"status": status, "stages": [{"name": n, "status": s, "seconds": 1.0} for n, s in stages]}


class RunSummaryTests(unittest.TestCase):
    def test_the_running_step_is_the_first_one_not_written_yet(self):
        first, second, third = list(STEPS)[:3]
        info = steps(state("running", (first, "completed"), (second, "skipped")), STEPS, BLOCKS)
        self.assertEqual((info["current_step"], len(info["steps"])), (third, len(STEPS)))
        self.assertEqual(info["steps"][0]["does"], STEPS[first].does)
        self.assertIsNone(steps(state("failed", (first, "failed")), STEPS, BLOCKS)["current_step"])
        self.assertIsNone(steps(None, STEPS, BLOCKS))

    def test_a_clean_run_has_no_problem_and_a_silent_one_is_unknown(self):
        self.assertEqual(problems({"technical_errors": 0, "agent_audit_status": "pass"}, [], None), [])
        self.assertEqual(problems({}, [], None), ["Άγνωστο αν είχε τεχνικά σφάλματα", "Άγνωστο αν πέρασε ο έλεγχος των agents"])

    def test_problems_are_said_in_words(self):
        rows = steps(state("completed_with_warnings", ("control_plane_batch", "warning"), ("news_watch", "warning"), ("babis", "failed")), STEPS, BLOCKS)["steps"]
        run = {"technical_errors": 9, "agent_audit_status": "failed"}
        said = problems(run, rows, {"batch_failed": "2"})
        self.assertEqual(said[:2], ["9 τεχνικά σφάλματα", "Ο έλεγχος των agents δεν πέρασε"])
        self.assertIn("Σε 2 εταιρείες δεν φτιάχτηκε ο φάκελος στοιχείων", said)
        self.assertIn(f"Δεν έκλεισε καθαρά το βήμα: {STEPS['news_watch'].does}", said)
        self.assertIn(f"Σταμάτησε στο βήμα: {STEPS['babis'].does}", said)
        self.assertIn(f"Δεν έκλεισε καθαρά το βήμα: {STEPS['control_plane_batch'].does}", problems(run, rows, None))

    def test_nights_keep_the_order_and_the_unknown(self):
        history = [{"run_id": "run_small", "wall_hours": "1"}] + [
            {"run_id": f"full_research_{i:02}", "wall_hours": "" if i == 19 else "5.5", "status": "failed" if i == 18 else "completed"} for i in range(20)]
        shown = nights(history)
        self.assertEqual((len(shown), shown[-1]["run_id"], shown[-1]["hours"], shown[-2]["failed"], shown[0]["failed"]),
                         (14, "full_research_19", None, True, False))
        self.assertEqual(figures({"shortlist": "1231", "petros_candidate": ""}),
                         {"shortlist": 1231.0, "petros_candidate": None, "petros_verdict_changes": None})


if __name__ == "__main__":
    unittest.main()
