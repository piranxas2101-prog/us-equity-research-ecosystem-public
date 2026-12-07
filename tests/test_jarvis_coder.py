"""Owner 2026-12-03: Jarvis writes small code changes with a local model, in shadow; Claude reviews, the owner says
yes/no. Nothing reaches main without the three steps (design: docs/superpowers/specs/2026-12-03-jarvis-coder-pilot-design.md)."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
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

    def generate(self, model: str, system: str, prompt: str, deadline: float) -> tuple[str, dict]:
        self.prompts.append(prompt)
        return self.answer, {"written_tokens": 10, "written_tps": 8.0, "seconds": 1.0}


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


class RepoCase(unittest.TestCase):
    """A small git repository in a temporary folder."""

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


class AttemptTests(RepoCase):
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
            self.kw = kw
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
        # the model must answer 25 minutes (checks_minutes) before the 14:00 stop, so the suite has its time
        left = self.kw["model_deadline"] - time.time()
        self.assertAlmostEqual(left, (5 * 60 - 25) * 60, delta=120)
        self.assertEqual((self.kw["context_tokens"], self.kw["answer_tokens"]), (8192, 1500))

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


class ReviewFixTests(RepoCase):
    """Review 2026-12-03 (code-review session): what the first version let through."""

    def test_a_file_block_without_the_file_prefix_is_read_and_a_fenced_search_is_not_a_file(self) -> None:
        edits = jc.parse_answer("tests/test_x.py\n```python\nimport unittest\n```\n")
        self.assertEqual([(e["kind"], e["path"]) for e in edits], [("file", "tests/test_x.py")])
        fenced = "x.py\n```python\n<<<<<<< SEARCH\nreturn 2 * n\n=======\nreturn n + n\n>>>>>>> REPLACE\n```\n"
        self.assertEqual([e["kind"] for e in jc.parse_answer(fenced)], ["replace"])

    def test_a_search_must_match_exactly_once(self) -> None:
        (self.root / "y.py").write_text("a = 1\na = 1\n", encoding="utf-8")
        twice = [{"kind": "replace", "path": "y.py", "search": "a = 1", "replace": "a = 2"}]
        self.assertEqual(jc.apply_edits(self.root, twice, ["y.py"], set())[0], "edit_failed")
        empty = [{"kind": "replace", "path": "y.py", "search": "", "replace": "b = 1"}]
        self.assertEqual(jc.apply_edits(self.root, empty, ["y.py"], set())[0], "edit_failed")
        new = [{"kind": "replace", "path": "z.py", "search": "", "replace": "b = 1"}]  # an empty SEARCH creates
        self.assertEqual(jc.apply_edits(self.root, new, ["z.py"], set()), (None, ""))
        self.assertEqual((self.root / "z.py").read_text(encoding="utf-8"), "b = 1\n")

    def test_new_risky_imports_calls_or_env_reads_are_forbidden(self) -> None:
        for body in ("import subprocess\n", "from alpaca_paper_trader import main\n", "x = eval('1')\n",
                     "import os\nos.system('dir')\n", "from pathlib import Path\nPath('../../.env').read_text()\n"):
            answer = f"FILE: tests/test_x.py\n```python\n{body}```\n"
            out = jc.attempt(self.root, TASK, FakeClient(answer), "m", checks=self.checks())
            self.assertEqual(out["status"], "forbidden", body)
            self.assertIn("νέο", out["detail"])
        self.assertEqual(self.checks_called, [])  # the model's code never ran

    def test_checks_that_change_files_are_not_committed(self) -> None:
        def sneaky(worktree: Path, base: str, changed: list[str], task: dict) -> dict:
            (worktree / "x.py").write_text("def double(n):\n    return 0\n", encoding="utf-8")
            return {"passed": True, "steps": []}
        out = jc.attempt(self.root, TASK, FakeClient(GOOD), "m", checks=sneaky)
        self.assertEqual(out["status"], "forbidden")
        self.assertIn("x.py", out["detail"])
        self.assertEqual(git(self.root, "branch", "--list", "jarvis-coder/*"), "")

    def test_a_prompt_larger_than_the_window_never_reaches_the_model(self) -> None:
        client = FakeClient(GOOD)
        out = jc.attempt(self.root, TASK, client, "m", checks=self.checks(), context_tokens=500, answer_tokens=400)
        self.assertEqual((out["status"], client.prompts), ("context_too_large", []))
        broken = {**TASK, "context_paths": ["x.py#triple"]}
        self.assertEqual(jc.attempt(self.root, broken, client, "m", checks=self.checks())["status"], "task_error")

    def test_excerpts_show_only_the_named_part(self) -> None:
        (self.root / "x.py").write_text("import os\n\nLIMIT = 3\n\n\ndef double(n):\n    return 2 * n\n\n\n"
                                        "class K:\n    def m(self):\n        return 1\n", encoding="utf-8")
        task = {**TASK, "context_paths": ["x.py#double", "x.py#K.m", "x.py#LIMIT", "x.py:1-1"]}
        prompt = jc.build_prompt(self.root, task)
        self.assertIn("def double(n):\n    return 2 * n", prompt)
        self.assertIn("    def m(self):\n        return 1", prompt)
        self.assertIn("LIMIT = 3", prompt)
        self.assertNotIn("(whole file)", prompt)  # x.py is excerpted, so it is not shown whole
        self.assertIn("tests/test_x.py (does not exist yet)", prompt)
        self.assertTrue(prompt.rstrip().endswith("add a test"))  # the task comes last

    def test_a_failed_check_says_which_test_failed_and_the_answer_is_kept(self) -> None:
        output = ("..F.\n" + "=" * 70 + "\nFAIL: test_long (tests.test_x.T.test_long)\n" + "-" * 70
                  + "\nTraceback (most recent call last):\n  File \"x\", line 9\nAssertionError: -3.0 != 3.0\n\n"
                  + "-" * 70 + "\nRan 4 tests in 0.002s\n\nFAILED (failures=1)\n")
        detail = jc._check_detail(output, ok=False)
        self.assertIn("FAIL: test_long", detail)
        self.assertIn("AssertionError: -3.0 != 3.0", detail)
        self.assertIn("FAILED (failures=1)", detail)
        out = jc.attempt(self.root, TASK, FakeClient(GOOD), "m", checks=self.checks(False))
        jc.record(self.root, out)
        self.assertEqual(jc._attempts(self.root)[0]["answer"], GOOD)

    def test_a_model_that_ran_out_of_time_is_a_skip_not_a_judgment(self) -> None:
        class Slow(FakeClient):
            def generate(self, model, system, prompt, deadline):
                return "", {"error": "TimeoutError", "seconds": 1800.0, "written_tokens": 40}
        out = jc.attempt(self.root, TASK, Slow(""), "m", checks=self.checks())
        self.assertEqual(out["status"], "model_failed")
        self.assertIn("40 tokens", out["detail"])
        jc.record(self.root, out)
        summary = jc.summary(self.root)
        self.assertEqual((summary["attempts"], summary["skipped"], summary["judged"]), (1, 1, 0))
        self.assertEqual(summary["latest"]["speed"]["written_tokens"], 40)

    def test_the_reviewed_commit_is_the_one_merged(self) -> None:
        out = jc.attempt(self.root, TASK, FakeClient(GOOD), "m", checks=self.checks())
        jc.record(self.root, out)
        aid, branch = out["attempt_id"], out["branch"]
        git(self.root, "checkout", "-q", branch)
        (self.root / "tests" / "test_x.py").write_text("# changed after the model\n", encoding="utf-8")
        git(self.root, "commit", "-qam", "claude's fix")
        git(self.root, "checkout", "-q", "main")
        with self.assertRaises(ValueError):
            jc.review(self.root, aid, "pass", "")  # the branch moved: that is 'fixed', not a clean pass
        reviewed = jc.review(self.root, aid, "fixed", "fixed the test")
        self.assertEqual(reviewed["head"], git(self.root, "rev-parse", branch))
        (proposal,) = jc.proposals(self.root)
        with closing(jarvis_state.connect(self.root / jc.PROPOSALS_DB)) as conn:
            jarvis_state.upsert_proposal(conn, proposal, session_date="2026-12-04")
            jarvis_state.decide(conn, jarvis_state.proposal_id("coder", aid), "yes", note="", session_date="2026-12-04")
        git(self.root, "branch", "-f", branch, "main")  # the branch moved after the owner's yes
        with self.assertRaises(ValueError):
            jc.merge(self.root, aid)


class RepeatedMistakeTests(RepoCase):
    """2026-12-05 and 2026-12-07: the same task failed twice with the same answer - the placeholder ``path/to/`` of the
    instructions copied into the path, and a file seen only in excerpts rewritten as if whole."""

    EXCERPT = {**TASK, "allowed_paths": ["x.py"], "context_paths": ["x.py#double"]}

    def test_the_model_is_shown_the_real_paths_never_a_placeholder(self) -> None:
        self.assertNotIn("path/to", jc.SYSTEM)
        prompt = jc.build_prompt(self.root, TASK)  # x.py exists and is whole, tests/test_x.py is new
        self.assertNotIn("path/to", prompt)
        self.assertIn("\nx.py\n<<<<<<< SEARCH\n", prompt)
        self.assertIn("\nFILE: tests/test_x.py\n```python\n", prompt)
        self.assertNotIn("FILE: x.py", prompt)  # an existing file is changed in part
        self.assertTrue(prompt.rstrip().endswith("add a test"))

    def test_a_file_seen_in_excerpts_is_never_rewritten_whole(self) -> None:
        answer = "x.py\n```python\ndef double(n):\n    return n + n\n```\n"
        out = jc.attempt(self.root, self.EXCERPT, FakeClient(answer), "m", checks=self.checks())
        self.assertEqual((out["status"], out["files"], self.checks_called), ("edit_failed", [], []))
        self.assertIn("x.py", out["detail"])

    def test_the_second_attempt_is_told_why_the_first_failed(self) -> None:
        first = {"task_id": "t1", "status": "forbidden", "detail": "path/to/x.py: no", "checks_json": None}
        note = jc.previous_failure([first], "t1")
        self.assertIn("path/to/x.py: no", note)
        prompt = jc.build_prompt(self.root, {**TASK, "previous_failure": note})
        self.assertIn(note, prompt)
        self.assertNotEqual(prompt, jc.build_prompt(self.root, TASK))  # temperature 0: the same prompt = the same answer
        self.assertTrue(prompt.rstrip().endswith("add a test"))
        failed = {"task_id": "t1", "status": "checks_failed", "detail": "", "checks_json": json.dumps(
            {"passed": False, "steps": [{"name": "compile", "ok": True, "detail": "fine"},
                                        {"name": "tests", "ok": False, "detail": "FAIL: test_double"}]})}
        self.assertIn("FAIL: test_double", jc.previous_failure([first, failed], "t1"))
        self.assertIsNone(jc.previous_failure([first], "other"))
        # a slow model says nothing about its code: the reason before it stays the one to tell
        slow = {"task_id": "t1", "status": "model_failed", "detail": "deadline", "checks_json": None}
        self.assertIsNone(jc.previous_failure([slow], "t1"))
        self.assertEqual(jc.previous_failure([first, slow], "t1"), note)

    def test_the_morning_passes_the_reason_on(self) -> None:
        (self.root / "jarvis_coder_tasks.json").write_text(json.dumps({"tasks": [TASK]}), encoding="utf-8")
        seen: list[dict] = []

        def fake_attempt(root, task, client, model, **kw):
            seen.append(task)
            return {"attempt_id": f"a{len(seen)}", "task_id": task["id"], "status": "edit_failed", "model": model,
                    "detail": "x.py: SEARCH 0"}
        for day in ("04", "05"):
            jc.run_morning(self.root, client=FakeClient(""), config={"enabled": True, "models": ["qwen2.5:7b"]},
                           now=datetime.fromisoformat(f"2026-12-{day}T09:00").replace(tzinfo=ATHENS),
                           attempt_fn=fake_attempt)
        self.assertIsNone(seen[0].get("previous_failure"))
        self.assertIn("x.py: SEARCH 0", seen[1]["previous_failure"])


class JudgmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_first_ten_that_count_are_judged_only_once_all_are_final(self) -> None:
        jc.record(self.root, {"attempt_id": "a00", "task_id": "t", "status": "model_failed", "model": "m"})
        jc.record(self.root, {"attempt_id": "a01", "task_id": "t", "status": "ready_for_review", "model": "m"})
        for i in range(2, 12):
            jc.record(self.root, {"attempt_id": f"a{i:02d}", "task_id": "t", "status": "checks_failed", "model": "m"})
        summary = jc.summary(self.root)  # a01 waits for review: the first ten are not final yet
        self.assertEqual((summary["verdict"], summary["judged"], summary["skipped"]), ("collecting", 10, 1))
        jc.review(self.root, "a01", "pass", "", delete_branch=False)
        self.assertEqual(jc.summary(self.root)["verdict"], "stopped")  # 1 clean of the first ten, not a11 instead


class CheckEnvironmentTests(unittest.TestCase):
    def test_the_checks_run_without_credentials(self) -> None:
        with mock.patch.dict(os.environ, {"APCA_API_SECRET_KEY": "s", "ALPACA_KEY": "k", "FMP_API_KEY": "f",
                                          "PATH": "p", "SYSTEMROOT": "C:\\Windows"}):
            env = jc.check_env()
        self.assertFalse({"APCA_API_SECRET_KEY", "ALPACA_KEY", "FMP_API_KEY"} & set(env))
        self.assertEqual((env["PATH"], env["PYTHONNOUSERSITE"]), ("p", "1"))


class StreamingTests(unittest.TestCase):
    """The model call streams and reports Ollama's own timings; a slow server ends at the deadline, never raises."""

    def serve(self, lines: list[dict], pause: float = 0.0):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - the http.server name
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for line in lines:
                    time.sleep(pause)
                    try:
                        self.wfile.write((json.dumps(line) + "\n").encode("utf-8"))
                        self.wfile.flush()
                    except OSError:
                        return

            def log_message(self, *args) -> None:
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        config = {**jc.DEFAULT_CONFIG, "ollama_host": f"http://127.0.0.1:{server.server_address[1]}"}
        return jc.OllamaCoder(config)

    def test_the_answer_and_its_speed(self) -> None:
        done = {"response": "", "done": True, "done_reason": "stop", "prompt_eval_count": 280,
                "prompt_eval_duration": 10_000_000_000, "eval_count": 80, "eval_duration": 10_000_000_000,
                "load_duration": 2_000_000_000}
        client = self.serve([{"response": "FILE: a.py\n"}, {"response": "```python\nx = 1\n```"}, done])
        text, stats = client.generate("m", "s", "p", time.time() + 30)
        self.assertEqual(text, "FILE: a.py\n```python\nx = 1\n```")
        self.assertEqual((stats["prompt_tps"], stats["written_tps"], stats["load_seconds"], stats.get("error")),
                         (28.0, 8.0, 2.0, None))

    def test_a_slow_model_stops_at_the_deadline_with_what_it_wrote(self) -> None:
        client = self.serve([{"response": "a"}] * 50, pause=0.1)
        text, stats = client.generate("m", "s", "p", time.time() + 1.0)
        self.assertEqual(stats["error"], "deadline")
        self.assertLess(stats["seconds"], 4)
        self.assertEqual(stats["written_tokens"], len(text))

    def test_no_server_is_an_error_not_an_exception(self) -> None:
        client = jc.OllamaCoder({**jc.DEFAULT_CONFIG, "ollama_host": "http://127.0.0.1:9"})
        text, stats = client.generate("m", "s", "p", time.time() + 5)
        self.assertEqual(text, "")
        self.assertTrue(stats["error"])


