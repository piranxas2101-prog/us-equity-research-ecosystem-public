"""The one way a version reaches the live folder: never while a run works on it (owner 2026-12-16)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import install_release as ir

NOW = datetime(2026, 12, 20, 12, 0)


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args],
                          cwd=folder, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


class RepoCase(unittest.TestCase):
    """A real git repository with a live folder on main and a candidate branch one commit ahead."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.live = Path(folder.name) / "live"
        shutil.copytree(self.template(), self.live)  # one repository for all tests: every git call costs on Windows
        self.first = git(self.live, "rev-parse", "HEAD")
        self.tested: list[str] = []
        self.processes: list[ir.Process] = []
        self.next_start: datetime | None = None
        self.running_tasks: list[str] = []

    @staticmethod
    @lru_cache(maxsize=1)
    def template() -> Path:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        unittest.addModuleCleanup(folder.cleanup)
        live = Path(folder.name) / "live"
        live.mkdir()
        git(live, "init", "-q", "-b", "main")
        git(live, "config", "user.name", "t")
        git(live, "config", "user.email", "t@t")
        (live / "job.py").write_text("old\n", encoding="utf-8")
        (live / "orders.py").write_text("old\n", encoding="utf-8")
        (live / ".gitignore").write_text("logs/\n", encoding="utf-8")
        (live / "release_manifest.json").write_text(json.dumps({
            "period": {"id": "P9", "start": "2026-12-21", "end": "2027-01-22"}, "files": ["orders.py"],
            "config_keys": {"scanner_config.json": ["paper_session"]}}), encoding="utf-8")
        (live / "scanner_config.json").write_text(json.dumps({"paper_session": {"max": 1}, "power": 1}), encoding="utf-8")
        git(live, "add", "-A")
        git(live, "commit", "-q", "-m", "first")
        return live

    def candidate(self, **files: str) -> str:
        git(self.live, "checkout", "-q", "-b", f"work{len(files)}{abs(hash(tuple(files.items())))}")
        for name, text in files.items():
            (self.live / name.replace("__", ".")).write_text(text, encoding="utf-8")
        git(self.live, "commit", "-q", "-a", "-m", "change")
        sha = git(self.live, "rev-parse", "HEAD")
        git(self.live, "checkout", "-q", "main")
        return sha

    def world(self, *, tests_ok: bool = True, during_tests=None, now: datetime = NOW) -> ir.World:
        def run_tests(root: Path, sha: str) -> bool:
            self.tested.append(sha)
            if during_tests:
                during_tests()
            return tests_ok
        return ir.World(now=lambda: now, processes=lambda: list(self.processes),
                        next_start=lambda: self.next_start, running_tasks=lambda: list(self.running_tasks),
                        run_tests=run_tests)

    def head(self) -> str:
        return git(self.live, "rev-parse", "HEAD")


