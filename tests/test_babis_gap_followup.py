from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from research_registry import babis_gap_followup as followup
from research_registry.babis_problem_enrichment import fmp_symbol
from research_registry.classification_reassessment import load_profiles
from research_registry.babis_gap_followup import due_gaps, followup_schema, record_result, wait_for_network


GAP_INSERT = "INSERT INTO ecosystem_evidence_gap VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


def gap_row(gap_id, ticker="ABC", provider="fmp", eligible="2026-01-01T00:00:00+00:00"):
    return (
        gap_id, "p1", ticker, "sector_id", provider, "provider_rate_limited", "shared_cooldown:rate_limited",
        "2026-01-01T00:00:00+00:00", "babis", "[]", "classification", "cooldown", eligible,
        "run1", None, "{}", "2026-01-01T00:00:00+00:00", None,
    )


class BabisGapFollowupTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        followup_schema(self.db)

    def tearDown(self):
        self.db.close()

    def add_gap(self, gap_id="g1", provider="fmp", eligible="2026-01-01T00:00:00+00:00"):
        self.db.execute(GAP_INSERT, gap_row(gap_id, provider=provider, eligible=eligible))
        self.db.commit()

    def test_only_due_provider_gaps_are_selected(self):
        self.add_gap()
        self.add_gap("g2", eligible="2099-01-01T00:00:00+00:00")
        rows = due_gaps(self.db, "fmp", 10, "2026-01-02T00:00:00+00:00")
        self.assertEqual([row["gap_id"] for row in rows], ["g1"])

    def test_success_closes_only_matching_gap(self):
        self.add_gap()
        gap = due_gaps(self.db, "fmp", 1, "2026-01-02T00:00:00+00:00")[0]
        record_result(self.db, gap, {"status": "ok", "evidence_sha256": "hash", "data": {"sector": "Technology"}})
        state = self.db.execute("SELECT resolution_state,resolved_at FROM ecosystem_evidence_gap WHERE gap_id='g1'").fetchone()
        self.assertEqual(state[0], "resolved")
        self.assertIsNotNone(state[1])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM ecosystem_evidence_gap_attempt").fetchone()[0], 1)

    def answer(self, day, result, hour=13):
        gap = self.db.execute("SELECT * FROM ecosystem_evidence_gap WHERE gap_id='g1'").fetchone()
        with patch.object(followup, "now", return_value=f"2026-12-{day:02d}T{hour}:40:00+00:00"):
            record_result(self.db, gap, result)
        return self.db.execute("SELECT * FROM ecosystem_evidence_gap WHERE gap_id='g1'").fetchone()

    def test_symbol_without_answer_on_three_days_is_asked_again_only_after_thirty_days(self):
        for result, reason in (
            ({"status": "empty_or_ambiguous_response"}, "insufficient_source_detail"),
            ({"status": "http_error", "http_status": 402}, "provider_no_coverage"),
            ({"status": "http_error", "http_status": 404}, "provider_no_coverage"),
        ):
            with self.subTest(result=result):
                self.db.execute("DELETE FROM ecosystem_evidence_gap")
                self.db.execute("DELETE FROM ecosystem_evidence_gap_attempt")
                self.add_gap()
                self.assertIsNone(self.answer(1, result)["next_eligible_at"])
                self.assertIsNone(self.answer(2, result)["next_eligible_at"])
                gap = self.answer(3, result)
                self.assertEqual(gap["next_eligible_at"], "2027-01-02T13:40:00+00:00")
                self.assertEqual(gap["reason_code"], reason)
                self.assertEqual(gap["resolution_state"], "open")
                self.assertIsNone(gap["resolved_at"])
                self.assertEqual(due_gaps(self.db, "fmp", 10, "2027-01-01T13:40:00+00:00"), [])
                self.assertEqual(len(due_gaps(self.db, "fmp", 10, "2027-01-03T13:40:00+00:00")), 1)

    def test_two_runs_on_one_day_count_as_one_day(self):
        self.add_gap()
        for hour in (13, 14, 15):
            gap = self.answer(1, {"status": "empty_or_ambiguous_response"}, hour)
        self.assertIsNone(gap["next_eligible_at"])

    def test_answers_to_another_spelling_do_not_count(self):
        self.add_gap()
        for day in (1, 2, 3):
            self.answer(day, {"status": "http_error", "http_status": 402})
        gap = self.answer(4, {"status": "http_error", "http_status": 402, "provider_symbol": "BF-B"})
        self.assertIsNone(gap["next_eligible_at"])

    def test_temporary_failures_never_postpone_a_gap(self):
        for result in ({"status": "timeout_or_network"}, {"status": "http_error", "http_status": 503},
                       {"status": "http_error"}):
            with self.subTest(result=result):
                self.db.execute("DELETE FROM ecosystem_evidence_gap")
                self.db.execute("DELETE FROM ecosystem_evidence_gap_attempt")
                self.add_gap()
                for day in range(1, 7):
                    gap = self.answer(day, result)
                self.assertIsNone(gap["next_eligible_at"])
                self.assertEqual(gap["reason_code"], "temporarily_unavailable")


