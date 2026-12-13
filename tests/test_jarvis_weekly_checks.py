"""Code review 2026-12-13 (Y2b): due weekly checks run before the every-pass producers.

The every-pass producers alone use about the whole 600 s budget (unchanged, the owner's bound), so a weekly
self-review run after them ended skipped_budget / timeout and waited another week. When a weekly check is due is
decided by jarvis_checks.weekly_done / weekly_overdue (be4278f); this only fixes the order.
"""
from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import tempfile
import time
import types
import unittest

import jarvis

SATURDAY = date(2026, 12, 5)
WEEKLY = {"id": "giannis_weekly_review", "due": {"kind": "weekly"}, "producer": "giannis_review",
          "output": "output/giannis/weekly_review_latest.json", "verdict_path": "verdict", "waiting_values": ["learning"]}
EVERY = {"id": "exit_lab_horizon", "due": {"kind": "every_pass"}, "producer": "exit_lab_horizon",
         "output": "output/strategy_lab/horizon_curve_latest.json", "verdict_path": "verdict",
         "waiting_values": ["learning"]}


class WeeklyOrderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "jarvis_checks.json").write_text(json.dumps({"checks": [EVERY, WEEKLY]}), encoding="utf-8")
        week_ago = time.time() - 7 * 86400  # last weekend's outputs: the weekly is due this Saturday
        for check in (EVERY, WEEKLY):
            path = self.root / check["output"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"verdict": "learning"}), encoding="utf-8")
            os.utime(path, (week_ago, week_ago))
        self.now = [0.0]
        self.calls: list[str] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def runner(self, args, **_kwargs):
        self.calls.append(args[1])
        self.now[0] += 590 if args[1] == "exit_lab.py" else 580
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    def test_weekly_runs_before_the_every_pass_producers(self):
        section, _ = jarvis._checks(self.root, kind="after-nightly", day=SATURDAY, python="py", deadline=600.0,
                                    since=lambda _: 0, runner=self.runner, clock=lambda: self.now[0])
        states = {r["id"]: r["state"] for r in section["results"]}
        self.assertEqual(states["giannis_weekly_review"], "waiting")
        self.assertEqual(states["exit_lab_horizon"], "skipped_budget")
        self.assertEqual(self.calls, ["giannis_review.py"])

    def test_without_a_due_weekly_the_every_pass_producer_runs(self):
        section, _ = jarvis._checks(self.root, kind="after-session", day=SATURDAY, python="py", deadline=600.0,
                                    since=lambda _: 0, runner=self.runner, clock=lambda: self.now[0])
        self.assertEqual([r["id"] for r in section["results"]], ["exit_lab_horizon"])
        self.assertEqual(self.calls, ["exit_lab.py"])


if __name__ == "__main__":
    unittest.main()
