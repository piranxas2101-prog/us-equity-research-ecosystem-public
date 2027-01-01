"""A ticker whose company moved to a new SEC number (NVGS and PBT, December 2026)."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

import company_profile_agent
import control_plane_store
import fundamental_control_plane_batch as batch
import issuer_succession as succession
import research_control_plane as control

OLD, NEW, OTHER, THIRD = (f"sec:cik:{n:010d}" for n in (1581804, 2152859, 777, 888))
LISTING = "listing:snap:N:NVGS"
PROFILE = {"ticker": "NVGS", "venue_code": "N", "snapshot_id": "snap", "run_id": "run-1", "status": "rich_profile",
           "schema": "ecosystem.company_profile.v1", "created_at": "2026-09-17T00:00:00+00:00", "display_name": "Navigator"}


class SuccessionCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.registry, self.flow = self.folder / "registry.db", self.folder / "flow.db"
        db = sqlite3.connect(self.registry)
        db.execute("CREATE TABLE sec_filing_event(accession TEXT, cik TEXT, form TEXT, filed_date TEXT, category TEXT, "
                   "company_name TEXT, index_day TEXT)")
        db.execute("CREATE TABLE company_profile_store(ticker TEXT, profile_json TEXT, created_at TEXT)")
        db.execute("INSERT INTO company_profile_store VALUES('NVGS',?,'2026-09-17')", (json.dumps(PROFILE),))
        db.commit()
        db.close()

    def filing(self, accession, *ciks, category="merger", form="425"):
        db = sqlite3.connect(self.registry)
        db.executemany("INSERT INTO sec_filing_event VALUES(?,?,?,'2026-11-16',?,'x','2026-11-16')",
                       [(accession, str(c), form, category) for c in ciks])
        db.commit()
        db.close()

    def publish(self, issuer, run_id="run-1"):
        return company_profile_agent.publish_profile_to_control_plane(
            {**PROFILE, "run_id": run_id}, self.flow, canonical_subject_id=issuer, registry_db=self.registry)

    def aliases(self):
        db = control_plane_store.connect(self.flow)
        try:
            return [tuple(r) for r in db.execute("SELECT alias_subject_id,canonical_subject_id,content_hash,created_at "
                                                 "FROM ecosystem_subject_alias ORDER BY alias_subject_id")]
        finally:
            db.close()

    def packets(self):
        db = control_plane_store.connect(self.flow)
        try:
            return [tuple(r) for r in db.execute("SELECT packet_id,subject_id FROM ecosystem_evidence_packet_store ORDER BY packet_id")]
        finally:
            db.close()


class PublishTests(SuccessionCase):
    def test_a_confirmed_successor_gets_its_own_key_and_the_old_row_stays(self):
        self.publish(OLD)
        before = self.aliases()
        self.filing("a-1", 1581804, 2152859)
        self.publish(NEW, "run-2")
        after = self.aliases()
        self.assertEqual([r[:2] for r in after], [(LISTING, OLD), (f"{LISTING}:{NEW}", NEW)])
        self.assertEqual(after[0], before[0])
        self.assertIn(NEW, [subject for _, subject in self.packets()])

    def test_the_same_run_again_changes_nothing(self):
        self.publish(OLD)
        self.filing("a-1", 1581804, 2152859)
        self.publish(NEW, "run-2")
        aliases, packets = self.aliases(), self.packets()
        self.assertEqual(self.publish(NEW, "run-2")["status"], "reused")
        self.assertEqual((self.aliases(), self.packets()), (aliases, packets))

    def test_an_unrelated_company_is_never_bound(self):
        self.publish(OLD)
        self.filing("a-1", 1581804, 888)                          # the old company merges with somebody else
        self.filing("a-2", 777, 888)                              # so does the new one
        self.filing("a-3", 1581804, 777, category="financial")    # a shared filing that is no merger
        aliases, packets = self.aliases(), self.packets()
        with self.assertRaises(succession.IssuerChangeUnconfirmed) as caught:
            self.publish(OTHER, "run-2")
        self.assertEqual((caught.exception.previous, caught.exception.current), ([OLD], OTHER))
        self.assertEqual((self.aliases(), self.packets()), (aliases, packets))

    def test_a_number_that_goes_back_uses_the_first_key(self):
        self.publish(OLD)
        self.filing("a-1", 1581804, 2152859)
        self.publish(NEW, "run-2")
        self.publish(OLD, "run-3")
        self.assertEqual(len(self.aliases()), 2)

    def test_a_second_move_is_confirmed_against_the_latest_company(self):
        self.publish(OLD)
        self.filing("a-1", 1581804, 2152859)
        self.publish(NEW, "run-2")
        self.filing("a-2", 2152859, 888)
        self.publish(THIRD, "run-3")
        self.assertEqual([r[1] for r in self.aliases()], [OLD, THIRD, NEW])

    def test_numbers_with_leading_zeros_and_a_missing_index(self):
        self.filing("a-1", "0001581804", "2152859")
        self.assertEqual(succession.shared_merger_filing(self.registry, OLD, NEW), "a-1")
        empty = self.folder / "empty.db"
        sqlite3.connect(empty).close()
        self.assertIsNone(succession.shared_merger_filing(empty, OLD, NEW))
        self.assertIsNone(succession.shared_merger_filing(self.folder / "missing.db", OLD, NEW))
        self.assertFalse((self.folder / "missing.db").exists())

    def test_without_the_registry_the_guard_refuses_as_before(self):
        self.publish(OLD)
        with self.assertRaises(control.ControlPlaneError):
            company_profile_agent.publish_profile_to_control_plane(PROFILE, self.flow, canonical_subject_id=NEW)


class BatchTests(SuccessionCase):
    def run_batch(self, cik):
        babis, sec_map = self.folder / "babis.json", self.folder / "map.json"
        babis.write_text(json.dumps({"results": [{"ticker": "NVGS"}]}), encoding="utf-8")
        sec_map.write_text(json.dumps({"0": {"ticker": "NVGS", "cik_str": cik, "title": "x"}}), encoding="utf-8")
        with mock.patch.object(batch, "_current_classification", return_value={}), \
                mock.patch.object(batch, "_sec_submissions", return_value={}), \
                mock.patch.object(batch.sector_evidence_sec, "build_evidence", return_value={}), \
                mock.patch.object(batch.filing_business_description, "merge_evidence", return_value={}), \
                mock.patch.object(batch, "build_from_profile", return_value=None), \
                mock.patch.object(batch, "record_unroutable_sector_context", return_value=None), \
                mock.patch.object(batch, "collect_sec_financials", return_value={"status": "blocked"}) as financials:
            result = batch.run_batch(babis_path=babis, run_id="run-2", limit=0, flow_db=self.flow, registry_db=self.registry,
                                     sec_map_path=sec_map, output_path=self.folder / "out.json")
        return result, financials

    def test_an_unconfirmed_change_is_an_identity_gap_not_a_failure(self):
        self.publish(OLD)
        result, financials = self.run_batch(777)
        self.assertEqual((result["counts"]["failed"], result["counts"]["identity_gap"]), (0, 1))
        self.assertEqual(result["results"][0]["reason"], "issuer_changed_not_confirmed")
        self.assertEqual(result["results"][0]["previous_subject_ids"], [OLD])
        financials.assert_not_called()

    def test_a_confirmed_change_goes_on_to_the_financials_of_the_new_number(self):
        self.publish(OLD)
        self.filing("a-1", 1581804, 2152859)
        result, financials = self.run_batch(2152859)
        self.assertEqual((result["counts"]["failed"], result["counts"]["blocked"]), (0, 1))
        self.assertEqual(financials.call_args.kwargs["cik"], 2152859)


if __name__ == "__main__":
    unittest.main()
