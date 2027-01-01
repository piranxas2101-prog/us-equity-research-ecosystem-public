"""The Control Center's shadow page: it repeats each measurement's own verdict, unknown stays unknown."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import control_center as cc
import shadow_board

ROOT = Path(__file__).resolve().parent.parent


class ShadowBoardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, relative: str, payload) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")

    def checks(self, *checks: dict) -> None:
        self.write("jarvis_checks.json", {"checks": list(checks)})

    def one(self, **check) -> dict:
        self.checks({"output": "out.json", "verdict_path": "verdict", **check})
        return shadow_board.read(self.root)["experiments"][0]

    def test_nothing_written_yet_is_unknown_not_empty(self):
        board = shadow_board.read(self.root)
        self.assertEqual(board["experiments"], [])
        self.assertIsNone(board["strategies"])
        self.assertIsNone(board["lessons"])

    def test_missing_or_broken_file_is_unknown(self):
        row = self.one(id="giannis_v2_shadow")
        self.assertEqual((row["outcome"], row["readable"], row["have"], row["now"]), ("unknown", False, None, None))
        self.write("out.json", "{broken")
        self.assertFalse(self.one(id="giannis_v2_shadow")["readable"])

    def test_sample_and_numbers_come_from_the_file(self):
        self.write("out.json", {"verdict": "collecting", "sessions": 8, "judge_at": 40, "deadline": "2027-04-30",
                                "v2_spread_mean": -1.135, "live_spread_mean": -0.554})
        row = self.one(id="giannis_v2_shadow")
        self.assertEqual((row["outcome"], row["have"], row["need"], row["deadline"]), ("collecting", 8, 40, "2027-04-30"))
        self.assertIn("-0,55", row["now"])

    def test_a_missing_value_is_never_a_zero(self):
        self.write("out.json", {"verdict": "collecting", "v2_spread_mean": 1.0, "live_spread_mean": None})
        row = self.one(id="giannis_v2_shadow")
        self.assertIsNone(row["now"])
        self.assertIsNone(row["have"])
        self.assertEqual(shadow_board.points(None), "άγνωστο")

    def test_every_known_reader_survives_an_empty_file(self):
        self.write("out.json", {})
        for cid in shadow_board.EXPERIMENTS:
            with self.subTest(cid):
                row = self.one(id=cid)
                self.assertIsNone(row["now"])
                self.assertIsNone(row["have"])
                self.assertEqual(row["outcome"], "unknown")

    def test_overextension_shows_no_result_before_its_final_reading(self):
        self.write("out.json", {"verdict": "collecting", "counts": {"sessions": 3}, "rules": {"sessions": 100},
                                "judged": {"mean": 9.9}})
        row = self.one(id="overextension_return_test")
        self.assertEqual((row["now"], row["have"], row["need"]), (None, 3, 100))

    def test_unlisted_shadow_is_shown_and_a_reminder_is_not(self):
        self.checks({"id": "new_shadow", "title": "Κάτι νέο", "output": "out.json"}, {"id": "reminder", "output": None})
        self.write("out.json", {"verdict": "something else"})
        rows = shadow_board.read(self.root)["experiments"]
        self.assertEqual([(r["name"], r["outcome"]) for r in rows], [("Κάτι νέο", "unknown")])

    def test_every_verdict_the_registry_can_raise_has_an_outcome(self):
        for check in json.loads((ROOT / "jarvis_checks.json").read_text(encoding="utf-8"))["checks"]:
            if check["id"] in shadow_board.NOT_EXPERIMENTS or not check.get("output"):
                continue
            with self.subTest(check["id"]):
                self.assertIn(check["id"], shadow_board.EXPERIMENTS)
                for verdict in (check.get("ready_values") or []) + (check.get("waiting_values") or []):
                    self.assertNotEqual(shadow_board._outcome(verdict), "unknown", verdict)

    def test_period_experiments_strategies_and_lessons(self):
        self.write(str(shadow_board.PERIOD), {"period": {"id": "P1"}, "min_sessions": 15, "experiments": [
            {"id": "E5", "title": "Πέμπτο", "verdict": "passed", "lean": "worse", "sessions": 18,
             "mean_daily_difference_pct": -1.6}]})
        self.write("scanner_config.json", {"paper_session": {"shadow_only_strategies": ["gap_fade:long", "never_seen:short"]}})
        cell = {"known": 150, "days": 25, "mean_excess_pct": 1.2, "beat_spy_pct": 55.3, "status": "judged"}
        self.write(str(shadow_board.EVALUATION), {
            "holding_shadow": {"strategies": {"yankos · gap_fade · long": {"week · fixed": cell}}},
            "shadow_follow": [{"target_agent": "yankos", "verdict": v} for v in ("confirmed", "own_test", "collecting")]})
        board = shadow_board.read(self.root, {"P1:E5": "later"})
        self.assertEqual([(r["id"], r["outcome"], r["answer"]) for r in board["experiments"]], [("P1:E5", "better", "later")])
        seen, unseen = board["strategies"]
        self.assertEqual((seen["agent"], seen["known"], seen["enough"]), ("yankos", 150, True))
        self.assertEqual((unseen["agent"], unseen["known"], unseen["mean_excess_pct"], unseen["enough"]), (None,) * 4)
        self.assertEqual(board["lessons"], [{"agent": "yankos", "total": 3, "confirmed": 1, "same_direction": 0,
                                             "not_confirmed": 0, "collecting": 2}])

    def test_the_view_reads_the_owners_answers_and_writes_nothing(self):
        self.checks({"id": "debate_shadow_s12", "output": "out.json"})
        self.write("out.json", {"verdict": "veto_would_help"})
        db = self.root / "data" / "jarvis" / "proposals.sqlite3"
        db.parent.mkdir(parents=True)
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE proposals (proposal_id TEXT, source TEXT, source_key TEXT, state TEXT, first_seen TEXT)")
        conn.execute("INSERT INTO proposals VALUES ('1','check','debate_shadow_s12','later','2026-12-30')")
        conn.commit()
        conn.close()
        before = sorted(p.name for p in self.root.rglob("*"))
        row = cc.Views(self.root, ollama_probe=lambda: False).shadow()["experiments"][0]
        self.assertEqual((row["outcome"], row["answer"]), ("better", "later"))
        self.assertEqual(sorted(p.name for p in self.root.rglob("*")), before)


if __name__ == "__main__":
    unittest.main()
