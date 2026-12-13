"""The order of the due checks in a Jarvis pass, on the real jarvis_checks.json (code reviews 2026-12-13, 2026-12-14).

The every-pass producers alone use about the whole 600 s budget (the owner's bound), so a weekly check after them was
cut and waited another week: the due weekly ones run first. A weekly check that may need more than the whole budget
(babis, 1200 s) and never finishes stays overdue on every nightly pass: on a weekday it runs last, or it would take the
time of every other check night after night. When a weekly check is due: jarvis_checks.weekly_done / weekly_overdue.
"""
from __future__ import annotations

from datetime import date
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import types
import unittest

import jarvis
import jarvis_checks

SATURDAY, MONDAY = date(2026, 12, 12), date(2026, 12, 14)
REGISTRY = Path(jarvis.__file__).with_name("jarvis_checks.json")
CHECKS = {c["id"]: c for c in jarvis_checks.load_registry(REGISTRY)}
WEEKLY = [i for i, c in CHECKS.items() if c["due"]["kind"] == "weekly"]
EVERY_PRODUCERS = [i for i, c in CHECKS.items() if c["due"]["kind"] == "every_pass" and c.get("producer")]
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
                                    deadline=float(jarvis.JARVIS_BUDGET_SECONDS), since=lambda _: 0,
                                    runner=self.runner, clock=lambda: self.now)
        self.assertNotIn("error", section)
        return {r["id"]: r["state"] for r in section["results"]}

    def test_weekend_pass_runs_the_weekly_first_and_babis_last_of_them(self):
        for check_id in WEEKLY:
            self.age(check_id, 7)
        order = list(self.run_pass(SATURDAY))
        self.assertEqual(order[:5], ["agents_weekly_review", "petros_weekly_review", "giannis_weekly_review",
                                     "exit_lab_horizon", "babis_weekly_review"])
        self.assertEqual(order[5:], [i for i in CHECKS if i in order[5:]])  # the rest in registry order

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

    def test_without_a_due_weekly_the_registry_order_stays(self):
        order = list(self.run_pass(MONDAY, kind="after-session"))
        self.assertEqual(order, [i for i in CHECKS if i in order])
        self.assertFalse(set(order) & set(WEEKLY))


if __name__ == "__main__":
    unittest.main()