class InstallTests(RepoCase):
    def test_a_tested_version_is_installed_and_logged(self) -> None:
        sha = self.candidate(job__py="new\n")
        result = ir.install(self.live, sha, self.world())
        self.assertEqual((result["from"], result["to"], self.head()), (self.first, sha, sha))
        self.assertEqual((self.live / "job.py").read_text(encoding="utf-8"), "new\n")
        self.assertEqual(self.tested, [sha])
        self.assertEqual([e["action"] for e in ir.history(self.live)], ["install"])

    def test_nothing_is_installed_while_a_run_works(self) -> None:
        sha = self.candidate(job__py="new\n")
        self.processes = [ir.Process(5, f'powershell.exe -File "{self.live}\\job.py"')]
        with self.assertRaisesRegex(ir.Refused, r"job\.py \(διεργασία 5\)"):
            ir.install(self.live, sha, self.world())
        self.assertEqual((self.head(), self.tested), (self.first, []))

    def test_a_run_that_starts_during_the_tests_stops_the_install(self) -> None:
        sha = self.candidate(job__py="new\n")
        with self.assertRaises(ir.Refused):
            ir.install(self.live, sha, self.world(
                during_tests=lambda: self.processes.append(ir.Process(7, "python.exe job.py run"))))
        self.assertEqual(self.head(), self.first)

    def test_a_start_planned_in_the_next_half_hour_stops_the_install(self) -> None:
        sha = self.candidate(job__py="new\n")
        self.next_start = NOW + timedelta(minutes=29)
        with self.assertRaisesRegex(ir.Refused, "12:29"):
            ir.install(self.live, sha, self.world())

    def test_unknown_processes_or_schedule_stop_the_install(self) -> None:
        sha = self.candidate(job__py="new\n")
        world = self.world()
        for broken in ("processes", "next_start", "running_tasks"):
            def fail():
                raise OSError("no answer")
            with self.subTest(broken), self.assertRaisesRegex(ir.Refused, "no answer"):
                ir.install(self.live, sha, ir.World(**{**vars(world), broken: fail}))
        self.assertEqual(self.head(), self.first)

    def test_failing_tests_install_nothing(self) -> None:
        sha = self.candidate(job__py="new\n")
        with self.assertRaisesRegex(ir.Refused, "τεστ"):
            ir.install(self.live, sha, self.world(tests_ok=False))
        self.assertEqual(self.head(), self.first)

    def test_uncommitted_changes_or_another_branch_in_the_live_folder_stop_it(self) -> None:
        sha = self.candidate(job__py="new\n")
        (self.live / "job.py").write_text("edited by hand\n", encoding="utf-8")
        with self.assertRaisesRegex(ir.Refused, "job.py"):
            ir.install(self.live, sha, self.world())
        git(self.live, "checkout", "-q", "job.py")
        git(self.live, "checkout", "-q", "-b", "elsewhere")
        with self.assertRaisesRegex(ir.Refused, "elsewhere"):
            ir.install(self.live, sha, self.world())

    def test_a_version_that_lost_what_is_live_is_refused(self) -> None:
        sha = self.candidate(job__py="new\n")
        (self.live / "orders.py").write_text("fixed live\n", encoding="utf-8")
        git(self.live, "commit", "-q", "-a", "-m", "live moved on")
        with self.assertRaisesRegex(ir.Refused, "δεν περιέχει"):
            ir.install(self.live, sha, self.world())

    def test_an_unknown_version_and_the_version_already_live_are_refused(self) -> None:
        with self.assertRaises(ir.Refused):
            ir.install(self.live, "nosuchref", self.world())
        with self.assertRaisesRegex(ir.Refused, "ήδη"):
            ir.install(self.live, self.first, self.world())


