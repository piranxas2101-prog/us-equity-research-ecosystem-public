"""Lessons move along allowed transitions with a recorded reason (new ones straight to shadow, owner 2026-12-07); shadow lessons are followed on our
own records by their tag, against the rest, with unknown tags left out."""
from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import json
import tempfile
import unittest
from unittest import mock

import agent_learning_control_plane as learning
import market_intel_db
import paper_learning as pl


def record(value: str, excess: float, day: int, week: str = "no") -> dict:
    return {"session_date": f"2026-10-{day:02d}", "outcome_pct": excess, "excess_pct": excess,
            "categories": {"results_losses": value, "results_this_week": week}}


class StatusTests(unittest.TestCase):
    def test_only_allowed_transitions_with_a_recorded_reason(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        conn = market_intel_db.connect(Path(folder.name) / "intel.db")
        self.addCleanup(conn.close)
        learning.init_schema(conn)
        lesson_id, _ = learning.upsert_lesson_candidate(
            conn, target_agent="giannis", task_id="earnings_journal", rubric_version="r",
            criterion_id="results:reaction:losses=widening:worse", support_count=10, proposal={"p": 1}, evidence={})
        # owner 2026-12-07: a new lesson goes straight to shadow, with the reason recorded
        status, evidence = conn.execute("SELECT status, evidence_json FROM agent_lesson_candidates").fetchone()
        self.assertEqual(status, "shadow")
        self.assertIn("owner 2026-12-07", evidence)
        learning.set_lesson_status(conn, lesson_id, "candidate", reason="owner: back to waiting")
        learning.set_lesson_status(conn, lesson_id, "shadow", reason="owner: period P1")
        with self.assertRaises(ValueError):
            learning.set_lesson_status(conn, lesson_id, "shadow", reason="again")
        with self.assertRaises(ValueError):
            learning.set_lesson_status(conn, lesson_id, "champion", reason="not a lesson status")
        # evidence keeps being added without a promotion
        learning.upsert_lesson_candidate(
            conn, target_agent="giannis", task_id="earnings_journal", rubric_version="r",
            criterion_id="results:reaction:losses=widening:worse", support_count=12, proposal={"p": 1}, evidence={})
        status, evidence = conn.execute("SELECT status, evidence_json FROM agent_lesson_candidates").fetchone()
        self.assertEqual(status, "shadow")
        self.assertIn("owner: period P1", evidence)  # the decision survives new evidence


class FollowTests(unittest.TestCase):
    def test_a_shadow_lesson_is_followed_on_the_records_that_carry_its_tag(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "intel.db"
            with closing(market_intel_db.connect(db)) as conn:
                learning.init_schema(conn)
                lesson_id, _ = learning.upsert_lesson_candidate(
                    conn, target_agent="position_monitor", task_id="earnings_journal", rubric_version="r",
                    criterion_id="results_hold:reaction:losses=widening:worse", support_count=1,
                    proposal={"proposed_change": "after widening losses, close"}, evidence={})
            records = ([record("widening", -1.0, 1 + i % 12) for i in range(40)]
                       + [record("narrowing", 1.0, 1 + i % 12, week="yes") for i in range(40)]
                       + [record("unknown", 5.0, 3)])
            got = pl.shadow_lessons(db, records)[0]
            cell = got["all_sessions"]
            self.assertEqual((got["tag"], cell["with_tag"]["known"], cell["rest"]["known"]), ("results_losses", 40, 40))
            self.assertEqual((cell["beat_spy_gap_points"], cell["agrees_with_lesson"]), (-100.0, True))
            self.assertEqual(got["results_week"]["with_tag"]["known"], 0)  # none of the widening ones reported that week
            self.assertEqual((got["verdict"], got["proposed_change"]), ("agrees", "after widening losses, close"))
            self.assertIsNotNone(got["shadow_since"])
            late = {**record("widening", 9.0, 4), "exit_reason": "late_close"}  # owner 2026-12-15: judged nowhere
            self.assertEqual(pl.shadow_lessons(db, records + [late])[0], got)
            self.assertEqual(pl.shadow_lessons(db, records[:3])[0]["verdict"], "collecting")
            self.assertEqual(pl.shadow_lessons(Path(folder) / "none.db", records), [])

    def test_press_release_and_runway_lessons_read_their_own_ledger_category(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "intel.db"
            with closing(market_intel_db.connect(db)) as conn:
                learning.init_schema(conn)
                for tag in ("pr_revenue_growth=>=25%", "runway_bucket=<1y"):
                    learning.upsert_lesson_candidate(
                        conn, target_agent="yankos", task_id="earnings_journal", rubric_version="r",
                        criterion_id=f"results_entry:drift5:{tag}:worse", support_count=1, proposal={}, evidence={})
            self.assertEqual({i["tag"]: i["value"] for i in pl.shadow_lessons(db, [])},
                             {"pr_revenue_growth": ">=25%", "results_runway": "<1y"})


class ShadowFollowTests(unittest.TestCase):
    """Owner 2026-11-05: every paper-trading lesson in shadow is judged only on the sessions after it entered."""

    def _db(self, folder: str, entered: str) -> Path:
        db = Path(folder) / "intel.db"
        with closing(market_intel_db.connect(db)) as conn:
            learning.init_schema(conn)
            for criterion in ("control_team:miltos", "control_team:koulis"):
                lesson_id, _ = learning.upsert_lesson_candidate(  # straight to shadow (owner 2026-12-07)
                    conn, target_agent=criterion.split(":")[1], task_id="paper_trading", rubric_version="r",
                    criterion_id=criterion, support_count=1, proposal={"proposed_change": criterion}, evidence={})
                evidence = json.loads(conn.execute("SELECT evidence_json FROM agent_lesson_candidates WHERE "
                                                   "lesson_id=?", (lesson_id,)).fetchone()[0])
                evidence["decisions"][-1]["at"] = entered + "T21:10:00+00:00"
                conn.execute("UPDATE agent_lesson_candidates SET evidence_json=? WHERE lesson_id=?",
                             (json.dumps(evidence), lesson_id))
            conn.commit()
        return db

    def test_collecting_until_enough_new_sessions_then_judged_out_of_sample(self):
        records = [{"session_date": f"2026-11-{d:02d}"} for d in range(1, 21)]
        seen = []

        def fake_evaluate(rows, **_):
            seen.append(sorted({r["session_date"] for r in rows}))
            return {"control_team": [{"check": "koulis", "verdict": "no clear difference", "other_minus_traded_pct": -0.1}]}

        with tempfile.TemporaryDirectory() as folder,                 mock.patch.object(pl, "evaluate", fake_evaluate),                 mock.patch.object(pl, "proposals", lambda _: [{"criterion_id": "control_team:miltos"}]):
            got = {f["criterion_id"]: f for f in pl.shadow_follow(self._db(folder, "2026-11-05"), records)}
            self.assertEqual(got["control_team:miltos"]["verdict"], "confirmed")
            self.assertEqual(got["control_team:koulis"]["verdict"], "not_confirmed")
            self.assertEqual(got["control_team:miltos"]["sessions_after"], 15)
            self.assertEqual(seen, [[f"2026-11-{d:02d}" for d in range(6, 21)]])  # the creating session is left out
            got = pl.shadow_follow(self._db(folder, "2026-11-15"), records)
            self.assertEqual({f["verdict"] for f in got}, {"collecting"})
            self.assertEqual(pl.shadow_follow(Path(folder) / "none.db", records), [])


class LessonSampleTests(unittest.TestCase):
    """Owner 2026-12-07: with every lesson in shadow, "did not come out again" must not mean "had no data"."""

    def rows(self, n: int, *, month: bool, value: str = "Energy") -> list[dict]:
        hold = {"result_pct": 1.0, "excess_pct": 1.0}
        holds = {"day": {"fixed": hold}, **({"month": {"fixed": hold, "thesis": hold}} if month else {})}
        return [{"session_date": f"2026-12-{8 + i % 12:02d}", "kind": "shadow_candidate", "agent": "yankos",
                 "playbook": "p", "direction": "long", "excess_pct": 1.0, "outcome_pct": 1.0,
                 "categories": {"sector": value}, "holds": holds} for i in range(n)]

    def test_a_month_hold_counts_only_once_it_matured(self):
        for criterion in ("holding_class:yankos:p:long:month:thesis", "thesis_exit:yankos:p:long:month"):
            self.assertEqual(pl.lesson_sample(criterion, self.rows(40, month=False)), {"records": 0, "sessions": 0})
            self.assertEqual(pl.lesson_sample(criterion, self.rows(40, month=True)), {"records": 40, "sessions": 12})

    def test_a_category_counts_its_smaller_side(self):
        rows = self.rows(40, month=True) + self.rows(7, month=True, value="Utilities")
        for criterion in ("holding_by_category:month:sector=Energy:avoid", "category:avoid:yankos:p:long:sector=Energy"):
            got = pl.lesson_sample(criterion, rows)
            self.assertEqual((got["records"], got["sessions"]), (7, 12))
        self.assertEqual(pl.lesson_sample("category:avoid:periklis:p:long:sector=Energy", rows)["records"], 0)

    def test_a_category_without_two_comparable_weeks_keeps_collecting(self):
        # code review 2026-12-07: a finding must repeat in two weeks with five records on each side; with fewer such
        # weeks it cannot come out again, so "not confirmed" would be false
        def row(day, value, won):
            return {"session_date": day, "agent": "yankos", "playbook": "p", "direction": "long", "holds": {},
                    "kind": "shadow_candidate", "excess_pct": 1.0 if won else -1.0, "categories": {"sector": value}}
        one_week = [row("2026-12-08", v, v == "Energy") for v in ("Energy", "Utilities") for _ in range(30)]
        thin = [row(f"2026-12-{d}", "Energy", True) for d in (14, 15, 16)]
        got = pl.lesson_sample("category:prefer:yankos:p:long:sector=Energy", one_week + thin)
        self.assertEqual((got["weeks"], got["same_direction"]), (1, True))
        self.assertIs(pl.lesson_sample("category:avoid:yankos:p:long:sector=Energy", one_week)["same_direction"], False)
        second = [row("2026-12-15", v, v == "Energy") for v in ("Energy", "Utilities") for _ in range(5)]
        self.assertEqual(pl.lesson_sample("category:prefer:yankos:p:long:sector=Energy", one_week + second)["weeks"], 2)

    def test_the_one_pass_category_count_equals_the_plain_one(self):
        import random
        rng = random.Random(4)
        items = [({"session_date": (date(2026, 11, 2) + timedelta(days=rng.randrange(40))).isoformat(),
                   "categories": rng.choice([None, {"a": rng.choice("xyz")}, {"a": "x", "b": rng.choice(["u", None])}])},
                  rng.random() < 0.5) for _ in range(600)]
        tally = pl.hs.CategoryTally(items)
        for tag, cells in tally.values.items():
            for value, cell in cells.items():
                inside = [(r, w) for r, w in items if tag in (r["categories"] or {}) and r["categories"][tag] == value]
                self.assertEqual((cell.n, cell.wins, cell.days),
                                 (len(inside), sum(w for _, w in inside), {r["session_date"] for r, _ in inside}))
                weeks: dict = {}
                for r, w in items:
                    side = 0 if any(r is x for x, _ in inside) else 1
                    weeks.setdefault(date.fromisoformat(r["session_date"]).isocalendar()[:2], ([], []))[side].append(w)
                self.assertEqual(sorted(tally.weeks(cell)), sorted(
                    (sum(a), len(a), sum(b), len(b)) for a, b in weeks.values() if len(a) >= 5 and len(b) >= 5))

    def test_every_family_keeps_a_lesson_that_still_leans_its_way(self):
        # owner 2026-12-07: "not clear yet" keeps collecting; only a lesson leaning the other way is "not confirmed"
        def evaluation(x):  # x > 0: every lesson below leans its own way
            cell = {"mean_excess_pct": x, "mean_beta_excess_pct": x}  # beta-adjusted too (owner 2026-12-10)
            zero = {"mean_excess_pct": 0.0, "mean_beta_excess_pct": 0.0}
            return {"strategies": {"yankos · p · long": {"mean_excess_pct": -x}},
                    "holding_shadow": {"strategies": {"yankos · p · long": {
                        "day · fixed": zero, "week · fixed": cell, "month · fixed": zero, "month · thesis": cell}}},
                    "control_team": [{"check": "miltos", "other_minus_traded_pct": x}],
                    "swing_hold_review": [{"agent": "yankos", "playbook": "p", "vs_same_day": {"mean_gap_pct": -x},
                                           "vs_longer": {"mean_gap_pct": x}}]}
        for criterion in ("live_strategy_underperforms:yankos:p:long", "holding_class:yankos:p:long:week:fixed",
                          "thesis_exit:yankos:p:long:month", "control_team:miltos",
                          "swing_hold_review:yankos:p:long:close_same_day", "swing_hold_review:yankos:p:long:hold_longer"):
            self.assertIs(pl.points_same_way(criterion, {}, evaluation(0.1)), True, criterion)
            self.assertIs(pl.points_same_way(criterion, {}, evaluation(-0.1)), False, criterion)
            self.assertIsNone(pl.points_same_way(criterion, {}, {}), criterion)  # no figure: unknown
        self.assertIs(pl.points_same_way("category:avoid:yankos:p:long:a=b", {"same_direction": True}, {}), True)

    def test_the_follow_says_same_direction_or_not_confirmed(self):
        def days(n):  # n sessions after 2026-11-05
            return [{"session_date": (date(2026, 11, 5) + timedelta(days=i)).isoformat(), "kind": "trade"} for i in range(n + 1)]
        limit = pl.SAME_DIRECTION_MAX_DAYS
        self.assertEqual(limit, 30)  # owner 2026-12-07: with a limit in time
        for gap, n, verdict, why in (
                (0.1, 15, "same_direction", None), (-0.1, 15, "not_confirmed", "other_way"), (None, 15, "collecting", None),
                (0.1, limit - 1, "same_direction", None), (0.1, limit, "not_confirmed", "time_limit"),
                # owner 2026-12-10: an unknown lean (e.g. no beta) counts for the limit too, then he is asked
                (None, limit - 1, "collecting", None), (None, limit, "not_confirmed", "time_limit")):
            records = days(n)
            found = {"control_team": [{"check": "miltos", "verdict": "no clear difference", "other_minus_traded_pct": gap}]}
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(pl, "evaluate", return_value=found), \
                    mock.patch.object(pl, "proposals", lambda _: []):
                db = Path(folder) / "intel.db"
                with closing(market_intel_db.connect(db)) as conn:
                    learning.init_schema(conn)
                    learning.upsert_lesson_candidate(conn, target_agent="miltos", task_id="paper_trading", rubric_version="r",
                                                     criterion_id="control_team:miltos", support_count=1, proposal={},
                                                     evidence={})
                with mock.patch.object(pl, "_shadow_since", lambda _: "2026-11-05"):
                    (item,) = pl.shadow_follow(db, records)
            self.assertEqual((item["verdict"], item["not_confirmed_why"], item["sessions_after"]), (verdict, why, n))
            self.assertEqual(item.get("lean_unknown"), gap is None and verdict == "not_confirmed")

    def test_a_lesson_with_its_own_test_is_never_judged_here(self):
        for criterion in ("held_position_class_stop", "hold_compare:yankos:p:long:week_vs_month",
                          "reentry_after_stop:class:gated:stop:5"):
            self.assertIsNone(pl.lesson_sample(criterion, self.rows(40, month=True)))

    def test_follow_keeps_collecting_without_a_sample(self):
        criteria = ["holding_class:yankos:p:long:month:thesis", "held_position_class_stop",
                    "category:avoid:yankos:p:long:sector=Energy", "swing_hold_review:yankos:p:long:close_same_day"]
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "intel.db"
            with closing(market_intel_db.connect(db)) as conn:
                learning.init_schema(conn)
                for criterion in criteria:
                    learning.upsert_lesson_candidate(conn, target_agent="yankos", task_id="paper_trading",
                                                     rubric_version="r", criterion_id=criterion, support_count=1,
                                                     proposal={}, evidence={})
                for lesson_id, evidence in conn.execute("SELECT lesson_id, evidence_json FROM agent_lesson_candidates"
                                                        ).fetchall():
                    conn.execute("UPDATE agent_lesson_candidates SET evidence_json=? WHERE lesson_id=?", (
                        json.dumps({"decisions": [{**json.loads(evidence)["decisions"][0], "at": "2026-12-07T10:00"}]}),
                        lesson_id))
                conn.commit()
            rows = self.rows(40, month=False) + self.rows(40, month=False, value="Utilities")
            with mock.patch.object(pl, "evaluate", lambda *_, **__: {}), mock.patch.object(pl, "proposals", lambda _: []):
                got = {f["criterion_id"]: f["verdict"] for f in pl.shadow_follow(db, rows)}
        self.assertEqual([got[c] for c in criteria], ["collecting", "own_test", "not_confirmed", "collecting"])


if __name__ == "__main__":
    unittest.main()
