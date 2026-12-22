from __future__ import annotations

from datetime import date, timedelta
import tempfile
import unittest
from pathlib import Path

import filter_shadow as fs


def rec(kind, ticker, day, excess, beta=None, *, direction="short", tag=None, agent="periklis",
        playbook="momentum_12_1"):
    holds = {} if excess is None else {"week": {"fixed": {"excess_pct": excess, "beta_excess_pct": beta}}}
    return {"record_id": f"{kind}-{ticker}-{day}", "kind": kind, "agent": agent, "playbook": playbook,
            "direction": direction, "ticker": ticker, "session_date": day, "holds": holds,
            "categories": {"fundamental_filter": tag or ("blocked" if kind == "filter_blocked" else "pass")}}


def sessions(start: date, count: int) -> list[str]:
    return [(start + timedelta(days=i)).isoformat() for i in range(count)]


def sample(days: list[str], blocked_value: float, passed_value: float, per_day: int = 3) -> list[dict]:
    out = []
    for i, day in enumerate(days):
        wobble = 0.3 if i % 2 else -0.3
        for j in range(per_day):
            out.append(rec("filter_blocked", f"B{j}", day, blocked_value + wobble, blocked_value + wobble))
            out.append(rec("shadow_candidate", f"P{j}", day, passed_value, passed_value))
    return out


class FilterShadowTests(unittest.TestCase):
    def run_report(self, records, today=date(2027, 1, 31)):
        with tempfile.TemporaryDirectory() as folder:
            return fs.run(records, root=Path(folder), write_lock=False, today=today)

    def test_only_sessions_from_the_registration_are_judged(self):
        before = sample(sessions(date(2026, 11, 1), 12), 2.0, 0.0)
        report = self.run_report(before)
        self.assertEqual(report["verdict"], fs.COLLECTING)
        self.assertEqual(report["judged"]["excess"]["sessions"], 0)
        self.assertEqual(report["in_sample"]["excess"]["sessions"], 12)

    def test_blocked_doing_better_on_both_yardsticks_passes(self):
        report = self.run_report(sample(sessions(fs.JUDGED_FROM, 12), 2.0, 0.0))
        self.assertEqual(report["verdict"], fs.PASS)
        self.assertGreater(report["judged"]["beta_adjusted"]["lower"], 0)

    def test_no_difference_is_a_final_no(self):
        report = self.run_report(sample(sessions(fs.JUDGED_FROM, 12), 0.1, 0.0))
        self.assertEqual(report["verdict"], fs.NO_GAIN)

    def test_too_few_blocked_collects_then_reaches_the_deadline(self):
        records = sample(sessions(fs.JUDGED_FROM, 5), 2.0, 0.0)
        self.assertEqual(self.run_report(records)["verdict"], fs.COLLECTING)
        late = date.fromisoformat(fs.DEADLINE) + timedelta(days=1)
        self.assertEqual(self.run_report(records, today=late)["verdict"], "deadline_insufficient")

    def test_unknown_beta_and_pending_holds_stay_out_and_cells_are_matched(self):
        day = fs.JUDGED_FROM.isoformat()
        records = [rec("filter_blocked", "A", day, 3.0, None),           # beta unknown: out of the beta yardstick
                   rec("filter_blocked", "B", day, None),                # hold pending: out of both
                   rec("shadow_candidate", "C", day, 1.0, 1.0),
                   rec("shadow_candidate", "D", day, 9.0, 9.0, agent="yankos"),        # other cell
                   rec("shadow_candidate", "E", day, 9.0, 9.0, direction="long"),      # other direction
                   rec("shadow_candidate", "F", day, 9.0, 9.0, tag="unknown")]         # unknown tag
        later = fs.JUDGED_FROM + timedelta(days=fs.PENDING_GRACE_DAYS + 1)  # B's hold never came: left out
        excess = fs.session_differences(records, "short", "excess_pct", later)
        self.assertEqual(excess, [{"session": day, "difference": 2.0, "blocked": 1, "passed": 1}])
        self.assertEqual(fs.session_differences(records, "short", "beta_excess_pct", later), [])

    def test_a_session_with_a_pending_hold_waits(self):
        # code review 2026-12-13 (P5): no verdict may lock on a session whose holds are still pending
        day = fs.JUDGED_FROM.isoformat()
        records = [rec("filter_blocked", "A", day, 3.0, 3.0), rec("filter_blocked", "B", day, None),
                   rec("shadow_candidate", "C", day, 1.0, 1.0)]
        soon = fs.JUDGED_FROM + timedelta(days=7)
        self.assertEqual(fs.session_differences(records, "short", "excess_pct", soon), [])
        records[1] = rec("filter_blocked", "B", day, 5.0, 5.0)
        self.assertEqual(fs.session_differences(records, "short", "excess_pct", soon)[0]["difference"], 3.0)

    def test_the_interval_resamples_blocks_of_sessions(self):
        # code review 2026-12-13 (P1): week holds of neighbouring sessions overlap; runs of 5 equal sessions must
        # give a wider interval than resampling single sessions would
        import numpy as np
        diffs = np.repeat(np.array([3.0, -2.0, 2.5, -1.5, 2.0, -1.0]), 5)
        blocks = fs.block_bootstrap_means(diffs)
        rng = np.random.default_rng(fs.SEED)
        single = diffs[rng.integers(0, len(diffs), (fs.BOOTSTRAP, len(diffs)))].mean(axis=1)
        self.assertGreater(np.percentile(blocks, 97.5) - np.percentile(blocks, 2.5),
                           np.percentile(single, 97.5) - np.percentile(single, 2.5))
        self.assertEqual(blocks.shape, (fs.BOOTSTRAP,))
        np.testing.assert_array_equal(blocks, fs.block_bootstrap_means(diffs))  # deterministic
        self.assertEqual(fs.block_bootstrap_means(np.array([1.0, 2.0])).shape, (fs.BOOTSTRAP,))

    def test_a_final_verdict_is_locked(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = fs.run(sample(sessions(fs.JUDGED_FROM, 12), 2.0, 0.0), root=root)
            self.assertEqual(first["verdict"], fs.PASS)
            later = fs.run(sample(sessions(fs.JUDGED_FROM, 12), 0.0, 0.0), root=root)
            self.assertEqual((later["verdict"], later["today"]), (fs.PASS, fs.NO_GAIN))


if __name__ == "__main__":
    unittest.main()