class ShippedTasksTests(unittest.TestCase):
    def test_the_seed_tasks_name_only_allowed_files_and_the_pilot_is_on(self) -> None:
        root = Path(__file__).resolve().parents[1]
        tasks = jc.load_tasks(root)
        self.assertTrue(tasks)
        manifest = jc.manifest_files(root)
        self.assertTrue(manifest)
        for task in tasks:
            self.assertEqual([p for p in task["allowed_paths"] if jc.forbidden(p, manifest)], [], task["id"])
        self.assertTrue(jc.load_config(root)["enabled"])  # owner 2026-12-03: on after the review

    def test_every_seed_task_resolves_and_fits_the_model_window(self) -> None:
        root = Path(__file__).resolve().parents[1]
        config = jc.load_config(root)
        for task in jc.load_tasks(root):
            prompt = jc.build_prompt(root, task)  # raises for an excerpt that does not exist
            need = jc.prompt_tokens(jc.SYSTEM, prompt) + int(config["num_predict"])
            self.assertLessEqual(need, int(config["num_ctx"]), task["id"])


class ReportTests(unittest.TestCase):
    def test_the_report_shows_the_pilot(self) -> None:
        section = {"attempts": 3, "checks_passed": 2, "reviewed": 1, "clean": 1, "verdict": "collecting",
                   "waiting_review": ["a2"], "latest": {"task_id": "t1", "status": "ready_for_review", "model": "m"}}
        md, _ = render({"day": "2026-12-04", "sections": {"coder": section}})
        self.assertIn("Κώδικας από τον Jarvis (πιλότος)", md)
        self.assertIn("περιμένει review: πες στη συνομιλία Ecosystem code review «κάνε review τον κώδικα του Jarvis a2»", md)

    def test_the_pilot_page_says_whom_to_ask_for_the_review(self) -> None:
        result = {"attempts": 1, "skipped": 0, "checks_passed": 1, "reviewed": 0, "clean": 0, "judged": 0,
                  "verdict": "collecting", "by_model": {}, "waiting_review": ["a2"], "latest": None}
        self.assertIn("πες στη συνομιλία Ecosystem code review «κάνε review τον κώδικα του Jarvis a2»",
                      jc.render(result))


if __name__ == "__main__":
    unittest.main()
