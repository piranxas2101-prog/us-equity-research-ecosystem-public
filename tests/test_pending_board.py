"""Pending board: each desk's list of open items, shown by the Control Center (read-only there)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import control_center as cc
import pending_board as pb

SESSION = "local_595a3936-9fc5-43fb-b5cb-5aaca8e8e279"


class PendingBoardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, desk: str = "babis", items: list | None = None, **extra) -> Path:
        return pb.write(self.root, desk, {"items": items if items is not None else [{"kind": "yes", "title": "Ερώτηση;"}],
                                          **extra})

    def desk(self, board: dict, key: str) -> dict:
        return next(d for d in board["desks"] if d["key"] == key)

    def test_a_desk_without_a_list_is_unknown_not_empty(self):
        self.write("runs", [])
        board = pb.read(self.root)
        self.assertEqual(self.desk(board, "babis")["state"], "missing")
        self.assertEqual(self.desk(board, "runs")["state"], "ok")
        self.assertEqual(board["waiting"], 0)

    def test_writing_replaces_only_that_desk_and_counts_what_waits(self):
        self.write("babis", [{"kind": "yes", "title": "α"}, {"kind": "open", "title": "β"}])
        self.write("runs", [{"kind": "yes", "title": "γ", "note": "σημείωση"}], session=SESSION)
        self.write("babis", [{"kind": "doing", "title": "α"}])
        board = pb.read(self.root)
        self.assertEqual(board["waiting"], 1)
        self.assertEqual([i["title"] for i in self.desk(board, "babis")["items"]], ["α"])
        self.assertEqual(self.desk(board, "runs")["session"], SESSION)
        self.assertTrue(self.desk(board, "runs")["updated_at"])

    def test_a_bad_list_is_refused_and_the_old_one_stays(self):
        self.write("babis")
        bad = ([{"kind": "maybe", "title": "x"}], [{"kind": "yes", "title": " "}], [{"kind": "yes"}], ["x"],
               [{"kind": "date", "title": "x"}], [{"kind": "date", "title": "x", "when": "αύριο", "day": "29/12"}],
               [{"kind": "yes", "title": "x", "extra": 1}], [{"kind": "yes", "title": "x" * 301}])
        for items in bad:
            with self.subTest(items=items), self.assertRaises(ValueError):
                self.write("babis", items)
        with self.assertRaises(ValueError):
            self.write("../babis")
        with self.assertRaises(ValueError):
            self.write("babis", session="javascript:alert(1)")
        self.assertEqual(self.desk(pb.read(self.root), "babis")["items"][0]["title"], "Ερώτηση;")

    def test_a_damaged_file_is_reported_and_does_not_hide_the_others(self):
        self.write("runs")
        self.write("babis").write_text("{broken", encoding="utf-8")
        board = pb.read(self.root)
        self.assertEqual(self.desk(board, "babis")["state"], "unreadable")
        self.assertEqual(board["waiting"], 1)

    def test_the_main_checkout_is_found_from_a_worktree(self):
        main, tree = self.root / "main", self.root / "tree"
        (main / ".git" / "worktrees" / "tree").mkdir(parents=True)
        tree.mkdir()
        (tree / ".git").write_text(f"gitdir: {(main / '.git' / 'worktrees' / 'tree').as_posix()}\n", encoding="utf-8")
        self.assertEqual(pb.main_checkout(tree), main)
        self.assertEqual(pb.main_checkout(main), main)

    def test_the_command_reads_a_file_and_refuses_a_bad_one(self):
        source = self.root / "list.json"
        source.write_text(json.dumps({"items": [{"kind": "yes", "title": "α"}]}), encoding="utf-8")
        self.assertEqual(pb.main(["--root", str(self.root), "write", "babis", str(source)]), 0)
        source.write_text(json.dumps({"items": [{"kind": "no"}]}), encoding="utf-8")
        self.assertEqual(pb.main(["--root", str(self.root), "write", "babis", str(source)]), 2)
        self.assertEqual(pb.read(self.root)["waiting"], 1)

    def test_the_control_center_shows_the_board_and_its_count(self):
        self.write("babis")
        views = cc.Views(self.root)
        self.assertEqual(views.pending()["waiting"], 1)
        self.assertEqual(views.health()["pending_waiting"], 1)
        self.assertIn("#/pending", [i["href"] for i in views.today()["waits"]["items"]])  # on the home page's line since 2027-01-01


if __name__ == "__main__":
    unittest.main()