class HalfSwitchTests(RepoCase):
    """Debug 2026-12-16: a file held open stopped git in the middle and left two versions mixed in the live folder."""

    def mixed_candidate(self) -> str:
        git(self.live, "checkout", "-q", "-b", "mixed")
        (self.live / "job.py").write_text("new\n", encoding="utf-8")
        (self.live / "added.py").write_text("new\n", encoding="utf-8")
        git(self.live, "rm", "-q", "orders.py")
        git(self.live, "add", "-A")
        git(self.live, "commit", "-q", "-m", "change, add and delete")
        sha = git(self.live, "rev-parse", "HEAD")
        git(self.live, "checkout", "-q", "main")
        return sha

    def hold(self, name: str, share: str) -> subprocess.Popen:
        held = subprocess.Popen(["powershell.exe", "-NoProfile", "-Command",
                                 f"$f=[IO.File]::Open('{self.live / name}','Open','Read','{share}'); 'held'; "
                                 "[void][Console]::In.ReadLine()"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: held.poll() is None and held.communicate("\n", timeout=30))
        self.assertEqual(held.stdout.readline().strip(), "held")
        return held

    def assert_old_version_is_whole(self) -> None:
        self.assertEqual(self.head(), self.first)
        self.assertEqual(git(self.live, "status", "--porcelain"), "")
        self.assertEqual((self.live / "job.py").read_text(encoding="utf-8"), "old\n")
        self.assertFalse((self.live / "added.py").exists())

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_a_file_held_open_leaves_the_old_version_whole(self) -> None:
        sha = self.mixed_candidate()
        for share in ("Read", "ReadWrite"):  # seen before the switch, and met by git in the middle of it
            with self.subTest(share):
                held = self.hold("orders.py", share)
                with self.assertRaisesRegex(ir.Refused, "orders.py"):
                    ir.install(self.live, sha, self.world())
                held.communicate("\n", timeout=30)
                self.assert_old_version_is_whole()
                self.assertEqual(ir.history(self.live), [])

    def test_a_file_already_standing_where_the_new_version_adds_one_is_kept(self) -> None:
        sha = self.mixed_candidate()
        (self.live / "added.py").write_text("somebody's notes", encoding="utf-8")
        with self.assertRaisesRegex(ir.Refused, "added.py"):
            ir.install(self.live, sha, self.world())
        self.assertEqual((self.live / "added.py").read_text(encoding="utf-8"), "somebody's notes")
        self.assertEqual(self.head(), self.first)

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_an_unreadable_file_is_named_as_held_open_not_as_a_change(self) -> None:
        sha = self.candidate(job__py="new\n")
        (self.live / "job.py").touch()
        self.hold("job.py", "None")
        with self.assertRaisesRegex(ir.Refused, "ανοιχτό.*job.py"):
            ir.install(self.live, sha, self.world())


class OneAtATimeTests(RepoCase):
    """Debug 2026-12-16: a second install whose switch failed put the old version back over the first one's."""

    def test_a_second_install_is_refused_while_the_first_one_works(self) -> None:
        sha = self.candidate(job__py="new\n")
        second: list[str] = []

        def another() -> None:
            for action in (lambda: ir.install(self.live, sha, self.world()), lambda: ir.rollback(self.live, self.world())):
                with self.assertRaisesRegex(ir.Refused, "Μια άλλη εγκατάσταση") as refused:
                    action()
                second.append(str(refused.exception))

        self.assertEqual(ir.install(self.live, sha, self.world(during_tests=another))["to"], sha)
        self.assertEqual((len(second), self.head(), len(ir.history(self.live))), (2, sha, 1))

    def test_the_lock_is_free_again_after_a_refusal(self) -> None:
        sha = self.candidate(job__py="new\n")
        with self.assertRaises(ir.Refused):
            ir.install(self.live, sha, self.world(tests_ok=False))
        self.assertEqual(ir.install(self.live, sha, self.world())["to"], sha)

    def test_a_version_somebody_else_brought_meanwhile_is_not_put_back(self) -> None:
        sha = self.candidate(job__py="new\n")
        others = self.candidate(orders__py="someone else's\n")
        real = ir._git

        def moved_by_hand(live: Path, *args: str) -> str:
            if args[0] == "merge":
                git(self.live, "merge", "-q", "--ff-only", others)
                raise ir.Refused("index.lock")
            return real(live, *args)

        with mock.patch.object(ir, "_git", side_effect=moved_by_hand), self.assertRaisesRegex(ir.Refused, others[:7]):
            ir.install(self.live, sha, self.world())
        self.assertEqual(self.head(), others)
        self.assertEqual((self.live / "orders.py").read_text(encoding="utf-8"), "someone else's\n")


class AfterRollbackTests(RepoCase):
    """Debug 2026-12-16: after a rollback, merging main into the branch silently kept the old files."""

    def rolled_back(self) -> str:
        """v2 changes both files and is rolled back; the branch then fixes one of them. Returns the rollback commit."""
        git(self.live, "checkout", "-q", "-b", "work")
        for name in ("job.py", "orders.py"):
            (self.live / name).write_text("v2\n", encoding="utf-8")
        git(self.live, "commit", "-q", "-a", "-m", "v2")
        git(self.live, "checkout", "-q", "main")
        ir.install(self.live, "work", self.world())
        undone = ir.rollback(self.live, self.world())["to"]
        git(self.live, "checkout", "-q", "work")
        (self.live / "job.py").write_text("v2 fixed\n", encoding="utf-8")
        git(self.live, "commit", "-q", "-a", "-m", "fix")
        git(self.live, "merge", "-q", "-X", "ours", "-m", "merge main", "main")
        git(self.live, "checkout", "-q", "main")
        return undone

    def test_the_rollback_must_be_reverted_on_the_branch_first(self) -> None:
        undone = self.rolled_back()
        with self.assertRaisesRegex(ir.Refused, f"git revert {undone[:7]}"):
            ir.install(self.live, "work", self.world())
        git(self.live, "checkout", "-q", "work")
        git(self.live, "revert", "--no-edit", "-X", "ours", undone)
        git(self.live, "checkout", "-q", "main")
        ir.install(self.live, "work", self.world())
        self.assertEqual((self.live / "orders.py").read_text(encoding="utf-8"), "v2\n")
        self.assertEqual((self.live / "job.py").read_text(encoding="utf-8"), "v2 fixed\n")

    def test_leaving_the_old_files_on_purpose_is_said_once(self) -> None:
        undone = self.rolled_back()
        result = ir.install(self.live, "work", self.world(), keep_rollback="v2 is dropped")
        self.assertEqual(result["keep_rollback"], "v2 is dropped")
        git(self.live, "checkout", "-q", "-b", "next")
        (self.live / "job.py").write_text("next\n", encoding="utf-8")
        git(self.live, "commit", "-q", "-a", "-m", "next")
        git(self.live, "checkout", "-q", "main")
        self.assertEqual(ir.install(self.live, "next", self.world())["still_left_out"], [undone[:7]])
        git(self.live, "revert", "--no-edit", "-X", "ours", undone)  # taken back in: nothing is left out any more
        git(self.live, "branch", "-q", "again")
        git(self.live, "reset", "-q", "--hard", "next")
        self.assertEqual(ir.install(self.live, "again", self.world())["still_left_out"], [])

    def test_a_second_rollback_is_asked_about_although_the_first_was_kept(self) -> None:
        self.rolled_back()
        ir.install(self.live, "work", self.world(), keep_rollback="v2 is dropped")
        ir.rollback(self.live, self.world())
        git(self.live, "checkout", "-q", "-b", "later")
        (self.live / "job.py").write_text("later\n", encoding="utf-8")
        git(self.live, "commit", "-q", "-a", "-m", "later")
        git(self.live, "checkout", "-q", "main")
        with self.assertRaisesRegex(ir.Refused, "git revert"):
            ir.install(self.live, "later", self.world())


class AfternoonSessionTests(RepoCase):
    """The signals the afternoon session gives (its own description, 2026-12-16)."""

    def session_log(self, name: str, *lines: str) -> None:
        (self.live / "logs").mkdir(exist_ok=True)
        (self.live / "logs" / name).write_text("\ufeff" + "\n".join(lines) + "\n", encoding="utf-8")

    def lock(self, modified: datetime) -> Path:
        path = self.live / "logs" / "afternoon_session.lock"
        path.parent.mkdir(exist_ok=True)
        path.write_text("pid=1 started=x", encoding="utf-8")
        os.utime(path, (modified.timestamp(), modified.timestamp()))
        return path

    def assert_refused(self, pattern: str) -> None:
        with self.assertRaisesRegex(ir.Refused, pattern):
            ir.check_quiet(self.live, self.world())

    def test_a_running_task_stops_it_even_when_no_process_is_recognised(self) -> None:
        self.running_tasks = ["Ecosystem Preopen Check"]
        self.assert_refused("Ecosystem Preopen Check")

    def test_a_session_log_without_its_end_stops_it(self) -> None:
        # typed inside an open PowerShell window, the launcher shows only as "powershell.exe"
        self.session_log("afternoon_session_20261220_110000.log", "2026-12-20T11:00:01 Pre-open check...")
        self.assert_refused("afternoon_session_20261220_110000.log")

    def test_every_known_end_of_a_session_is_accepted(self) -> None:
        for end in ("2026-12-20T11:40:43 [hibernate] Paper session finished; idle 499 minute(s). Hibernating.",
                    "2026-12-20T11:40:43 Rest step gave up; the computer stays on.",
                    "2026-12-20T11:00:01 Weekend in New York; nothing to do."):
            with self.subTest(end):
                self.session_log("afternoon_session_20261220_110000.log", "2026-12-20T11:00:01 Start", end)
                ir.check_quiet(self.live, self.world())

    def test_only_the_newest_log_of_the_last_day_counts(self) -> None:
        self.session_log("afternoon_session_20261218_160000.log", "no end, long ago")
        ir.check_quiet(self.live, self.world())

    def test_the_operator_can_confirm_that_a_crashed_session_is_over(self) -> None:
        sha = self.candidate(job__py="new\n")
        self.session_log("afternoon_session_20261220_110000.log", "crashed here")
        result = ir.install(self.live, sha, self.world(), session_over="restart at 11:30")
        self.assertEqual(result["session_over"], "restart at 11:30")

    def test_the_confirmation_does_not_lift_the_other_checks(self) -> None:
        self.processes = [ir.Process(5, "python.exe job.py")]
        with self.assertRaisesRegex(ir.Refused, "job.py"):
            ir.check_quiet(self.live, self.world(), session_over="sure")

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_a_lock_held_by_the_launcher_stops_it_and_a_released_one_does_not(self) -> None:
        path = self.lock(NOW)
        held = subprocess.Popen(["powershell.exe", "-NoProfile", "-Command",
                                 f"$f=[IO.File]::Open('{path}','Open','Write','Read'); 'held'; [void][Console]::In.ReadLine()"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(held.stdout.readline().strip(), "held")
            self.assert_refused("afternoon_session.lock")
        finally:
            held.communicate("\n", timeout=30)
        ir.check_quiet(self.live, self.world())
        self.assertEqual(path.read_text(encoding="utf-8"), "pid=1 started=x")

    def test_a_released_lock_of_that_session_settles_a_log_without_an_end(self) -> None:
        self.session_log("afternoon_session_20261220_110000.log", "crashed here")
        self.lock(datetime(2026, 12, 20, 11, 0, 0))
        ir.check_quiet(self.live, self.world())

    def test_a_second_copy_started_seconds_later_is_not_covered_by_the_first_ones_lock(self) -> None:
        self.session_log("afternoon_session_20261220_110030.log", "second copy, lock not taken")
        self.lock(datetime(2026, 12, 20, 11, 0, 0))
        self.assert_refused("afternoon_session_20261220_110030.log")

    def test_a_log_with_an_impossible_date_is_ignored(self) -> None:
        self.session_log("afternoon_session_99999999_999999.log", "not a session")
        ir.check_quiet(self.live, self.world())

    def test_the_lock_of_an_earlier_session_says_nothing_about_a_newer_log(self) -> None:
        # after a rollback the launcher may be a version that takes no lock
        self.session_log("afternoon_session_20261220_110000.log", "still running?")
        self.lock(datetime(2026, 12, 19, 16, 0, 0))
        self.assert_refused("afternoon_session_20261220_110000.log")


class FrozenPeriodTests(RepoCase):
    INSIDE = datetime(2026, 12, 22, 12, 0)

    def test_what_reaches_orders_needs_the_owners_words_inside_a_period(self) -> None:
        sha = self.candidate(orders__py="new\n")
        with self.assertRaisesRegex(ir.Refused, "orders.py"):
            ir.install(self.live, sha, self.world(now=self.INSIDE))
        result = ir.install(self.live, sha, self.world(now=self.INSIDE), owner_ok="ναι, 2026-12-22")
        self.assertEqual(result["owner_ok"], "ναι, 2026-12-22")
        self.assertEqual(result["release_changes"], ["orders.py"])

    def test_a_listed_config_section_counts_and_another_one_does_not(self) -> None:
        sha = self.candidate(scanner_config__json=json.dumps({"paper_session": {"max": 1}, "power": 2}))
        ir.install(self.live, sha, self.world(now=self.INSIDE))
        sha = self.candidate(scanner_config__json=json.dumps({"paper_session": {"max": 9}, "power": 2}))
        with self.assertRaisesRegex(ir.Refused, "scanner_config.json: paper_session"):
            ir.install(self.live, sha, self.world(now=self.INSIDE))

    def test_the_period_comes_from_the_live_manifest_not_the_new_one(self) -> None:
        manifest = {"period": {"id": "P9", "start": "2030-01-01", "end": "2030-01-02"}, "files": []}
        sha = self.candidate(orders__py="new\n", release_manifest__json=json.dumps(manifest))
        with self.assertRaisesRegex(ir.Refused, "orders.py"):
            ir.install(self.live, sha, self.world(now=self.INSIDE))

    def test_the_manifest_itself_is_part_of_what_needs_the_owner(self) -> None:
        """Code review 2026-12-16: a version that only dropped a file from the list, or ended the period, passed; the
        next one could then change that file freely."""
        live = json.loads((self.live / "release_manifest.json").read_text(encoding="utf-8"))
        for name, edited in (("files", {**live, "files": []}),
                             ("period", {**live, "period": {"id": "P9", "start": "2026-12-21", "end": "2026-12-21"}}),
                             ("config_keys", {**live, "config_keys": {}})):
            with self.subTest(name):
                sha = self.candidate(release_manifest__json=json.dumps(edited))
                with self.assertRaisesRegex(ir.Refused, f"release_manifest.json: {name}"):
                    ir.install(self.live, sha, self.world(now=self.INSIDE))
        sha = self.candidate(release_manifest__json=json.dumps({**live, "note": "only words"}))
        self.assertEqual(ir.install(self.live, sha, self.world(now=self.INSIDE))["release_changes"], [])

    def test_a_file_that_the_new_version_lists_counts_too(self) -> None:
        live = json.loads((self.live / "release_manifest.json").read_text(encoding="utf-8"))
        sha = self.candidate(job__py="new\n", release_manifest__json=json.dumps({**live, "files": ["orders.py", "job.py"]}))
        self.assertIn("job.py", ir.release_changes(self.live, self.first, sha))

    def test_a_manifest_that_cannot_be_read_stops_the_install(self) -> None:
        # read as "no period", it would have let everything through
        sha = self.candidate(orders__py="new\n", release_manifest__json="{broken")
        with self.assertRaisesRegex(ir.Refused, "release_manifest.json"):
            ir.install(self.live, sha, self.world())
        (self.live / "release_manifest.json").write_text("{broken", encoding="utf-8")
        git(self.live, "commit", "-q", "-a", "-m", "broken")
        sha = self.candidate(orders__py="new\n")
        with self.assertRaisesRegex(ir.Refused, "release_manifest.json"):
            ir.install(self.live, sha, self.world(now=self.INSIDE))

    def test_outside_the_period_the_change_is_only_recorded(self) -> None:
        sha = self.candidate(orders__py="new\n")
        self.assertEqual(ir.install(self.live, sha, self.world())["release_changes"], ["orders.py"])


class ResearchRunTests(RepoCase):
    """A run typed inside an open PowerShell window shows only as "powershell.exe" between two steps; its own pointer
    still says that it works (code review 2026-12-16)."""

    def pointer(self, name: str, **fields) -> None:
        (self.live / "output").mkdir(exist_ok=True)
        (self.live / "output" / name).write_text(json.dumps({"run_id": "run_x", "pid": os.getpid(), **fields}), encoding="utf-8")

    def test_a_run_whose_process_lives_stops_it(self) -> None:
        now = datetime.now().astimezone().isoformat()
        for name, status in (("full_research_control_plane_background_latest.json", "running_pipeline"),
                             ("fallback_research_latest.json", "running")):
            with self.subTest(name):
                self.pointer(name, status=status, started_at=now)
                with self.assertRaisesRegex(ir.Refused, "run_x"):
                    ir.check_quiet(self.live, self.world())
                self.pointer(name, status="completed", started_at=now)
                ir.check_quiet(self.live, self.world())

    def test_a_dead_run_does_not_and_an_unreadable_pointer_does(self) -> None:
        name = "full_research_control_plane_background_latest.json"
        self.pointer(name, status="running_pipeline", pid=0, started_at="2026-11-12T00:36:55+02:00")
        ir.check_quiet(self.live, self.world())
        for text in ("{half", "[]"):
            (self.live / "output" / name).write_text(text, encoding="utf-8")
            with self.subTest(text), self.assertRaises(ir.Refused):
                ir.check_quiet(self.live, self.world())
        for pid in (None, "abc"):  # it says that it runs, and not in which process: unknown
            self.pointer(name, status="running_pipeline", pid=pid, started_at="2026-11-12T00:36:55+02:00")
            with self.subTest(pid), self.assertRaisesRegex(ir.Refused, name):
                ir.check_quiet(self.live, self.world())


class RollbackTests(RepoCase):
    def test_rollback_brings_the_old_files_back_in_a_new_commit(self) -> None:
        sha = self.candidate(job__py="new\n")
        ir.install(self.live, sha, self.world())
        result = ir.rollback(self.live, self.world())
        self.assertEqual((self.live / "job.py").read_text(encoding="utf-8"), "old\n")
        self.assertEqual(git(self.live, "rev-parse", "HEAD^"), sha)  # history is kept: no forced push is needed
        self.assertEqual((result["restores"], result["to"]), (self.first, self.head()))
        self.assertEqual([e["action"] for e in ir.history(self.live)], ["install", "rollback"])

    def test_rollback_says_when_the_library_lock_goes_back_too(self) -> None:
        (self.live / ir.LOCK_FILE).write_text("a==1\n", encoding="utf-8")
        git(self.live, "add", "-A")
        git(self.live, "commit", "-q", "-m", "lock")
        ir.install(self.live, self.candidate(**{ir.LOCK_FILE.replace(".", "__"): "a==2\n"}), self.world())
        self.assertTrue(ir.rollback(self.live, self.world())["lock_changed"])

    def test_rollback_is_refused_during_a_run_and_when_there_is_nothing_to_undo(self) -> None:
        with self.assertRaisesRegex(ir.Refused, "εγκατάσταση"):
            ir.rollback(self.live, self.world())
        ir.install(self.live, self.candidate(job__py="new\n"), self.world())
        self.processes = [ir.Process(5, "python.exe job.py")]
        with self.assertRaises(ir.Refused):
            ir.rollback(self.live, self.world())

    def test_rollback_is_refused_when_the_live_folder_moved_since(self) -> None:
        ir.install(self.live, self.candidate(job__py="new\n"), self.world())
        (self.live / "orders.py").write_text("later fix\n", encoding="utf-8")
        git(self.live, "commit", "-q", "-a", "-m", "later fix")
        with self.assertRaisesRegex(ir.Refused, "άλλαξε"):
            ir.rollback(self.live, self.world())

    def test_a_rollback_inside_a_period_follows_the_same_rule(self) -> None:
        ir.install(self.live, self.candidate(orders__py="new\n"), self.world())
        with self.assertRaisesRegex(ir.Refused, "orders.py"):
            ir.rollback(self.live, self.world(now=FrozenPeriodTests.INSIDE))


class BusyTests(RepoCase):
    def busy(self, *lines: str) -> list[str]:
        return [p.command for p in ir.busy_processes(self.live, [ir.Process(i, c) for i, c in enumerate(lines)])]

    def test_any_script_of_the_live_folder_counts_except_the_control_center(self) -> None:
        (self.live / "control_center.py").write_text("", encoding="utf-8")
        (self.live / "nightly.ps1").write_text("", encoding="utf-8")
        (self.live / "install_release.py").write_text("", encoding="utf-8")
        work = [r'conhost.exe --headless powershell.exe -File "C:\x y\nightly.ps1"', "python.exe -W ignore job.py run --x 1",
                r"powershell.exe -File .\NIGHTLY.ps1"]
        idle = ["python.exe install_release.py install abc", "python.exe control_center.py --port 8770", "python.exe -m unittest discover -s tests -p test_*.py",
                r"powershell.exe -File C:\Temp\h.ps1", "python.exe", "python.exe other_job.py"]
        self.assertEqual(self.busy(*work, *idle), work)


    def test_modules_package_scripts_and_inline_code_count_too(self) -> None:
        (self.live / "registry").mkdir()
        (self.live / "registry" / "calendar_sync.py").write_text("", encoding="utf-8")
        git(self.live, "add", "-A")
        work = ["python.exe -m registry.calendar_sync sync", r"python.exe registry\calendar_sync.py sync", "python.exe -m job",
                'python.exe -W ignore -c "import job; job.main()"']
        idle = ["python.exe -m unittest tests.test_job", r"python.exe other\calendar_sync.py", 'python.exe -c "print(1)"',
                'python.exe -c "import install_release"', "python.exe -m http.server"]
        self.assertEqual(self.busy(*work, *idle), work)


class AfterTheSwitchTests(RepoCase):
    def test_a_run_that_started_during_the_switch_is_reported(self) -> None:
        sha = self.candidate(job__py="new\n")
        world = self.world()
        answers = iter([[], [], [ir.Process(9, "python.exe job.py run")]])
        result = ir.install(self.live, sha, ir.World(**{**vars(world), "processes": lambda: next(answers)}))
        self.assertEqual(result["started_meanwhile"], ["job.py (διεργασία 9)"])
        self.assertEqual(ir.install(self.live, self.candidate(job__py="newer\n"), world)["started_meanwhile"], [])


class PeriodTests(unittest.TestCase):
    def test_both_ends_belong_to_the_period(self) -> None:
        manifest = {"period": {"start": "2026-11-23", "end": "2026-12-18"}}
        for day, inside in ((date(2026, 11, 22), False), (date(2026, 11, 23), True), (date(2026, 12, 18), True),
                            (date(2026, 12, 19), False)):
            with self.subTest(day):
                self.assertEqual(ir.in_period(manifest, day), inside)


if __name__ == "__main__":
    unittest.main()
