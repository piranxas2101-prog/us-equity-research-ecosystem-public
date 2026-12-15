"""Owner 2026-12-15: the run archive is stored compressed by Windows; every reader still sees the same bytes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import run_archive_compression as rac


@unittest.skipUnless(os.name == "nt", "Windows file compression")
class RunArchiveCompressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.file = self.run_file("full_research_1")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_file(self, run_id: str, *, manifest: bool = True) -> Path:
        folder = self.root / "output" / "runs" / run_id
        path = folder / "artifacts" / "babis_shortlist_latest.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps([{"ticker": "AAA", "score": n % 7} for n in range(20000)]), encoding="utf-8")
        os.utime(path, (1_700_000_000, 1_700_000_000))
        if manifest:
            (folder / "manifest.json").write_text("{}", encoding="utf-8")
        return path

    def test_the_file_takes_less_disk_and_keeps_its_bytes_and_time(self) -> None:
        before, size = self.file.read_bytes(), rac.disk_size(self.file)
        result = rac.compress(self.root)
        self.assertEqual((result["compressed"], result["errors"]), (1, 0))
        self.assertLess(rac.disk_size(self.file), size / 2)
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(self.file.stat().st_mtime, 1_700_000_000)
        self.assertEqual([p.name for p in self.file.parent.iterdir()], [self.file.name])

    def test_a_second_pass_has_nothing_to_do(self) -> None:
        rac.compress(self.root)
        self.assertEqual(rac.compress(self.root)["compressed"], 0)

    def test_a_run_without_a_manifest_is_not_finished_and_is_left_alone(self) -> None:
        unfinished = self.run_file("full_research_2", manifest=False)
        size = rac.disk_size(unfinished)
        self.assertEqual(rac.compress(self.root)["compressed"], 1)
        self.assertEqual(rac.disk_size(unfinished), size)

    def test_the_original_stays_when_the_compressed_copy_differs(self) -> None:
        before = self.file.read_bytes()

        def damage(path: Path) -> None:
            path.write_bytes(b"damaged")

        with mock.patch.object(rac, "_compact", damage):
            result = rac.compress(self.root)
        self.assertEqual((result["compressed"], result["errors"]), (0, 1))
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual([p.name for p in self.file.parent.iterdir()], [self.file.name])

    def test_dry_run_changes_nothing(self) -> None:
        size = rac.disk_size(self.file)
        self.assertEqual(rac.compress(self.root, dry_run=True)["compressed"], 1)
        self.assertEqual(rac.disk_size(self.file), size)

    def test_a_failure_is_an_exit_code_and_a_pass_is_logged(self) -> None:
        self.assertEqual(rac.main(["--root", str(self.root)]), 0)
        row = json.loads((self.root / "data" / "retention_log.jsonl").read_text(encoding="utf-8"))
        self.assertEqual((row["rule"], row["compressed"]), ("compress_runs", 1))

    def test_the_nightly_compresses_after_the_cleanup_and_before_resting(self) -> None:
        text = (rac.ROOT / "hibernate_after_run.ps1").read_text(encoding="utf-8")
        call = text.index('"run_archive_compression.py")')
        self.assertIn("Invoke-Logged", text[text.rindex("\n", 0, call):call])
        self.assertGreater(call, text.index('"retention.py") "auto"'))
        self.assertLess(call, text.rindex("}\n& (Join-Path $projectRoot \"hibernate_if_idle.ps1\")"))


if __name__ == "__main__":
    unittest.main()
