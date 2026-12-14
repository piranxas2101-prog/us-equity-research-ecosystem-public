"""The order of the due checks in a Jarvis pass, on the real jarvis_checks.json (code reviews 2026-12-13, 2026-12-14).

The every-pass producers alone use about the whole 600 s budget (the owner's bound; 1200 s on Saturday and Sunday
mornings since 2026-12-14), so a weekly check after them was
cut and waited another week: the due weekly ones run first. A weekly check that may need more than the whole budget
(babis, 1200 s) and never finishes stays overdue on every nightly pass: on a weekday it runs last, or it would take the
time of every other check night after night. When a weekly check is due: jarvis_checks.weekly_done / weekly_overdue.

Two long shadows judged once, after weeks (petros_gate_candidate_shadow, setup_gone_no_extension), do not fit a
ten-minute pass: they run once a week, in a twenty-minute one, after every other check (due kind ``long_pass``).
"""
from __future__ import annotations

from datetime import date, timedelta
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import types
import unittest
from unittest import mock

import jarvis
import jarvis_checks

FRIDAY, SATURDAY, MONDAY = date(2026, 12, 11), date(2026, 12, 12), date(2026, 12, 14)
REGISTRY = Path(jarvis.__file__).with_name("jarvis_checks.json")
CHECKS = {c["id"]: c for c in jarvis_checks.load_registry(REGISTRY)}
WEEKLY = [i for i, c in CHECKS.items() if c["due"]["kind"] == "weekly"]
EVERY_PRODUCERS = [i for i, c in CHECKS.items() if c["due"]["kind"] == "every_pass" and c.get("producer")]
HEAVY = ["petros_gate_candidate_shadow", "setup_gone_no_extension"]
# Seconds measured on 2026-12-13/14, the two long shadows while the morning debate used the CPU (upper bounds).
BEFORE_CHECKS, OTHER_EVERY_PASS = 75.0, 190.0
MEASURED = {"exit_lab_horizon": 330.0, "babis_weekly_review": 245.0, "petros_gate_candidate_shadow": 124.0,
            "setup_gone_no_extension": 356.0,
            # both ordering shadows at their full 60 sessions: prices 30, runs 105, the week's new KPIs 140
            "giannis_no_net_cash_shadow": 275.0}
BY_SCRIPT = {tuple(jarvis_checks.PRODUCERS[c["producer"]]): i for i, c in CHECKS.items() if c.get("producer")}


class CheckOrderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copy(REGISTRY, self.root / "jarvis_checks.json")
        for check in CHECKS.values():
            if check.get("output"):
                self.age(check["id"], 1)
        self.now = 0.0
        self.seconds: dict[str, float] = {}

    def age(self, check_id: str, days: float) -> None:
        path = self.root / CHECKS[check_id]["output"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"verdict": "learning"}', encoding="utf-8")
        written = time.time() - days * 86400
        os.utime(path, (written, written))

    def runner(self, args, *, timeout, **_kwargs):
        needed = self.seconds.get(BY_SCRIPT[tuple(args[1:])], 10.0)
        self.now += min(needed, timeout)
        if needed > timeout:
            raise subprocess.TimeoutExpired(args, timeout)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    def run_pass(self, day: date, kind: str = "after-nightly") -> dict[str, str]:
        section, _ = jarvis._checks(self.root, kind=kind, day=day, python="py",
                                    deadline=float(jarvis.pass_budget_seconds(kind, day)), since=lambda _: 0,
                                    runner=self.runner, clock=lambda: self.now)
        self.assertNotIn("error", section)
        return {r["id"]: r["state"] for r in section["results"]}

    def test_weekend_pass_runs_the_weekly_first_and_babis_last_of_them(self):
        for check_id in WEEKLY:
            self.age(check_id, 7)
        order = list(self.run_pass(SATURDAY))
        # owner 2026-12-14: the two ordering shadows are weekly too, between the short ones and babis
        self.assertEqual(order[:7], ["agents_weekly_review", "petros_weekly_review", "giannis_weekly_review",
                                     "exit_lab_horizon", "giannis_no_net_cash_shadow", "sector_kpis_v2_shadow",
                                     "babis_weekly_review"])
        self.assertEqual(order[7:], [i for i in CHECKS if i in order[7:]])  # the rest in registry order

    def test_an_overdue_weekly_runs_before_a_long_every_pass_producer(self):
        self.age("petros_weekly_review", 9)
        self.seconds["debate_shadow_s12"] = 180.0
        self.seconds["reentry_after_stop"] = 590.0
        states = self.run_pass(MONDAY)
        self.assertEqual(next(iter(states)), "petros_weekly_review")
        self.assertEqual(states["petros_weekly_review"], "waiting")
        self.assertEqual(states["profit_lock_flip"], "skipped_budget")

    def test_weekday_make_up_of_babis_never_starves_the_every_pass_checks(self):
        self.age("babis_weekly_review", 9)
        self.seconds["babis_weekly_review"] = 5000.0
        states = self.run_pass(MONDAY)
        self.assertEqual([i for i in EVERY_PRODUCERS if states[i] in ("skipped_budget", "timeout")], [])
        self.assertEqual(list(states)[-1], "babis_weekly_review")
        self.assertEqual(states["babis_weekly_review"], "timeout")

    def measured_pass(self, day: date, kind: str = "after-nightly") -> dict[str, str]:
        """A pass with the measured times; the clock starts after the parts that run before the checks."""
        others = [i for i in EVERY_PRODUCERS if i not in HEAVY]
        self.seconds = {**dict.fromkeys(others, OTHER_EVERY_PASS / len(others)), **MEASURED}
        self.now = BEFORE_CHECKS
        return self.run_pass(day, kind)

    def assert_nothing_cut(self, states: dict[str, str]) -> None:
        self.assertEqual([i for i, state in states.items() if state in ("skipped_budget", "timeout")], [])

    def test_a_ten_minute_pass_fits_its_checks_however_old_the_long_shadows_are(self):
        for check_id in HEAVY:
            self.age(check_id, 30)
        for day, kind in ((MONDAY, "after-nightly"), (MONDAY, "after-session"), (FRIDAY, "after-session"),
                          (SATURDAY + timedelta(days=1), "after-nightly")):
            states = self.measured_pass(day, kind)
            self.assert_nothing_cut(states)
            self.assertFalse(set(states) & set(HEAVY))

    def test_the_friday_pass_runs_the_long_shadows_last_and_fits_them(self):
        for check_id in HEAVY:
            self.age(check_id, 7)
        states = self.measured_pass(FRIDAY)
        self.assert_nothing_cut(states)
        self.assertEqual(list(states)[-2:], HEAVY)

    def test_the_saturday_pass_fits_the_weekly_checks_once_friday_ran_the_long_shadows(self):
        for check_id in WEEKLY:
            self.age(check_id, 7)
        states = self.measured_pass(SATURDAY)
        self.assert_nothing_cut(states)
        self.assertTrue(set(WEEKLY) <= set(states))
        self.assertFalse(set(states) & set(HEAVY))

    def test_a_missed_friday_is_made_up_on_saturday_at_no_other_checks_expense(self):
        for check_id in WEEKLY + HEAVY:
            self.age(check_id, 8)
        states = self.measured_pass(SATURDAY)
        self.assertEqual(list(states)[-2:], HEAVY)
        self.assert_nothing_cut({i: state for i, state in states.items() if i not in HEAVY})

    def test_twenty_minutes_only_on_saturday_and_sunday_mornings(self):
        """Owner 2026-12-14. The pass day is the evening the nightly started: Friday's pass runs on Saturday morning,
        Saturday's on Sunday morning, Sunday's on Monday morning, before a session."""
        monday = date(2026, 12, 14)
        budgets = [jarvis.pass_budget_seconds("after-nightly", monday + timedelta(days=i)) for i in range(7)]
        self.assertEqual(budgets, [600, 600, 600, 600, 1200, 1200, 600])
        for i in range(7):
            self.assertEqual(jarvis.pass_budget_seconds("after-session", monday + timedelta(days=i)), 600)

    def test_the_pass_gives_its_checks_the_budget_of_its_day(self):
        for day, budget in ((SATURDAY, 1200.0), (MONDAY, 600.0)):
            with mock.patch.object(jarvis, "_checks", return_value=({"results": []}, [])) as checks:
                jarvis.run_pass("after-nightly", root=self.root, today=day, python="py", clock=lambda: 50.0)
            self.assertEqual(checks.call_args.kwargs["deadline"], 50.0 + budget)

    def test_without_a_due_weekly_the_registry_order_stays(self):
        order = list(self.run_pass(MONDAY, kind="after-session"))
        self.assertEqual(order, [i for i in CHECKS if i in order])
        self.assertFalse(set(order) & set(WEEKLY))


if __name__ == "__main__":
    unittest.main()
