from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import patch

import agent_learning_control_plane as learning
import fundamental_learning_evaluator as evaluator
import market_intel_db
import outcome_tracker


class FundamentalLearningEvaluatorTests(unittest.TestCase):
    def test_evaluator_is_independent_and_does_not_change_models_or_sokratis(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "memory.db"
            output = Path(folder) / "evaluation.json"
            with closing(market_intel_db.connect(db_path)) as conn:
                learning.init_schema(conn)
                decisions = {
                    "babis": {"ticker": "ABC", "source_base": {}, "fundamental_coverage": 80.0,
                              "unknown_contract_sha256": "u", "classification_status": "classified"},
                    "giannis": {"ticker": "ABC", "score_final": 4.0, "giannis_tier": "watch",
                                "risk_level": "medium", "unknown_contract_sha256": "u"},
                    "petros": {"ticker": "ABC", "petros_verdict": "watch", "rationale": ["x"],
                               "research_readiness": "ready", "valuation_range": {"low": 1},
                               "unknown_contract_sha256": "u"},
                }
                for agent_id, decision in decisions.items():
                    learning.record_episode(
                        conn, agent_id=agent_id, task_id=evaluator.AGENT_TASKS[agent_id],
                        run_id="run-1", subject_id="ABC", observed_at="2026-09-23T00:00:00Z",
                        context={"source": "test"}, decision=decision, policy_version="v1",
                    )
                conn.commit()
                before_models = conn.execute("SELECT COUNT(*) FROM agent_model_registry").fetchone()[0]
            result = evaluator.run(run_id="run-1", db_path=db_path, output_path=output,
                                   minimum_lesson_support=1)
            self.assertEqual(result["evaluation_count"], 3)
            self.assertEqual(result["verdict_counts"], {"pass": 3})
            self.assertFalse(result["sokratis_role_changed"])
            self.assertFalse(result["active_decisions_changed"])
            with closing(market_intel_db.connect(db_path)) as conn:
                learning.init_schema(conn)
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM agent_model_registry"
                ).fetchone()[0], before_models)
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM agent_memory_versions"
                ).fetchone()[0], 3)
                self.assertEqual(conn.execute(
                    "SELECT COUNT(*) FROM agent_learning_episodes WHERE agent_id='sokratis'"
                ).fetchone()[0], 0)

    def test_repeated_gap_creates_a_shadow_lesson_only(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "memory.db"
            with closing(market_intel_db.connect(db_path)) as conn:
                learning.init_schema(conn)
                for ticker in ("ABC", "XYZ"):
                    learning.record_episode(
                        conn, agent_id="petros", task_id="fundamental_synthesis",
                        run_id="run-1", subject_id=ticker,
                        observed_at="2026-09-23T00:00:00Z", context={"source": "test"},
                        decision={"ticker": ticker, "petros_verdict": "watch"},
                        policy_version="v1",
                    )
                conn.commit()
            result = evaluator.run(run_id="run-1", db_path=db_path,
                                   output_path=Path(folder) / "evaluation.json",
                                   minimum_lesson_support=2)
            self.assertTrue(result["lesson_candidates"])
            with closing(market_intel_db.connect(db_path)) as conn:
                statuses = {row[0] for row in conn.execute(
                    "SELECT status FROM agent_lesson_candidates"
                )}
            self.assertEqual(statuses, {"shadow"})  # owner 2026-12-07: straight to shadow

    def test_matured_price_outcome_is_linked_without_changing_decision(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "memory.db"
            with closing(market_intel_db.connect(db_path)) as conn:
                learning.init_schema(conn)
                outcome_tracker.init_schema(conn)
                episode_id, _ = learning.record_episode(
                    conn, agent_id="giannis", task_id="fundamental_quality",
                    run_id="run-1", subject_id="ABC", observed_at="2026-09-23T00:00:00Z",
                    context={"source": "test"}, decision={"ticker": "ABC"},
                    policy_version="v1",
                )
                conn.execute(
                    "INSERT INTO candidate_setups(source_file,source_run_timestamp,ticker,observed_at,"
                    "baseline_price,payload_json,run_id) VALUES(?,?,?,?,?,?,?)",
                    ("test", "2026-09-23T00:00:00Z", "ABC", "2026-09-23T00:00:00Z",
                     10.0, "{}", "run-1"),
                )
                setup_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                conn.execute(
                    "INSERT INTO price_outcomes(setup_id,horizon_days,target_session_date,"
                    "price_session_date,price_source,price_adjustment,observed_at,price,return_pct,"
                    "payload_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (setup_id, 5, "2026-09-30", "2026-09-30", "test", "raw_close",
                     "2026-09-30T22:00:00Z", 11.0, 10.0, "{}"),
                )
                conn.commit()
                before = conn.execute(
                    "SELECT decision_sha256 FROM agent_learning_episodes WHERE episode_id=?",
                    (episode_id,),
                ).fetchone()[0]
                synced = evaluator.sync_matured_outcomes(conn)
                after = conn.execute(
                    "SELECT decision_sha256 FROM agent_learning_episodes WHERE episode_id=?",
                    (episode_id,),
                ).fetchone()[0]
                outcome = conn.execute(
                    "SELECT label,horizon_days FROM agent_learning_outcomes WHERE episode_id=?",
                    (episode_id,),
                ).fetchone()
            self.assertEqual(synced["inserted"], 1)
            self.assertEqual(before, after)
            self.assertEqual((outcome[0], outcome[1]), (10.0, 5))


class MaturedOutcomeSyncTests(unittest.TestCase):
    """The nightly sync reads every matured outcome but hashes and writes only the new ones (owner 2026-12-16)."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.conn = market_intel_db.connect(Path(folder.name) / "memory.db")
        self.addCleanup(self.conn.close)
        learning.init_schema(self.conn)
        outcome_tracker.init_schema(self.conn)
        for agent_id, task_id in evaluator.AGENT_TASKS.items():
            learning.record_episode(self.conn, agent_id=agent_id, task_id=task_id, run_id="run-1", subject_id="ABC",
                                    observed_at="2026-09-23T00:00:00Z", context={}, decision={"ticker": "ABC"},
                                    policy_version="v1")
        self.conn.execute("INSERT INTO candidate_setups(source_file,source_run_timestamp,ticker,observed_at,"
                          "baseline_price,payload_json,run_id) VALUES('t','2026-09-23T00:00:00Z','abc',"
                          "'2026-09-23T00:00:00Z',10.0,'{}','run-1')")
        self.add_outcome(1, 2.5)
        self.add_outcome(5, 10.0)

    def add_outcome(self, horizon: int, value: float | None) -> None:
        self.conn.execute("INSERT INTO price_outcomes(setup_id,horizon_days,target_session_date,price_session_date,"
                          "price_source,price_adjustment,observed_at,price,return_pct,payload_json) "
                          "VALUES(1,?,'2026-09-30','2026-09-30','test','raw_close','2026-09-30T22:00:00Z',11.0,?,'{}')",
                          (horizon, value))
        self.conn.commit()

    def stored(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM agent_learning_outcomes").fetchone()[0]

    def test_all_three_agents_get_their_outcomes_and_an_unknown_return_gets_none(self) -> None:
        self.add_outcome(10, None)
        self.assertEqual(evaluator.sync_matured_outcomes(self.conn), {"available": 6, "inserted": 6, "existing": 0})

    def test_a_second_night_handles_only_the_new_outcomes(self) -> None:
        evaluator.sync_matured_outcomes(self.conn)
        self.add_outcome(10, 4.0)
        with patch.object(learning, "record_outcome", wraps=learning.record_outcome) as record:
            result = evaluator.sync_matured_outcomes(self.conn)
        self.assertEqual(result, {"available": 9, "inserted": 3, "existing": 6})
        self.assertEqual(record.call_count, 3)

    def test_a_changed_return_is_still_refused(self) -> None:
        evaluator.sync_matured_outcomes(self.conn)
        self.conn.execute("UPDATE price_outcomes SET return_pct=99.0 WHERE horizon_days=5")
        with self.assertRaisesRegex(ValueError, "Immutable outcome changed"):
            evaluator.sync_matured_outcomes(self.conn)

    def test_the_full_check_also_compares_the_evidence(self) -> None:
        evaluator.sync_matured_outcomes(self.conn)
        self.conn.execute("UPDATE price_outcomes SET price_source='other' WHERE horizon_days=5")
        self.assertEqual(evaluator.sync_matured_outcomes(self.conn)["existing"], 6)
        with self.assertRaisesRegex(ValueError, "Immutable outcome changed"):
            evaluator.sync_matured_outcomes(self.conn, full_check=True)

    def test_a_failure_leaves_nothing_half_written(self) -> None:
        evaluator.sync_matured_outcomes(self.conn)
        self.add_outcome(10, 4.0)
        self.conn.execute("UPDATE price_outcomes SET return_pct=99.0 WHERE horizon_days=5")
        self.conn.commit()
        with self.assertRaises(ValueError):
            evaluator.sync_matured_outcomes(self.conn)
        self.assertEqual(self.stored(), 6)

    def test_the_database_is_not_locked_while_the_stored_outcomes_are_checked(self) -> None:
        """Code review 2026-12-16: the Saturday check of a million outcomes held the write lock from the first new one."""
        evaluator.sync_matured_outcomes(self.conn)
        self.add_outcome(3, 4.0)  # new, and read before the stored outcome of five days
        order = []

        def watch(conn, **values):
            order.append((values["horizon_days"], conn.in_transaction))
            return real(conn, **values)

        real = learning.record_outcome
        with patch.object(learning, "record_outcome", side_effect=watch):
            result = evaluator.sync_matured_outcomes(self.conn, full_check=True)
        self.assertEqual(result, {"available": 9, "inserted": 3, "existing": 6})
        self.assertEqual([locked for horizon, locked in order if horizon != 3], [False] * 6)
        self.assertEqual([horizon for horizon, _ in order[-3:]], [3, 3, 3])  # the writes come last, together
        self.assertEqual(self.stored(), 9)

    def test_another_writer_during_the_check_does_not_fail_the_sync(self) -> None:
        """Debug 2026-12-16: an open read and then a write gave "database is locked" at once, without any waiting."""
        evaluator.sync_matured_outcomes(self.conn)
        self.add_outcome(3, 4.0)
        path = self.conn.execute("PRAGMA database_list").fetchone()["file"]
        real, written = learning.record_outcome, []

        def after_another_writer(conn, **values):
            if not written:
                written.append(1)
                with closing(market_intel_db.connect(Path(path))) as other:
                    other.execute("UPDATE candidate_setups SET company='changed meanwhile'")
                    other.commit()
            return real(conn, **values)

        with patch.object(learning, "record_outcome", side_effect=after_another_writer):
            self.assertEqual(evaluator.sync_matured_outcomes(self.conn)["inserted"], 3)

    def test_the_full_check_runs_on_saturday_unless_asked(self) -> None:
        self.assertTrue(evaluator.full_check_due("auto", date(2026, 12, 26)))
        self.assertFalse(evaluator.full_check_due("auto", date(2026, 12, 28)))
        self.assertTrue(evaluator.full_check_due("always", date(2026, 12, 28)))
        self.assertFalse(evaluator.full_check_due("never", date(2026, 12, 26)))


if __name__ == "__main__":
    unittest.main()
