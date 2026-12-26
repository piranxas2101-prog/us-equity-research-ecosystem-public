from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest

import jarvis_checks
import overextension_return_shadow as ors
import shadow_verdict_lock as vl

ROOT = Path(__file__).resolve().parents[1]


def rec(day, ticker="A", excess=2.0, beta=2.0, *, kind="shadow_candidate", agent="yankos", direction="short",
        playbook="mean_reversion_overextension"):
    holds = {} if excess is None else {"week": {"fixed": {"excess_pct": excess, "beta_excess_pct": beta}}}
    return {"record_id": f"{kind}-{ticker}-{day}", "kind": kind, "agent": agent, "playbook": playbook,
            "direction": direction, "ticker": ticker, "session_date": str(day), "holds": holds}


def days(count, start=ors.JUDGED_FROM):
    return [start + timedelta(days=i) for i in range(count)]


def sample(count, value):
    return [rec(d, excess=value + (0.3 if i % 2 else -0.3), beta=value + (0.3 if i % 2 else -0.3))
            for i, d in enumerate(days(count))]


class OverextensionReturnTests(unittest.TestCase):
    def report(self, records, today=date(2028, 6, 1), root=None, write_lock=False):
        with tempfile.TemporaryDirectory() as folder:
            return ors.run(records, root=root or Path(folder), write_lock=write_lock, today=today)

    def test_the_rules_are_the_registered_ones(self):
        self.assertEqual((ors.JUDGED_FROM, ors.DEADLINE, ors.SESSIONS, ors.MIN_EFFECT, ors.COST, ors.BLOCK),
                         (date(2026, 12, 28), "2028-06-30", 100, 0.5, 0.5, 5))

    def test_until_the_final_reading_only_counts_are_shown(self):
        report = self.report(sample(99, 7.77))
        self.assertEqual(report["verdict"], ors.COLLECTING)
        self.assertEqual(report["counts"]["sessions"], 99)
        self.assertIsNone(report["judged"])
        text = json.dumps(report) + ors.render(report)
        self.assertNotIn("7.77", text)
        self.assertNotIn("mean", json.dumps(report))

    def test_a_hundred_good_sessions_pass_net_of_the_cost(self):
        report = self.report(sample(100, 2.0))
        self.assertEqual(report["verdict"], ors.PASS)
        self.assertAlmostEqual(report["judged"]["excess"]["mean"], 1.5)
        self.assertEqual(self.report(sample(100, 0.9))["verdict"], ors.NO_GAIN)  # 0.4 net: above 0, below the limit

    def test_both_yardsticks_must_pass(self):
        records = [rec(d, excess=2.0, beta=0.0) for d in days(100)]
        self.assertEqual(self.report(records)["verdict"], ors.NO_GAIN)

    def test_only_the_first_hundred_sessions_are_read(self):
        late = [rec(d, excess=-50.0, beta=-50.0) for d in days(20, ors.JUDGED_FROM + timedelta(days=100))]
        report = self.report(sample(100, 2.0) + late)
        self.assertEqual(report["verdict"], ors.PASS)
        self.assertEqual(report["judged"]["excess"]["sessions"], 100)

    def test_sample_yankos_shorts_from_the_start_date_one_per_stock_and_session(self):
        d = ors.JUDGED_FROM
        records = [rec(d), rec(d, kind="trade"), rec(d, "B", kind="preopen_demoted"), rec(d, "C", agent="periklis"),
                   rec(d, "D", direction="long"), rec(d, "E", playbook="failed_breakout_reversal"),
                   rec(d - timedelta(days=1), "F")]
        counts = self.report(records)["counts"]
        self.assertEqual((counts["ideas"], counts["sessions"]), (2, 1))

    def test_a_pending_session_holds_back_the_later_ones_until_its_grace_ends(self):
        first = ors.JUDGED_FROM
        records = [rec(first, excess=None), rec(first, "B"), rec(first + timedelta(days=1))]
        waiting = self.report(records, today=first + timedelta(days=ors.PENDING_GRACE_DAYS))["counts"]
        self.assertEqual((waiting["sessions"], waiting["ideas_waiting"], waiting["ideas_never_stored"]), (0, 1, 0))
        after = self.report(records, today=first + timedelta(days=ors.PENDING_GRACE_DAYS + 1))["counts"]
        self.assertEqual((after["sessions"], after["ideas_waiting"], after["ideas_never_stored"]), (2, 0, 1))

    def test_an_unknown_beta_leaves_only_the_beta_yardstick(self):
        d = ors.JUDGED_FROM
        rows = ors.sessions([rec(d, excess=4.0, beta=None), rec(d, "B", excess=2.0, beta=1.0),
                             rec(d + timedelta(days=1), beta=None)], date(2028, 6, 1))
        self.assertEqual(rows["ready"], [{"session": str(d), "excess": 2.5, "beta_adjusted": 0.5}])
        self.assertEqual(rows["counts"]["ideas_unknown_beta"], 2)

    def test_the_deadline_without_the_sample_is_insufficient_once_nothing_is_on_its_way(self):
        records = sample(20, 2.0)
        self.assertEqual(self.report(records, today=date(2028, 6, 30))["verdict"], ors.COLLECTING)
        self.assertEqual(self.report(records, today=date(2028, 7, 1))["verdict"], vl.DEADLINE_VERDICT)
        records.append(rec(date(2028, 6, 29), excess=None))
        self.assertEqual(self.report(records, today=date(2028, 7, 1))["verdict"], ors.COLLECTING)
        self.assertEqual(self.report(records, today=date(2028, 8, 1))["verdict"], vl.DEADLINE_VERDICT)
        after = self.report([rec(date(2028, 7, 3))], today=date(2028, 7, 20))
        self.assertEqual(after["counts"]["sessions"], 0)

    def test_the_first_final_verdict_is_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.report(sample(100, 2.0), root=root, write_lock=True)
            again = self.report(sample(100, -2.0), root=root, write_lock=True)
        self.assertEqual(again["verdict"], ors.PASS)
        self.assertAlmostEqual(again["judged"]["excess"]["mean"], 1.5)

    def test_jarvis_runs_it_and_raises_only_a_final_verdict(self):
        check = next(c for c in jarvis_checks.load_registry(ROOT / "jarvis_checks.json")
                     if c["id"] == "overextension_return_test")
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["overextension_return_shadow.py"])
        self.assertEqual(check["waiting_values"], [ors.COLLECTING])
        self.assertEqual(set(check["ready_values"]), set(ors.FINAL))


if __name__ == "__main__":
    unittest.main()
