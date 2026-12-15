"""Owner 2026-11-18 (ADR-002): retention reports first; it deletes only one rule at a time with --yes, never the
audit record or the databases, never anything newer than its limit."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time
import unittest

import retention as rt

NOW = time.time()


def touch(path: Path, days_old: float, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    stamp = NOW - days_old * 86400
    os.utime(path, (stamp, stamp))
    return path


class RetentionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for i in range(5):
            touch(self.root / "output" / f"baseline_compare_2026110{i}_000000" / "a.json", 30 - i)
        touch(self.root / "output" / "ecosystem_test_reports" / "old_run" / "r.md", 90)
        touch(self.root / "output" / "ecosystem_test_reports" / "new_run" / "r.md", 5)
        os.utime(self.root / "output" / "ecosystem_test_reports" / "old_run", (NOW - 90 * 86400,) * 2)
        touch(self.root / "logs" / "old.log", 90)
        touch(self.root / "logs" / "new.log", 1)
        touch(self.root / "output" / "runs" / "full_research_1" / "manifest.json", 400)
        touch(self.root / "data" / "market_intel.db", 400)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_report_lists_and_deletes_nothing(self) -> None:
        got = rt.report(self.root, now=NOW)
        self.assertEqual((got["rules"]["baseline_compare"]["items"], got["rules"]["test_reports"]["items"],
                          got["rules"]["logs"]["items"]), (2, 1, 1))
        self.assertEqual(len(list((self.root / "output").glob("baseline_compare_*"))), 5)

    def test_baselines_keep_the_newest_three(self) -> None:
        names = [p.name for p in rt.candidates(self.root, "baseline_compare", now=NOW)]
        self.assertEqual(names, ["baseline_compare_20261100_000000", "baseline_compare_20261101_000000"])

    def test_apply_removes_one_rule_only_and_never_the_audit_record(self) -> None:
        result = rt.apply(self.root, "logs", now=NOW)
        self.assertEqual(result["removed"], 1)
        self.assertFalse((self.root / "logs" / "old.log").exists())
        self.assertTrue((self.root / "logs" / "new.log").exists())
        self.assertEqual(len(list((self.root / "output").glob("baseline_compare_*"))), 5)  # other rules untouched
        for rule in rt.RULES:
            rt.apply(self.root, rule, now=NOW)
        self.assertTrue((self.root / "output" / "runs" / "full_research_1" / "manifest.json").exists())
        self.assertTrue((self.root / "data" / "market_intel.db").exists())
        self.assertTrue((self.root / "output" / "ecosystem_test_reports" / "new_run").exists())

    def test_apply_needs_the_owners_yes(self) -> None:
        with self.assertRaises(SystemExit):
            rt.main(["apply", "--rule", "logs", "--root", str(self.root)])
        self.assertTrue((self.root / "logs" / "old.log").exists())


class AutoCleanTests(unittest.TestCase):
    """Owner 2026-12-15: after a finished nightly the copies go by themselves, only when the same bytes are archived."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.out = self.root / "output"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def night(self, day: int, *, archived: bool = True) -> Path:
        run = f"full_research_202611{day:02d}_003000"
        text = f"packet of night {day}"
        if archived:
            self.write(self.out / "runs" / run / "artifacts" / "fundamental_research_packet_latest.json", text)
        return self.write(self.out / f"fundamental_research_packet_{run}.json", text)

    def test_old_copies_go_and_the_newest_seven_and_the_archive_stay(self) -> None:
        nights = [self.night(day) for day in range(1, 11)]
        result = rt.auto(self.root)
        self.assertEqual([p.exists() for p in nights], [False] * 3 + [True] * 7)
        self.assertEqual((result["removed"], result["kept_without_copy"], result["errors"]), (3, 0, 0))
        self.assertEqual(len(list((self.out / "runs").glob("*/artifacts/*.json"))), 10)

    def test_a_file_without_the_same_bytes_in_the_archive_stays(self) -> None:
        missing = self.night(1, archived=False)
        changed = self.night(2)
        changed.write_text("PACKET of night 2", encoding="utf-8")  # same size, other bytes
        for day in range(3, 11):
            self.night(day)
        result = rt.auto(self.root)
        self.assertTrue(missing.exists())
        self.assertTrue(changed.exists())
        self.assertEqual((result["removed"], result["kept_without_copy"]), (1, 2))

    def test_latest_delta_and_other_files_are_never_candidates(self) -> None:
        self.write(self.out / "runs" / "full_research_1" / "artifacts" / "a.json", "same")
        others = [self.write(self.out / name, "same") for name in (
            "babis_shortlist_latest.json", "babis_shortlist_delta_20261101_000000.json", "paper_notes_20261101_000000.json")]
        for day in range(2, 11):
            self.write(self.out / f"babis_shortlist_202611{day:02d}_000000.json", "same")
        self.assertEqual(rt.auto(self.root)["removed"], 2)
        self.assertTrue(all(p.exists() for p in others))

    def test_a_baseline_folder_goes_when_every_file_is_archived_else_only_its_copies(self) -> None:
        self.write(self.out / "runs" / "full_research_1" / "artifacts" / "yankos.json", "archived")
        for day in range(1, 6):
            self.write(self.out / f"baseline_compare_2026110{day}_000000" / "yankos.json", "archived")
        only_here = self.write(self.out / "baseline_compare_20261102_000000" / "petros.json", "only here")
        rt.auto(self.root)
        self.assertEqual(sorted(p.name for p in self.out.glob("baseline_compare_*")),
                         [f"baseline_compare_2026110{day}_000000" for day in range(2, 6)])
        self.assertEqual(list(only_here.parent.iterdir()), [only_here])

    def test_dry_run_deletes_nothing_and_a_real_pass_is_logged(self) -> None:
        nights = [self.night(day) for day in range(1, 10)]
        self.assertEqual(rt.main(["auto", "--dry-run", "--root", str(self.root)]), 0)
        self.assertTrue(all(p.exists() for p in nights))
        log = self.root / "data" / "retention_log.jsonl"
        self.assertFalse(log.exists())
        self.assertEqual(rt.main(["auto", "--root", str(self.root)]), 0)
        row = json.loads(log.read_text(encoding="utf-8"))
        self.assertEqual((row["rule"], row["removed"]), ("auto_duplicates", 2))

    def test_the_nightly_cleans_only_after_a_finished_run_and_after_jarvis(self) -> None:
        text = (rt.ROOT / "hibernate_after_run.ps1").read_text(encoding="utf-8")
        call = text.index('"retention.py") "auto"')
        guard = text.rindex("if (", 0, call)
        self.assertIn('$final.status -in @("completed", "completed_review_required")', text[guard:call])
        self.assertIn("-not $DryRun", text[guard:call])
        self.assertGreater(call, text.rindex('"after-nightly"'))
        self.assertLess(call, text.rindex("hibernate_if_idle.ps1"))


if __name__ == "__main__":
    unittest.main()