class FmpSymbolTests(unittest.TestCase):
    def test_share_classes_and_preferreds_use_the_fmp_spelling(self):
        # Checked against FMP on 2026-12-22: BF-B, AGM-A, MS-PA, BAC-PL and SCE-PL answer; BF.B and MS$A do not.
        for ticker, expected in (("BF.B", "BF-B"), ("AGM.A", "AGM-A"), ("MS$A", "MS-PA"), ("BAC$L", "BAC-PL"),
                                 ("SCE$L", "SCE-PL"), ("ABC", "ABC"), ("bf.b", "BF-B")):
            with self.subTest(ticker=ticker):
                self.assertEqual(fmp_symbol(ticker), expected)

    def test_unverified_forms_are_left_alone(self):
        # .U, .W and .R are units, warrants and rights, not share classes: FMP's spelling of them was not checked.
        for ticker in ("ABC$", "ABC.WS", "ABC$A.B", "ABC-B", "ABC.U", "ABC.W", "ABC.R"):
            with self.subTest(ticker=ticker):
                self.assertEqual(fmp_symbol(ticker), ticker)


class NetworkWaitTests(unittest.TestCase):
    def wait(self, answers, maximum_seconds=300):
        """Run the wait on a fake clock; return (result, seconds waited, probes made)."""
        clock = [0.0]
        probes = []

        def probe():
            probes.append(clock[0])
            return answers(clock[0])

        def sleep(seconds):
            clock[0] += seconds

        result = wait_for_network(probe, maximum_seconds, sleep=sleep, clock=lambda: clock[0])
        return result, clock[0], len(probes)

    def test_no_wait_when_the_network_is_there(self):
        self.assertEqual(self.wait(lambda _: True), (True, 0.0, 1))

    def test_waits_until_the_network_comes_back(self):
        ready, waited, _ = self.wait(lambda at: at >= 100)
        self.assertTrue(ready)
        self.assertTrue(100 <= waited < 120)

    def test_gives_up_at_the_limit(self):
        ready, waited, probes = self.wait(lambda _: False)
        self.assertFalse(ready)
        self.assertEqual(waited, 300)
        self.assertLessEqual(probes, 25)

    def test_probe_reports_a_dead_network_instead_of_raising(self):
        with patch.object(followup.socket, "create_connection", side_effect=OSError("no route")):
            self.assertFalse(followup.provider_reachable())


class FollowupRunTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.db_path = self.root / "registry.db"
        db = sqlite3.connect(self.db_path)
        followup_schema(db)
        db.executemany(GAP_INSERT, [gap_row("g1", "AAA"), gap_row("g2", "BBB"), gap_row("g3", "CCC")])
        db.commit()
        db.close()
        rate_db = self.root / "rate.sqlite3"
        enrichment = "research_registry.babis_problem_enrichment."
        for target, value in (
            ("research_registry.babis_gap_followup.DEFAULT_DB", self.db_path),
            ("research_registry.babis_gap_followup.ROOT", self.root / "jobs"),
            ("research_registry.babis_gap_followup.SHARED_RATE_DB", rate_db),
            (enrichment + "ROOT", self.root),
            (enrichment + "SHARED_RATE_DB", rate_db),
        ):
            self.start(patch(target, value))
        self.start(patch(enrichment + "time.sleep"))
        self.start(patch("research_registry.source_http.load_env",
                         return_value=(None, {"FMP_API_KEY": "test-not-a-real-key"})))
        self.fetch = self.start(patch("research_registry.source_http.fetch_json"))
        self.network = self.start(patch.object(followup, "wait_for_network", return_value=True))
        self.notify = self.start(patch.object(followup, "notify"))

    def start(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def query(self, sql):
        db = sqlite3.connect(self.db_path)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def test_without_network_nothing_is_asked_or_recorded(self):
        self.network.return_value = False
        before = self.query("SELECT * FROM ecosystem_evidence_gap ORDER BY gap_id")
        result = followup.run()
        self.assertEqual(result["status"], "no_network")
        self.assertEqual(result["remaining_due"], 3)
        self.fetch.assert_not_called()
        self.assertEqual(self.query("SELECT * FROM ecosystem_evidence_gap ORDER BY gap_id"), before)
        self.assertEqual(self.query("SELECT COUNT(*) FROM ecosystem_evidence_gap_attempt"), [(0,)])

    def test_scheduled_command_reports_a_missing_network(self):
        self.network.return_value = False
        with contextlib.redirect_stdout(io.StringIO()):
            code = followup.main(["run"])
        self.assertEqual(code, 3)
        self.notify.assert_called_once()

    def test_no_wait_when_nothing_is_due(self):
        db = sqlite3.connect(self.db_path)
        db.execute("UPDATE ecosystem_evidence_gap SET next_eligible_at='2099-01-01T00:00:00+00:00'")
        db.commit()
        db.close()
        self.assertEqual(followup.run()["status"], "no_due_gaps")
        self.network.assert_not_called()

    def test_network_loss_mid_run_leaves_the_unasked_gaps_untouched(self):
        self.fetch.side_effect = [
            {"status": "ok", "data": [{"symbol": "AAA", "sector": "Technology"}]},
            {"status": "timeout_or_network"},
        ]
        result = followup.run()
        self.assertEqual((result["examined"], result["resolved"], result["remaining_due"]), (2, 1, 1))
        self.assertEqual(result["stopped_by"], "timeout_or_network")
        self.assertEqual(self.query("SELECT gap_id,reason_code FROM ecosystem_evidence_gap WHERE gap_id<>'g1' ORDER BY 1"),
                         [("g2", "temporarily_unavailable"), ("g3", "provider_rate_limited")])
        self.assertEqual(self.query("SELECT COUNT(*) FROM ecosystem_evidence_gap_attempt WHERE gap_id='g3'"), [(0,)])

    def test_a_symbol_that_always_stops_the_run_does_not_block_the_others(self):
        # Asked first every day, it stopped the run every day and nothing behind it was ever asked.
        for status in ("forbidden_or_plan", "timeout_or_network"):
            with self.subTest(status=status):
                db = sqlite3.connect(self.db_path)
                db.execute("DELETE FROM ecosystem_evidence_gap_attempt")
                db.execute("UPDATE ecosystem_evidence_gap SET resolution_state='open',next_eligible_at=NULL")
                db.commit()
                db.close()
                self.fetch.side_effect = lambda _provider, url, status=status, **_: (
                    {"status": status} if url.endswith("=AAA")
                    else {"status": "ok", "data": [{"symbol": url[-3:], "sector": "Technology"}]})
                self.assertEqual(followup.run()["resolved"], 0)
                self.assertEqual(followup.run()["resolved"], 2)
                self.assertEqual(self.query("SELECT gap_id FROM ecosystem_evidence_gap WHERE resolution_state='open'"),
                                 [("g1",)])

    def test_notification_says_how_many_gaps_an_early_stop_left(self):
        self.fetch.return_value = {"status": "timeout_or_network"}
        with contextlib.redirect_stdout(io.StringIO()):
            code = followup.main(["run"])
        self.assertEqual(code, 0)
        self.assertIn("2 δεν ρωτήθηκαν (timeout_or_network)", self.notify.call_args.args[0])

    def ask_share_class(self, answered_symbol):
        db = sqlite3.connect(self.db_path)
        db.execute("DELETE FROM ecosystem_evidence_gap")
        db.execute(GAP_INSERT, gap_row("g1", "BF.B"))
        db.commit()
        db.close()
        self.fetch.return_value = {"status": "ok", "data": [{"symbol": answered_symbol, "sector": "Consumer Defensive"}]}
        return followup.run()

    def test_share_class_gap_closes_with_the_fmp_spelling(self):
        result = self.ask_share_class("BF-B")
        self.assertEqual(result["resolved"], 1)
        self.assertTrue(self.fetch.call_args.args[1].endswith("symbol=BF-B"))
        payload = json.loads(self.query("SELECT payload_json FROM ecosystem_evidence_gap_attempt")[0][0])
        self.assertEqual(payload["provider_symbol"], "BF-B")

    def test_answer_for_another_symbol_does_not_close_the_gap(self):
        self.assertEqual(self.ask_share_class("BF-A")["resolved"], 0)

    def test_share_class_answer_adds_no_classification_vote(self):
        # The nightly reassessment matches profiles by listing ticker. Connecting these answers to it
        # changes classifications, so it needs the owner's yes.
        self.ask_share_class("BF-B")
        with patch("research_registry.classification_reassessment.PROFILE_GLOBS", ("jobs/*/provider_evidence.sqlite3",)):
            self.assertEqual(set(load_profiles(self.root)), {"BF-B"})

    def test_http_code_is_kept_with_the_attempt(self):
        self.fetch.return_value = {"status": "http_error", "http_status": 402}
        result = followup.run()
        self.assertEqual(result["examined"], 3)
        self.assertIsNone(result["stopped_by"])
        payloads = self.query("SELECT payload_json FROM ecosystem_evidence_gap_attempt")
        self.assertEqual([json.loads(row[0])["http_status"] for row in payloads], [402, 402, 402])


if __name__ == "__main__":
    unittest.main()
