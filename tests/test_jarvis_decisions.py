"""Owner 2026-11-18: the owner's approvals go through Jarvis. A "yes" on a proposal with a lesson action is carried
out once on the next pass, along the allowed transitions only; nothing without a yes; code changes carry no action."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import agent_learning_control_plane as learning
import jarvis
import jarvis_decisions as jd
import jarvis_state
import market_intel_db
from jarvis_report import SECTIONS, render

EXP = {"id": "E2", "title": "avoid mega", "lesson_ids": ["L2"], "final": True, "sessions": 18,
       "mean_daily_difference_pct": -1.0, "p_holm": 0.2}


class DecisionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.intel = self.root / "data" / "market_intel.db"
        self.intel.parent.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, rel: str, payload: dict) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")

    def lesson(self, criterion: str, *, shadow: bool = True) -> str:
        with closing(market_intel_db.connect(self.intel)) as conn:
            learning.init_schema(conn)
            lesson_id, _ = learning.upsert_lesson_candidate(
                conn, target_agent="koulis", task_id="paper_trading", rubric_version="r", criterion_id=criterion,
                support_count=1, proposal={"proposed_change": criterion}, evidence={})
            if not shadow:  # a new lesson starts in shadow (owner 2026-12-07); back to waiting is a decision
                learning.set_lesson_status(conn, lesson_id, "candidate", reason="owner")
        return lesson_id

    def status(self, lesson_id: str) -> str:
        with closing(sqlite3.connect(self.intel)) as conn:
            return conn.execute("SELECT status FROM agent_lesson_candidates WHERE lesson_id=?",
                                (lesson_id,)).fetchone()[0]

    def propose(self, proposal: jarvis_state.Proposal, decision: str | None) -> str:
        with closing(jarvis_state.connect(self.root / "data" / "jarvis" / "proposals.sqlite3")) as conn:
            pid, _ = jarvis_state.upsert_proposal(conn, proposal, session_date="2026-12-29")
            if decision:
                jarvis_state.decide(conn, pid, decision, note="", session_date="2026-12-29")
        return pid

    def test_period_proposals_only_for_judged_experiments_and_failed_carries_the_action(self) -> None:
        self.write(str(jd.PERIOD_OUTPUT), {"period": {"id": "P1"}, "verdict": "collecting", "experiments": [
            {**EXP, "verdict": "failed"}, {**EXP, "id": "E4", "verdict": "passed", "lesson_ids": ["L4"]},
            {**EXP, "id": "E5", "verdict": "insufficient_sample"}, {**EXP, "id": "E1a", "verdict": "collecting",
                                                                    "final": False}]})
        got = {p.source_key: p for p in jd.period_proposals(self.root)}
        self.assertEqual(sorted(got), ["P1:E2", "P1:E4", "P1:E5"])
        self.assertEqual(got["P1:E2"].evidence["action"], {"kind": "lesson_status", "lesson_ids": ["L2"],
                                                           "to": "rejected"})
        self.assertNotIn("action", got["P1:E4"].evidence)  # making it live is code: with Claude
        self.assertNotIn("action", got["P1:E5"].evidence)
        self.write(str(jd.PERIOD_OUTPUT), {"baseline": True, "experiments": [{**EXP, "verdict": "failed"}]})
        self.assertEqual(jd.period_proposals(self.root), [])

    def test_a_judged_period_proposes_open_lessons_outside_it_confirmed_first(self) -> None:
        waiting = self.lesson("category:prefer:yankos:x:long:market_cap=mid", shadow=False)
        confirmed, failed, judged = self.lesson("confirmed"), self.lesson("failed"), self.lesson("in_p1")
        with closing(sqlite3.connect(self.intel)) as conn:
            conn.execute("UPDATE agent_lesson_candidates SET created_at='2026-11-02' WHERE lesson_id=?", (waiting,))
            conn.commit()
        self.write("output/paper_learning/evaluation_latest.json", {"shadow_follow": [
            {"lesson_id": confirmed, "verdict": "confirmed"}, {"lesson_id": failed, "verdict": "not_confirmed"}]})
        self.write(str(jd.PERIOD_OUTPUT), {"period": {"id": "P1"}, "verdict": "judged", "experiments": [
            {"id": "E9", "lesson_ids": [judged], "verdict": "collecting", "final": False}]})
        got = jd.period_proposals(self.root)
        self.assertEqual([(p.source, p.source_key) for p in got],
                         [("next_period", f"P1:{confirmed}"), ("next_period", f"P1:{waiting}")])
        self.assertTrue(all("action" not in p.evidence for p in got))  # the pre-registration is written with Claude

    def test_a_yes_is_carried_out_once_and_nothing_without_it(self) -> None:
        yes, no, later = self.lesson("a"), self.lesson("b"), self.lesson("c")
        for lesson_id, decision in ((yes, "yes"), (no, "no"), (later, "later")):
            self.propose(jarvis_state.Proposal(source="period_experiment", source_key=lesson_id, title=f"t {lesson_id}",
                                               evidence={"verdict": "failed",
                                                         "action": jd.lesson_action([lesson_id], "rejected")}),
                         decision)
        self.propose(jarvis_state.Proposal(source="check", source_key="x", title="no action", evidence={}), "yes")
        done = jd.apply_approved(self.root)
        self.assertEqual([(d["result"], d["lessons"][0]["lesson_id"]) for d in done], [("applied", yes)])
        self.assertEqual([self.status(i) for i in (yes, no, later)], ["rejected", "shadow", "shadow"])
        self.assertEqual(jd.apply_approved(self.root), [])  # once only
        with closing(sqlite3.connect(self.intel)) as conn:
            decisions = json.loads(conn.execute("SELECT evidence_json FROM agent_lesson_candidates WHERE lesson_id=?",
                                                (yes,)).fetchone()[0])["decisions"]
        self.assertTrue(decisions[-1]["reason"].startswith("owner via Jarvis (2026-12-29)"))

    def test_a_transition_the_store_refuses_is_recorded_not_forced(self) -> None:
        waiting = self.lesson("w", shadow=False)
        self.propose(jarvis_state.Proposal(source="period_experiment", source_key="w", title="accept?",
                                           evidence={"action": jd.lesson_action([waiting], "accepted")}), "yes")
        (item,) = jd.apply_approved(self.root)
        self.assertEqual((item["result"], item["lessons"][0]["result"]), ("refused", "refused"))
        self.assertEqual(self.status(waiting), "candidate")
        md, data = render({"day": "2026-12-29", "sections": {"applied": {"items": [item]}}})
        self.assertIn(SECTIONS[8], md)
        self.assertIn("δεν εφαρμόστηκε: accept?", md)
        self.assertEqual(data["problems"], 1)

    def test_a_yes_never_carries_out_a_target_other_than_rejected_or_archived(self) -> None:
        # code review 2026-12-13 (X2): accepting a lesson is done with Claude, with tests (CLAUDE.md)
        shadow = self.lesson("s")
        self.propose(jarvis_state.Proposal(source="period_experiment", source_key="s", title="accept?",
                                           evidence={"action": jd.lesson_action([shadow], "accepted")}), "yes")
        (item,) = jd.apply_approved(self.root)
        self.assertEqual((item["result"], item["lessons"][0]["result"]), ("refused", "refused"))
        self.assertIn("με το Claude", item["lessons"][0]["why"])
        self.assertEqual(self.status(shadow), "shadow")
        self.assertEqual(jd.apply_approved(self.root), [])  # recorded once

    def test_no_store_means_nothing_to_apply(self) -> None:
        self.assertEqual(jd.apply_approved(self.root), [])

    def test_lessons_judged_by_the_period_are_not_proposed_by_the_older_follow(self) -> None:
        self.write("period_experiments.json", {"experiments": [{"id": "E2", "lesson_ids": ["in_period"]}]})
        self.write("output/paper_learning/evaluation_latest.json", {"shadow_follow": [
            {"lesson_id": "in_period", "verdict": "not_confirmed"},
            {"lesson_id": "other", "verdict": "not_confirmed", "proposed_change": "x"},
            {"lesson_id": "good", "verdict": "confirmed", "proposed_change": "y"}]})
        got = {p.source_key: p for p in jarvis.paper_learning_proposals(self.root)}
        self.assertEqual(sorted(got), ["good", "other"])
        self.assertEqual(got["other"].evidence["action"]["to"], "archived")
        self.assertNotIn("action", got["good"].evidence)

    def follow(self, ids: list[str], verdict: str = "not_confirmed") -> list[jarvis_state.Proposal]:
        self.write("output/paper_learning/evaluation_latest.json", {"shadow_follow": [
            {"lesson_id": i, "verdict": verdict, "proposed_change": f"text {i}"} for i in ids]})
        return jarvis.paper_learning_proposals(self.root)

    def test_many_lessons_with_one_verdict_are_one_question(self) -> None:
        # owner 2026-12-07: every new lesson is in shadow, so dozens reach a verdict together
        ids = [self.lesson(f"c{i}") for i in range(7)]
        self.assertEqual(len(self.follow(ids[:5])), 5)
        (group,) = self.follow(ids)
        self.assertEqual((group.source, group.evidence["lessons"]), (jarvis.LESSON_GROUP_SOURCE, 7))
        self.assertEqual(group.evidence["action"], jd.lesson_action(ids, "archived"))
        (good,) = self.follow(ids, "confirmed")
        self.assertNotIn("action", good.evidence)
        self.follow(ids)
        self.propose(group, "yes")
        (done,) = jd.apply_approved(self.root)
        self.assertEqual((done["result"], {self.status(i) for i in ids}), ("applied", {"archived"}))
        md, _ = render({"day": "2026-12-29", "sections": {"applied": {"items": [done]}, "proposals": {"open": [
            {"title": group.title, "change": group.change, "source": group.source, "evidence": group.evidence}]}}})
        self.assertIn("7 από 7 διδάγματα → archived", md)
        self.assertIn("(+2, όλα στη σελίδα Jarvis)", md)
        self.assertNotIn("lesson_ids", md)

    def test_a_group_the_owner_answered_is_not_asked_again(self) -> None:
        ids = [f"L{i}" for i in range(7)]
        self.propose(self.follow(ids)[0], "no")
        self.assertEqual(self.follow(ids), [])
        self.assertEqual([p.source_key for p in self.follow([*ids, "new"])], ["new"])  # only what he has not seen

    def test_a_postponed_group_stays_while_its_verdicts_stand(self) -> None:
        ids = [f"L{i}" for i in range(7)]
        (group,) = self.follow(ids)
        self.propose(group, "later")
        self.assertEqual([p.source_key for p in self.follow([*ids, "new"])], [group.source_key, "new"])
        (again,) = self.follow(ids[:6])  # one verdict left: the same question keeps waiting with the other six
        self.assertEqual((again.source_key, again.evidence["lessons"]), (group.source_key, 6))
        self.assertEqual(again.evidence["action"], jd.lesson_action(ids[:6], "archived"))
        with closing(jarvis_state.connect(self.root / "data" / "jarvis" / "proposals.sqlite3")) as conn:
            jarvis_state.upsert_proposal(conn, again, session_date="2026-12-30")
            (row,) = jarvis_state.all_proposals(conn)
        self.assertEqual((row["state"], len(row["evidence"]["lesson_ids"])), ("later", 6))
        self.assertEqual(self.follow([]), [])  # none stands: withdrawn

    def test_a_lesson_still_leaning_its_way_is_never_proposed_for_archiving(self) -> None:
        # owner 2026-12-07: it goes on collecting in shadow
        ids = [self.lesson(f"c{i}") for i in range(7)]
        self.assertEqual(self.follow(ids, "same_direction"), [])
        (group,) = self.follow(ids)
        self.propose(group, "yes")
        self.follow(ids, "same_direction")  # leaning its way again before the yes is carried out: it stays
        (done,) = jd.apply_approved(self.root)
        self.assertEqual((done["result"], {self.status(i) for i in ids}), ("refused", {"shadow"}))

    def test_a_lesson_whose_lean_stayed_unknown_says_so_at_the_limit(self) -> None:
        # owner 2026-12-10: an unknown lean (e.g. no beta) counts for the 30 sessions; the card says it stayed unknown
        self.write("output/paper_learning/evaluation_latest.json", {"shadow_follow": [
            {"lesson_id": "U", "verdict": "not_confirmed", "proposed_change": "u", "not_confirmed_why": "time_limit",
             "lean_unknown": True},
            {"lesson_id": "K", "verdict": "not_confirmed", "proposed_change": "k", "not_confirmed_why": "time_limit",
             "lean_unknown": False}]})
        got = {p.source_key: p for p in jarvis.paper_learning_proposals(self.root)}
        self.assertIn("η κλίση του έμεινε άγνωστη", got["U"].change)
        self.assertNotIn("άγνωστη", got["K"].change)
        self.assertTrue(got["U"].evidence["lean_unknown"])
        self.write("output/paper_learning/evaluation_latest.json", {"shadow_follow": [
            {"lesson_id": f"L{i}", "verdict": "not_confirmed", "proposed_change": f"t{i}",
             "not_confirmed_why": "time_limit", "lean_unknown": i == 0} for i in range(7)]})
        (group,) = jarvis.paper_learning_proposals(self.root)
        self.assertEqual(sum("άγνωστη κλίση" in t for t in group.evidence["texts"]), 1)

    def test_the_card_says_who_turned_and_who_ran_out_of_time(self) -> None:
        def card(limit):
            self.write("output/paper_learning/evaluation_latest.json", {"shadow_follow": [
                {"lesson_id": f"L{i}", "verdict": "not_confirmed", "proposed_change": f"text {i}",
                 "not_confirmed_why": "time_limit" if i < limit else "other_way"} for i in range(7)]})
            return jarvis.paper_learning_proposals(self.root)[0]
        mixed = card(2)
        self.assertTrue(mixed.change.startswith("5 δεν δείχνουν πια προς την κατεύθυνσή τους και 2 έφτασαν στο όριο χρόνου"))
        self.assertEqual(sum("όριο χρόνου" in t for t in mixed.evidence["texts"]), 2)
        self.assertNotIn("όριο χρόνου", card(0).change)
        self.assertNotIn("δεν δείχνουν πια", card(7).change)

    def test_a_yes_skips_a_lesson_whose_verdict_changed_since(self) -> None:
        # code review 2026-12-07: an evaluation may run between the page and the pass that carries the yes out
        ids = [self.lesson(f"c{i}") for i in range(7)]
        (group,) = self.follow(ids)
        self.propose(group, "yes")
        moved, rest = ids[0], ids[1:]
        self.write("output/paper_learning/evaluation_latest.json", {"shadow_follow": [
            {"lesson_id": i, "verdict": "confirmed" if i == moved else "not_confirmed", "proposed_change": "x"} for i in ids]})
        (done,) = jd.apply_approved(self.root)
        self.assertEqual((done["result"], self.status(moved), {self.status(i) for i in rest}),
                         ("partly", "shadow", {"archived"}))
        md, _ = render({"day": "2026-12-29", "sections": {"applied": {"items": [done]}}})
        self.assertIn("εφαρμόστηκε εν μέρει", md)
        self.assertEqual(jd.apply_approved(self.root), [])  # once
        self.assertEqual([p.source_key for p in self.follow([moved])], [moved])  # it may be asked again

    def test_a_single_yes_whose_verdict_changed_is_withdrawn_and_can_be_answered_again(self) -> None:
        lesson = self.lesson("c")
        self.propose(self.follow([lesson])[0], "yes")
        self.follow([lesson], "collecting")
        (done,) = jd.apply_approved(self.root)
        self.assertEqual((done["result"], self.status(lesson)), ("refused", "shadow"))
        self.assertEqual(jd.apply_approved(self.root), [])
        self.propose(self.follow([lesson])[0], "yes")
        (done,) = jd.apply_approved(self.root)
        self.assertEqual((done["result"], self.status(lesson)), ("applied", "archived"))

    def two_periods(self, *, p1_lessons=("L",), p2_lessons=("L",)) -> None:
        """P1 with E1b, and P2 pre-registered beside it (owner 2026-12-10), as in period_experiments.json."""
        self.write("period_experiments.json", {
            "period": {"id": "P1"}, "experiments": [{"id": "E1b", "lesson_ids": list(p1_lessons)}],
            "next_periods": [{"period": {"id": "P2"}, "experiments": [
                {"id": "P2-A2", "lesson_ids": list(p2_lessons), "repeats": "E1b"}]}]})

    def test_a_p1_verdict_on_a_lesson_p2_measures_again_changes_no_status(self) -> None:
        # code review 2026-12-10: E1b and P2-A2 hold the same lesson; a yes on 2026-12-29 must not reject it in P2
        self.two_periods()
        for verdict in ("failed", "passed", "insufficient_sample"):
            self.write(str(jd.PERIOD_OUTPUT), {"period": {"id": "P1"}, "verdict": "judged", "experiments": [
                {**EXP, "id": "E1b", "lesson_ids": ["L"], "verdict": verdict}]})
            (got,) = [p for p in jd.period_proposals(self.root) if p.source == "period_experiment"]
            self.assertNotIn("action", got.evidence, verdict)
            self.assertEqual(got.evidence["remeasured_in"], ["P2"], verdict)
            self.assertIn("P2", got.change, verdict)

    def test_a_p1_failure_still_rejects_the_lessons_no_later_period_holds(self) -> None:
        self.two_periods(p1_lessons=("L", "M"))
        self.write(str(jd.PERIOD_OUTPUT), {"period": {"id": "P1"}, "verdict": "collecting", "experiments": [
            {**EXP, "id": "E1b", "lesson_ids": ["L", "M"], "verdict": "failed"}]})
        (got,) = jd.period_proposals(self.root)
        self.assertEqual(got.evidence["action"], jd.lesson_action(["M"], "rejected"))
        self.assertEqual(got.evidence["remeasured_in"], ["P2"])

    def test_an_experiment_without_a_lesson_proposes_and_changes_no_status(self) -> None:
        # P2-C measures Miltos's confirmation, not a stored lesson (owner 2026-12-14)
        result = {"period": {"id": "P2"}, "experiments": [
            {"id": "P2-C", "title": "t", "final": True, "verdict": verdict, "lesson_ids": []} for verdict in
            ("passed", "failed", "insufficient_sample")]}
        with tempfile.TemporaryDirectory() as tmp:
            got = jd._experiment_proposals(Path(tmp), Path("x.json"), result)
        self.assertEqual(len(got), 3)
        self.assertTrue(all(p.change and "action" not in p.evidence for p in got))

    def test_the_next_periods_verdicts_reach_jarvis(self) -> None:
        # code review 2026-12-10: P2 writes period_experiments_P2_latest.json; Jarvis read only P1's file
        self.two_periods(p2_lessons=("N",))
        p2 = jd.PERIOD_OUTPUT.with_name("period_experiments_P2_latest.json")
        self.write(str(p2), {"period": {"id": "P2"}, "verdict": "judged", "experiments": [
            {**EXP, "id": "P2-A2", "lesson_ids": ["N"], "verdict": "failed"}]})
        got = {p.source_key: p for p in jd.period_proposals(self.root) if p.source == "period_experiment"}
        self.assertEqual(sorted(got), ["P2:P2-A2"])
        self.assertEqual(got["P2:P2-A2"].evidence["action"], jd.lesson_action(["N"], "rejected"))
        self.assertEqual(got["P2:P2-A2"].evidence["file"], str(p2).replace("\\", "/"))
        self.assertIn(("next_period", None, set()), jarvis._withdrawals(self.root, {}, []))

    def test_after_p1_the_next_period_places_go_past_the_pre_registered_p2(self) -> None:
        # code review 2026-12-10: P2 is pre-registered and runs from 2026-12-21; a yes must not change it
        self.two_periods()
        lesson = self.lesson("outside")
        self.write(str(jd.PERIOD_OUTPUT), {"period": {"id": "P1"}, "verdict": "judged", "experiments": []})
        (got,) = [p for p in jd.period_proposals(self.root) if p.source == "next_period"]
        self.assertEqual(got.source_key, f"P1:{lesson}")
        self.assertIn("μετά το P2", got.change)
        self.assertEqual(got.evidence["for_period_after"], "P2")

    def test_next_period_places_that_changed_leave_the_page(self) -> None:
        self.write(str(jd.PERIOD_OUTPUT), {"verdict": "judged", "period": {"id": "P1"}})
        self.assertIn(("next_period", None, set()), jarvis._withdrawals(self.root, {}, []))
        self.write(str(jd.PERIOD_OUTPUT), {"verdict": "running"})
        self.assertNotIn("next_period", [w[0] for w in jarvis._withdrawals(self.root, {}, [])])

    def test_the_report_lists_what_was_applied(self) -> None:
        md, _ = render({"day": "2026-12-29", "sections": {"applied": {"items": [
            {"title": "Περίοδος P1, E2: Δεν πέρασε", "result": "applied",
             "lessons": [{"lesson_id": "L2", "to": "rejected", "result": "applied"}]}]}}})
        part = md[md.index(SECTIONS[8]):md.index(SECTIONS[9])]
        self.assertIn("εφαρμόστηκε: Περίοδος P1, E2: Δεν πέρασε (L2 → rejected)", part)
        md, _ = render({"day": "2026-12-29", "sections": {}})
        self.assertIn("Τίποτα (εφαρμόζω μόνο ό,τι είπες «ναι»", md)


    def test_a_flipped_finding_becomes_a_proposal_whose_yes_archives_the_older_lesson(self) -> None:
        old = self.lesson("results:reaction:gross_margin=steady:better")
        self.lesson("results:reaction:gross_margin=steady:worse", shadow=False)
        with closing(sqlite3.connect(self.intel)) as conn:  # the older one really is older
            conn.execute("UPDATE agent_lesson_candidates SET created_at='2026-10-22' WHERE lesson_id=?", (old,))
            conn.commit()
        (proposal,) = jd.conflict_proposals(self.root)
        self.assertEqual((proposal.source, proposal.source_key), ("lesson_conflict", old))
        self.assertEqual(proposal.evidence["action"], jd.lesson_action([old], "archived"))
        self.assertNotIn("πείραμα της περιόδου", proposal.change)  # in shadow like every lesson, not in the period
        self.write("period_experiments.json", {"experiments": [{"id": "E2", "lesson_ids": [old]}]})
        self.assertIn("είναι πείραμα της περιόδου", jd.conflict_proposals(self.root)[0].change)
        self.assertEqual(jd.apply_approved(self.root), [])  # nothing without the owner's yes
        self.propose(proposal, "yes")
        (done,) = jd.apply_approved(self.root)
        self.assertEqual((done["result"], self.status(old)), ("applied", "archived"))
        self.assertEqual(jd.conflict_proposals(self.root), [])

if __name__ == "__main__":
    unittest.main()
