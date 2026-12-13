"""Code review 2026-12-13 (M1): the coder's changed-file list kept every letter of the first path.

_git() stripped the porcelain output, so " M flip_shadow.py" lost its leading space and line[3:] gave "lip_shadow.py";
two attempts were rejected as forbidden for it.
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest

import jarvis_coder as jc


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


class ChangedFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "t@example.invalid")
        git(self.root, "config", "user.name", "t")
        (self.root / "flip_shadow.py").write_text("x = 1\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "base")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_modified_file_sorting_first_keeps_its_first_letter(self):
        (self.root / "flip_shadow.py").write_text("x = 2\n", encoding="utf-8")
        (self.root / "new.py").write_text("y = 1\n", encoding="utf-8")
        self.assertEqual(jc._changed(self.root), ["flip_shadow.py", "new.py"])

    def test_only_a_modified_file(self):
        (self.root / "flip_shadow.py").write_text("x = 2\n", encoding="utf-8")
        self.assertEqual(jc._changed(self.root), ["flip_shadow.py"])

    def test_new_file_in_a_folder_and_a_space_in_the_name(self):
        (self.root / "tests").mkdir()
        (self.root / "tests" / "test a.py").write_text("", encoding="utf-8")
        (self.root / "flip_shadow.py").write_text("x = 2\n", encoding="utf-8")
        self.assertEqual(jc._changed(self.root), ["flip_shadow.py", "tests/test a.py"])


class ForbiddenLearningFilesTests(unittest.TestCase):
    """Code review 2026-12-13 (M5): the files that move lessons, gates or the debate are never the pilot's to write
    (spec anti-goal: promotion gates, even inside a branch)."""

    def test_learning_and_gate_files_are_forbidden(self):
        for path in ("agent_learning_control_plane.py", "trader_advice.py", "paper_learning.py", "jarvis_learning.py",
                     "debate_shadow.py", "jarvis_chat.py", "control_center.py"):
            self.assertTrue(jc.forbidden(path, set()), path)


if __name__ == "__main__":
    unittest.main()
