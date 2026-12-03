"""Owner 2026-12-03: Jarvis writes small code changes with a local model, in shadow; Claude reviews, the owner says
yes/no. Nothing reaches main without the three steps (design: docs/superpowers/specs/2026-12-03-jarvis-coder-pilot-design.md)."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from zoneinfo import ZoneInfo

import jarvis_coder as jc
import jarvis_state
import jarvis_tiers
from jarvis_report import render

ATHENS = ZoneInfo("Europe/Athens")
TASK = {"id": "t1", "kind": "test", "title": "τεστ", "instruction": "add a test", "allowed_paths": ["tests/test_x.py",
        "x.py"], "context_paths": ["x.py"], "test_modules": ["tests.test_x"], "state": "open"}


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


class FakeClient:
    def __init__(self, answer: str, models: tuple[str, ...] = ("qwen2.5:7b",), up: bool = True) -> None:
        self.answer, self.models, self.up, self.prompts, self.unloaded = answer, models, up, [], False

    def installed(self) -> list[str] | None:
        return list(self.models) if self.up else None

    def unload_all(self) -> None:
        self.unloaded = True

    def generate(self, model: str, system: str, prompt: str, timeout: float) -> str:
        self.prompts.append(prompt)
        return self.answer


GOOD = ("FILE: tests/test_x.py\n```python\nimport unittest\n\nimport x\n\n\nclass T(unittest.TestCase):\n"
        "    def test_double(self) -> None:\n        self.assertEqual(x.double(2), 4)\n```\n")


class ParseAndGuardTests(unittest.TestCase):
    def test_file_and_search_replace_blocks(self) -> None:
        answer = GOOD + "\nx.py\n```python\n<<<<<<< SEARCH\nreturn 2 * n\n=======\nreturn n + n\n>>>>>>> REPLACE\n```\n"
        edits = jc.parse_answer(answer)
        self.assertEqual([(e["kind"], e["path"]) for e in edits], [("file", "tests/test_x.py"), ("replace", "x.py")])
        self.assertEqual((edits[1]["search"], edits[1]["replace"]), ("return 2 * n", "return n + n"))
        self.assertEqual(jc.parse_answer("I think the code is fine."), [])

    def test_forbidden_paths_whatever_the_task_says(self) -> None:
        manifest = {"koulis_risk_gate.py", "thesis_exit.py"}
        for path in ("alpaca_paper_trader.py", "thesis_exit.py", "nightly_x.ps1", ".env", "data/x.db", "output/a.md",
                     "CLAUDE.md", "jarvis_coder.py", "jarvis_tiers.py", ".github/workflows/ci.yml", "scanner_config.json",
                     "requirements-windows-py312.lock", "../outside.py", "C:/x.py"):
            self.assertTrue(jc.forbidden(path, manifest), path)
        self.assertFalse(jc.forbidden("tests/test_x.py", manifest))
        self.assertEqual(jc.path_violations(["x.py", "y.py"], ["x.py"], set()), ["y.py: όχι στη λίστα της δουλειάς"])


class AttemptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "t@example.invalid")
        git(self.root, "config", "user.name", "t")
        (self.root / "x.py").write_text("def double(n):\n    return 2 * n\n", encoding="utf-8")
        (self.root / "tests").mkdir()
        (self.root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (self.root / "release_manifest.json").write_text(json.dumps({"files": ["koulis_risk_gate.py"]}), encoding="utf-8")
        (self.root / ".gitignore").write_text("cache/\ndata/\noutput/\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "base")
        self.checks_called: list[list[str]] = []

    def tearDown(self) -> None:
        subprocess.run(["git", "worktree", "prune"], cwd=self.root, capture_output=True)
        self.tmp.cleanup()

    def checks(self, ok: bool = True):
        def run(worktree: Path, base: str, changed: list[str], task: dict) -> dict:
            self.checks_called.append(changed)
            self.assertTrue((worktree / "tests" / "test_x.py").exists())
            return {"passed": ok, "steps": [{"name": "suite", "ok": ok}]}
        return run

    def test_a_passing_attempt_waits_on_its_branch_and_main_is_untouched(self) -> None:
        main_head = git(self.root, "rev-parse", "HEAD")
        out = jc.attempt(self.root, TASK, FakeClient(GOOD), "qwen2.5:7b", checks=self.checks())
        self.assertEqual(out["status"], "ready_for_review")
        self.assertEqual(git(self.root, "rev-parse", "main"), main_head)
        self.assertFalse((self.root / "tests" / "test_x.py").exists())  # never in the live checkout
        self.assertIn("test_double", git(self.root, "show", f"{out['branch']}:tests/test_x.py"))
        self.assertFalse(Path(out["worktree"]).exists())  # the worktree is removed, the branch stays
        self.assertEqual(self.checks_called, [["tests/test_x.py"]])

    def test_failures_leave_no_branch(self) -> None:
        bad_edit = "x.py\n<<<<<<< SEARCH\nnot there\n=======\nx\n>>>>>>> REPLACE\n"
        out = jc.attempt(self.root, TASK, FakeClient(bad_edit), "m", checks=self.checks())
        self.assertEqual(out["status"], "edit_failed")
        self.assertEqual(git(self.root, "branch", "--list", "jarvis-coder/*"), "")
        forbidden = "FILE: koulis_risk_gate.py\n```python\nx = 1\n```\n"
        task = {**TASK, "allowed_paths": ["koulis_risk_gate.py"]}  # a task can never open a forbidden file
        self.assertEqual(jc.attempt(self.root, task, FakeClient(forbidden), "m", checks=self.checks())["status"],
                         "forbidden")
        self.assertEqual(jc.attempt(self.root, TASK, FakeClient(GOOD), "m", checks=self.checks(False))["status"],
                         "checks_failed")
        self.assertEqual(jc.attempt(self.root, TASK, FakeClient("no edits"), "m", checks=self.checks())["status"],
                         "no_answer")
        self.assertEqual(git(self.root, "branch", "--list", "jarvis-coder/*"), "")

    def test_review_then_owner_then_merge_in_that_order_only(self) -> None:
        out = jc.attempt(self.root, TASK, FakeClient(GOOD), "m", checks=self.checks())
        jc.record(self.root, out)
        aid = out["attempt_id"]
        self.assertEqual(jc.proposals(self.root), [])  # not before Claude's review
        with self.assertRaises(ValueError):
            jc.merge(self.root, aid)
        jc.review(self.root, aid, "pass", "καθαρό")
        (proposal,) = jc.proposals(self.root)
        self.assertEqual(jarvis_tiers.tier_for(proposal.source), "REVIEW")
        with self.assertRaises(ValueError):
            jc.merge(self.root, aid)  # no owner yes yet
        with closing(jarvis_state.connect(self.root / jc.PROPOSALS_DB)) as conn:
            jarvis_state.upsert_proposal(conn, proposal, session_date="2026-12-04")
            jarvis_state.decide(conn, jarvis_state.proposal_id("coder", aid), "yes", note="", session_date="2026-12-04")
        jc.merge(self.root, aid)
        self.assertTrue((self.root / "tests" / "test_x.py").exists())
        self.assertEqual(jc.proposals(self.root), [])

    def test_a_rejected_review_deletes_the_branch(self) -> None:
        out = jc.attempt(self.root, TASK, FakeClient(GOOD), "m", checks=self.checks())
        jc.record(self.root, out)
        jc.review(self.root, out["attempt_id"], "reject", "λάθος")
        self.assertEqual(git(self.root, "branch", "--list", "jarvis-coder/*"), "")


class MorningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "jarvis_coder_tasks.json").write_text(json.dumps({"tasks": [TASK]}), encoding="utf-8")
        self.config = {"enabled": True, "models": ["qwen2.5-coder:7b", "qwen2.5:7b"], "start_before": "12:30",
                       "stop_at": "14:00"}
        self.calls: list[str] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def morning(self, now: str, client: FakeClient, config: dict | None = None) -> dict:
        def fake_attempt(root, task, client, model, **kw):
            self.calls.append(model)
            return {"attempt_id": "a1", "task_id": task["id"], "status": "checks_failed", "model": model}
        return jc.run_morning(self.root, client=client, config=config or self.config,
                              now=datetime.fromisoformat(now).replace(tzinfo=ATHENS), attempt_fn=fake_attempt)

    def test_runs_only_when_everything_allows_it_and_never_starts_ollama(self) -> None:
        self.assertEqual(self.morning("2026-12-04T13:00", FakeClient(""))["skipped"], "late")
        self.assertEqual(self.morning("2026-12-04T09:00", FakeClient("", up=False))["skipped"], "ollama_not_running")
        self.assertEqual(self.morning("2026-12-04T09:00", FakeClient("", models=("bge-m3",)))["skipped"], "no_model")
        self.assertEqual(self.morning("2026-12-04T09:00", FakeClient(""), {**self.config, "enabled": False})["skipped"],
                         "disabled")
        client = FakeClient("")
        out = self.morning("2026-12-04T09:00", client)
        self.assertEqual((out["status"], self.calls, client.unloaded), ("checks_failed", ["qwen2.5:7b"], True))

    def test_the_pilot_stops_itself_after_ten_reviewed_with_fewer_than_three_clean(self) -> None:
        for i in range(10):
            jc.record(self.root, {"attempt_id": f"a{i}", "task_id": "t1", "status": "ready_for_review", "model": "m",
                                  "branch": None})
            if i < 2:
                jc.review(self.root, f"a{i}", "pass", "", delete_branch=False)
            else:
                jc.review(self.root, f"a{i}", "fixed", "", delete_branch=False)
        summary = jc.summary(self.root)
        self.assertEqual((summary["verdict"], summary["clean"]), ("stopped", 2))
        self.assertEqual(self.morning("2026-12-04T09:00", FakeClient(""))["skipped"], "pilot_stopped")


class ShippedTasksTests(unittest.TestCase):
    def test_the_seed_tasks_name_only_allowed_files_and_the_pilot_ships_off(self) -> None:
        root = Path(__file__).resolve().parents[1]
        tasks = jc.load_tasks(root)
        self.assertTrue(tasks)
        manifest = jc.manifest_files(root)
        self.assertTrue(manifest)
        for task in tasks:
            self.assertEqual([p for p in task["allowed_paths"] if jc.forbidden(p, manifest)], [], task["id"])
        self.assertFalse(jc.load_config(root)["enabled"])  # on only after the code-review session's review


class ReportTests(unittest.TestCase):
    def test_the_report_shows_the_pilot(self) -> None:
        section = {"attempts": 3, "checks_passed": 2, "reviewed": 1, "clean": 1, "verdict": "collecting",
                   "waiting_review": ["a2"], "latest": {"task_id": "t1", "status": "ready_for_review", "model": "m"}}
        md, _ = render({"day": "2026-12-04", "sections": {"coder": section}})
        self.assertIn("Κώδικας από τον Jarvis (πιλότος)", md)
        self.assertIn("περιμένει έλεγχο από το Claude: a2", md)


if __name__ == "__main__":
    unittest.main()
