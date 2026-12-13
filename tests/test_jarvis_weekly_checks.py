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


def check(cid: str, kind: str, producer: str, timeout: int) -> dict:
    return {"id": cid, "due": {"kind": kind}, "producer": producer, "timeout_seconds": timeout,
            "output": f"output/{cid}.json", "verdict_path": "verdict", "waiting_values": ["learning"]}


class WeeklyOrderByCostTests(unittest.TestCase):
    """Code review 2026-12-13 (A2b): the cheap weekly ones first (agents, petros, giannis, 300 s), then babis
    (1200 s), then exit_lab_horizon, then the rest in registry order."""

    REGISTRY = [check("period_experiments_p1", "every_pass", "period_experiments", 600),
                check("exit_lab_horizon", "every_pass", "exit_lab_horizon", 600),
                check("agents_weekly_review", "weekly", "agent_reviews", 300),
                check("babis_weekly_review", "weekly", "babis_review", 1200),
                check("petros_weekly_review", "weekly", "petros_review", 300),
                check("giannis_weekly_review", "weekly", "giannis_review", 300)]

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "jarvis_checks.json").write_text(json.dumps({"checks": self.REGISTRY}), encoding="utf-8")
        week_ago = time.time() - 7 * 86400
        for item in self.REGISTRY:
            path = self.root / item["output"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"verdict": "learning"}), encoding="utf-8")
            os.utime(path, (week_ago, week_ago))
        self.calls: list[str] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def runner(self, args, **_kwargs):
        self.calls.append(args[1])
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    def order(self, kind: str) -> list[str]:
        section, _ = jarvis._checks(self.root, kind=kind, day=SATURDAY, python="py", deadline=10_000.0,
                                    since=lambda _: 0, runner=self.runner, clock=lambda: 0.0)
        return [r["id"] for r in section["results"]]

    def test_saturday_order(self):
        self.assertEqual(self.order("after-nightly"),
                         ["agents_weekly_review", "petros_weekly_review", "giannis_weekly_review",
                          "babis_weekly_review", "exit_lab_horizon", "period_experiments_p1"])

    def test_no_due_weekly_keeps_registry_order(self):
        self.assertEqual(self.order("after-session"), ["period_experiments_p1", "exit_lab_horizon"])


if __name__ == "__main__":
    unittest.main()
