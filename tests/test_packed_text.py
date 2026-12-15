"""Owner 2026-12-15: the long JSON texts of market_intel.db are stored compressed. Every reader gets the same text, a
database that was not converted keeps plain text, and the conversion is checked text by text before any swap."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import agent_learning_control_plane as learning
import compact_market_intel as cm
import experiment_registry
import fundamental_learning_evaluator
import information_ledger
import information_registry as registry
import market_intel_db
import outcome_evaluator
import pack_market_intel as pm
import packed_text as pt
import research_control_plane as control
import tier_beta_check

LONG = "Μακρύ κείμενο με τεκμήρια, evidence and numbers 123. " * 60


def stored(path: Path, table: str, column: str) -> list:
    with closing(sqlite3.connect(path)) as conn:
        return [row[0] for row in conn.execute(f"SELECT {column} FROM {table} ORDER BY rowid")]


class PackedTextTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self) -> None:
        self.conn.close()

    def test_a_long_text_comes_back_the_same_and_takes_less_room(self) -> None:
        pt.enable(self.conn)
        value = pt.pack(self.conn, LONG)
        self.assertIsInstance(value, bytes)
        self.assertLess(len(value), len(LONG.encode()) / 3)
        self.assertEqual(pt.unpack(value), LONG)

    def test_an_unconverted_database_keeps_plain_text(self) -> None:
        self.assertIs(pt.pack(self.conn, LONG), LONG)

    def test_short_texts_and_missing_values_are_kept_as_they_are(self) -> None:
        pt.enable(self.conn)
        self.assertEqual(pt.pack(self.conn, "{}"), "{}")
        self.assertIsNone(pt.pack(self.conn, None))
        self.assertEqual((pt.unpack("{}"), pt.unpack(None), pt.unpack("")), ("{}", None, ""))

    def test_a_damaged_value_is_an_error_not_an_empty_text(self) -> None:
        with self.assertRaises(pt.PackedTextError):
            pt.unpack(b"not compressed")


class WritersAndReadersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "market_intel.db"
        with closing(market_intel_db.connect(self.db)) as conn:
            pt.enable(conn)
            conn.commit()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def assert_packed(self, table: str, column: str) -> None:
        values = stored(self.db, table, column)
        self.assertTrue(values)
        self.assertTrue(all(isinstance(v, bytes) for v in values), table)
        self.assertTrue(all(json.loads(pt.unpack(v)) for v in values), table)

    def test_learning_episodes(self) -> None:
        decision = {"giannis_tier": "Core Watchlist", "ticker": "ABC", "notes": LONG}
        with closing(market_intel_db.connect(self.db)) as conn:
            learning.init_schema(conn)
            record = dict(agent_id="giannis", task_id="fundamental_quality", run_id="run_1", subject_id="ABC",
                          observed_at="2026-06-01T23:30:00+00:00", context={"run_id": "run_1"}, decision=decision,
                          policy_version="p1")
            episode, created = learning.record_episode(conn, **record)
            self.assertTrue(created)
            self.assertEqual(learning.record_episode(conn, **record), (episode, False))
            learning.record_outcome(conn, episode_id=episode, objective_id="market_return_pct", horizon_days=1,
                                    matured_at="2026-06-03T00:00:00+00:00", label=1.5, label_confidence=1.0,
                                    evidence={"target_session_date": "2026-06-02"})
            conn.commit()
            rows = outcome_evaluator.load_outcomes(conn)
        self.assertEqual([r["label"] for r in rows if r["agent_id"] == "giannis"], ["Core Watchlist"])
        self.assertEqual([r["tier"] for r in tier_beta_check.load_outcomes(self.db)], ["Core Watchlist"])
        result = fundamental_learning_evaluator.run(run_id="run_1", db_path=self.db,
                                                    output_path=Path(self.tmp.name) / "out.json")
        self.assertIsInstance(result, dict)
        self.assert_packed("agent_learning_episodes", "decision_json")

    def test_ledger_observations_and_information_objects(self) -> None:
        babis = {"run_id": "run_1", "results": [{"ticker": "ABC", "sector": "Technology", "industry": "Software"}]}
        giannis = {"run_id": "run_1", "run_timestamp": "2026-08-25T12:00:00+00:00",
                   "results": [{"ticker": "ABC", "catalyst_category_id": "earnings", "catalyst_evidence": [LONG]}]}
        first = information_ledger.record_information(self.db, babis, giannis)
        again = information_ledger.record_information(self.db, babis, giannis)
        self.assertEqual((first["inserted"], again["inserted"], again["existing"]), (1, 0, 1))
        self.assert_packed("information_observations", "payload_json")
        self.assert_packed("ecosystem_observation_store", "payload_json")
        self.assert_packed("ecosystem_information_object", "payload_json")

    def test_the_registry_is_rebuilt_from_compressed_observations_with_the_same_hash(self) -> None:
        with closing(market_intel_db.connect(self.db)) as conn:
            control.init_schema(conn)
            control.record_observation(conn, subject_id="issuer:CIK:1", capability="company.profile", provider="sec",
                                       source_ref="https://www.sec.gov/1", observed_at="2026-09-18T10:00:00+00:00",
                                       as_of="2026-09-17", run_id="run_t", payload={"text": LONG})
            query = "SELECT information_urn,content_hash FROM ecosystem_information_object WHERE object_type='observation'"
            before = [tuple(r) for r in conn.execute(query)]
            conn.execute("PRAGMA foreign_keys=OFF")
            for table in ("ecosystem_information_classification", "ecosystem_information_object_tag",
                          "ecosystem_information_object"):
                conn.execute(f"DELETE FROM {table}")
            registry.backfill_control_plane(conn)
            self.assertEqual([tuple(r) for r in conn.execute(query)], before)

    def test_trader_experiments(self) -> None:
        giannis = {"run_id": "run_1", "run_timestamp": "2026-08-25T12:00:00+00:00",
                   "results": [{"ticker": "ABC", "share_price": 10, "sector": "Technology", "industry": "Software"}]}
        trader = {"run_id": "run_1", "agent_name": "yankos", "results": [
            {"ticker": "ABC", "playbook_name": "bounce", "trade_direction": "long", "signal_verdict": "candidate",
             "signal_score": 8, "rationale": [LONG]}]}
        experiment_registry.record_experiments(self.db, giannis, [trader])
        self.assertEqual(experiment_registry.record_experiments(self.db, giannis, [trader])["existing"], 1)
        self.assert_packed("trader_experiments", "payload_json")


class ConversionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.live = self.root / cm.LIVE
        self.live.parent.mkdir(parents=True)
        with closing(market_intel_db.connect(self.live)) as conn:
            learning.init_schema(conn)
            control.init_schema(conn)
            for i in range(40):
                control.record_observation(
                    conn, subject_id=f"issuer:CIK:{i}", capability="company.profile", provider="sec",
                    source_ref=f"https://www.sec.gov/{i}", observed_at="2026-09-18T10:00:00+00:00",
                    as_of="2026-09-17", run_id="run_t", payload={"name": f"Industrial company {i}", "text": LONG})
                learning.record_episode(conn, agent_id="giannis", task_id="t", run_id="r", subject_id=f"S{i}",
                                        observed_at="2026-06-01", context={}, decision={"i": i, "text": LONG},
                                        policy_version="p")
            conn.commit()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_prepare_checks_everything_and_leaves_the_live_file_alone_then_swap_puts_it_in_place(self) -> None:
        texts = stored(self.live, "agent_learning_episodes", "decision_json")
        state = pm.prepare(self.root)
        self.assertTrue(state["ready"], state)
        self.assertEqual(stored(self.live, "agent_learning_episodes", "decision_json"), texts)
        self.assertGreaterEqual(state["packed"]["agent_learning_episodes.decision_json"], 40)
        result = cm.swap(self.root)
        self.assertEqual(result["status"], "swapped")
        after = stored(self.live, "agent_learning_episodes", "decision_json")
        self.assertTrue(all(isinstance(v, bytes) for v in after))
        self.assertEqual([pt.unpack(v) for v in after], texts)
        self.assertTrue(Path(result["backup"]).exists())
        with closing(sqlite3.connect(self.live)) as conn:
            self.assertTrue(pt.enabled(conn))  # new rows are stored compressed from now on

    def test_one_changed_text_makes_the_prepared_file_unusable(self) -> None:
        real = pm._pack_tables

        def damage(conn: sqlite3.Connection):
            packed = real(conn)
            conn.execute("UPDATE agent_learning_episodes SET decision_json='{}' WHERE rowid=7")
            conn.commit()
            return packed

        pm._pack_tables = damage
        try:
            state = pm.prepare(self.root)
        finally:
            pm._pack_tables = real
        self.assertFalse(state["ready"])
        self.assertFalse(state["same_texts"])
        self.assertEqual(cm.swap(self.root)["status"], "refused")

    def test_a_converted_database_has_nothing_to_do(self) -> None:
        pm.prepare(self.root)
        cm.swap(self.root)
        self.assertEqual(pm.prepare(self.root)["status"], "nothing_to_do")


if __name__ == "__main__":
    unittest.main()
