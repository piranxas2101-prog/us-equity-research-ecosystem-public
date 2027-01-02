import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from research_registry.classification_governance import (
    POLICY_PATH, apply_batch, carry_forward_overrides, disposition, governance_schema, preflight_batch,
    prepare_batch, read_json, rollback_batch, validate_batch,
)
from research_registry.babis_catalog_v2 import EXACT_SIC
from research_registry.core import digest, taxonomy


class ClassificationGovernanceTests(unittest.TestCase):
    def proposal(self, **changes):
        row = {
            "ticker": "ABC", "venue": "Nasdaq", "name": "Example", "old_instrument_type": "equity_candidate",
            "old_node": "technology", "proposed_node": "technology.software", "proposed_instrument_type": "equity_candidate",
            "status": "classification_proposal_review", "relation": "deeper_assignment", "reason": "explicit_sic_crosswalk",
            "source_status": "ok", "source_ref": {"provider": "polygon", "url": "https://example.test/ABC",
            "observed_at": "2026-09-16T00:00:00+00:00", "hash": "evidence", "details": {"cik": "1", "sic": "7372"}},
        }
        row.update(changes)
        return row

    def test_safe_exact_mapping_is_candidate_but_not_auto_applied(self):
        self.assertEqual(disposition(self.proposal(source_ref={"provider": "sec", "url": "https://example.test/ABC",
            "observed_at": "2026-09-16T00:00:00+00:00", "hash": "evidence", "details": {"cik": "1", "sic": "7372"}}))[0], "approval_candidate")

    def test_ambiguous_exact_sic_is_semantic_review(self):
        row = self.proposal(source_ref={"provider": "sec", "url": "https://example.test/ABC",
            "observed_at": "2026-09-16T00:00:00+00:00", "hash": "evidence", "details": {"cik": "1", "sic": "2834"}})
        self.assertEqual(disposition(row), ("human_review", "ambiguous_exact_sic_requires_semantic_review"))

    def test_policy_explicitly_covers_every_exact_sic_mapping(self):
        controls = read_json(POLICY_PATH)["sic_candidate_controls"]
        allowed = set(controls["allowed_exact_codes"])
        reviewed = set(controls["semantic_review_codes"])
        self.assertFalse(allowed & reviewed)
        self.assertEqual(allowed | reviewed, {str(code) for code in EXACT_SIC})

    def test_conflicts_and_range_mappings_require_review(self):
        self.assertEqual(disposition(self.proposal(relation="cross_sector_conflict"))[0], "human_review")
        self.assertEqual(disposition(self.proposal(reason="sic_range_sector_or_group"))[0], "human_review")

    def test_existing_specific_value_is_not_changed(self):
        self.assertEqual(disposition(self.proposal(status="confirmed_existing_more_specific",
                                                    relation="existing_more_specific"))[0], "no_change")

    def test_prepare_apply_and_rollback_are_hash_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); job = root / "job"; out = root / "batch"; job.mkdir()
            tax = taxonomy()[0]
            inputs = {"snapshot_id": "snapshot", "taxonomy_sha256": digest(tax), "symbols": 1}
            state = {"status": "finished_with_review_required"}
            for name, value in (("input.json", inputs), ("state.json", state), ("proposals.json", [self.proposal()])):
                (job / name).write_text(json.dumps(value), encoding="utf-8")
            manifest = prepare_batch(job, out)
            self.assertEqual(validate_batch(out)["manifest_sha256"], manifest["manifest_sha256"])
            change = json.loads((out / "changes.json").read_text(encoding="utf-8"))[0]
            approval = {"batch_id": manifest["batch_id"], "manifest_sha256": manifest["manifest_sha256"],
                        "approved_by": "tester", "approved_at": "2026-09-16T00:00:00+00:00",
                        "approved_change_ids": [change["change_id"]]}
            approval_path = root / "approval.json"; approval_path.write_text(json.dumps(approval), encoding="utf-8")
            db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
            db.execute("CREATE TABLE listed_symbol(snapshot_id TEXT,venue_code TEXT,ticker TEXT,instrument_type TEXT,node_id TEXT)")
            db.execute("ALTER TABLE listed_symbol ADD COLUMN name TEXT")
            db.execute("ALTER TABLE listed_symbol ADD COLUMN scheme TEXT")
            db.execute("ALTER TABLE listed_symbol ADD COLUMN version TEXT")
            db.execute("ALTER TABLE listed_symbol ADD COLUMN status TEXT")
            db.execute("ALTER TABLE listed_symbol ADD COLUMN payload_json TEXT")
            db.execute("INSERT INTO listed_symbol VALUES('snapshot','Q','ABC','equity_candidate','technology','Example','internal','v','provisional','{}')")
            preflight = preflight_batch(db, out)
            self.assertTrue(preflight["ready"])
            self.assertEqual(preflight["registry_writes"], 0)
            result = apply_batch(db, out, approval_path)
            self.assertEqual(result["applied"], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM listing_classification_override").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT node_id FROM effective_listed_symbol").fetchone()[0], "technology.software")
            rollback_batch(db, manifest["batch_id"], "tester")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM listing_classification_override").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT node_id FROM effective_listed_symbol").fetchone()[0], "technology")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM classification_change_event").fetchone()[0], 2)

    def _carry_db(self):
        db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE universe_snapshot(snapshot_id TEXT PRIMARY KEY, retrieved_at TEXT, provenance_json TEXT, summary_json TEXT);
            CREATE TABLE listed_symbol(snapshot_id TEXT, venue_code TEXT, ticker TEXT, name TEXT, instrument_type TEXT,
                                       scheme TEXT, version TEXT, node_id TEXT, status TEXT, payload_json TEXT);
            INSERT INTO universe_snapshot VALUES('old','2026-09-07','{}','{}'), ('new','2026-09-24','{}','{}');
        """)
        governance_schema(db)
        rows = [("old", "Q", "SAME", "real_estate"), ("old", "Q", "MOVED", "real_estate"), ("old", "Q", "GONE", "real_estate"),
                ("new", "Q", "SAME", "real_estate"), ("new", "Q", "MOVED", "industrials")]
        db.executemany("INSERT INTO listed_symbol VALUES(?,?,?,'n','equity_candidate','s','2.1.0',?,'provisional','{}')", rows)
        db.execute("INSERT INTO classification_change_batch VALUES('b1','h','old','2.1.0','user','t','2026-09-16','applied')")
        for ticker in ("SAME", "MOVED", "GONE"):
            db.execute("INSERT INTO listing_classification_override VALUES('old','Q',?,'equity_candidate',"
                       "'consumer_discretionary.services_housing.education','approved_provisional','b1','2026-09-16')", (ticker,))
        db.commit()
        return db

    def test_carry_forward_reapplies_only_when_base_is_unchanged(self):
        db = self._carry_db()
        result = carry_forward_overrides(db, "new")
        self.assertEqual(result["carried"], 1)
        self.assertEqual([row["ticker"] for row in result["base_changed_needs_review"]], ["MOVED"])
        self.assertEqual([row["ticker"] for row in result["listing_missing"]], ["GONE"])
        effective = dict(db.execute("SELECT ticker,node_id FROM effective_listed_symbol WHERE snapshot_id='new'").fetchall())
        self.assertEqual(effective["SAME"], "consumer_discretionary.services_housing.education")
        self.assertEqual(effective["MOVED"], "industrials")  # not overwritten blindly
        event = db.execute("SELECT after_json FROM classification_change_event WHERE batch_id=?", (result["batch_id"],)).fetchone()
        self.assertEqual(json.loads(event[0])["carried_from_batch"], "b1")

    def test_carry_forward_keeps_approval_when_the_base_became_unknown(self):
        db = self._carry_db()
        db.execute("UPDATE listed_symbol SET node_id=NULL WHERE snapshot_id='new' AND ticker='MOVED'")
        result = carry_forward_overrides(db, "new")
        self.assertEqual(result["carried"], 2)
        self.assertEqual(result["base_changed_needs_review"], [])

    def test_carry_forward_keeps_a_confirmation_of_the_base_node(self):
        # 2026-11-18: an owner's confirmation keeps the base node and only raises its status to
        # approved_provisional. The new snapshot's base saying the same node is not enough: without the
        # carried override the status falls back to provisional and the review desk reopens the item.
        db = self._carry_db()
        db.executemany("INSERT INTO listed_symbol VALUES(?,'Q','CONF','n','equity_candidate','s','2.1.0','real_estate','provisional','{}')",
                       [("old",), ("new",)])
        db.execute("INSERT INTO listing_classification_override VALUES('old','Q','CONF','equity_candidate',"
                   "'real_estate','approved_provisional','b1','2026-09-17')")
        result = carry_forward_overrides(db, "new")
        self.assertEqual(result["carried"], 2)  # SAME and CONF
        status = db.execute("SELECT status FROM effective_listed_symbol WHERE snapshot_id='new' AND ticker='CONF'").fetchone()[0]
        self.assertEqual(status, "approved_provisional")
        self.assertEqual(carry_forward_overrides(db, "new")["carried"], 0)

    def test_carry_forward_skips_when_the_base_already_says_the_same_with_the_same_status(self):
        db = self._carry_db()
        db.executemany("INSERT INTO listed_symbol VALUES(?,'Q','BASE','n','equity_candidate','s','2.1.0','real_estate',?,'{}')",
                       [("old", "provisional"), ("new", "approved_provisional")])
        db.execute("INSERT INTO listing_classification_override VALUES('old','Q','BASE','equity_candidate',"
                   "'real_estate','approved_provisional','b1','2026-09-17')")
        result = carry_forward_overrides(db, "new")
        self.assertEqual(result["carried"], 1)  # SAME only
        self.assertEqual(result["already_current"], 1)

    def _approved_listing(self, db, ticker, *, approved, old_base, new_base, new_type="equity_candidate"):
        db.executemany("INSERT INTO listed_symbol VALUES(?,'N',?,'n',?,'s','2.1.0',?,'provisional','{}')",
                       [("old", ticker, "equity_candidate", old_base), ("new", ticker, new_type, new_base)])
        db.execute("INSERT INTO listing_classification_override VALUES('old','N',?,'equity_candidate',?,"
                   "'approved_provisional','b1','2026-09-17')", (ticker, approved))

    def test_carry_forward_keeps_approval_when_the_base_moved_to_the_approved_node(self):
        # 2026-12-22, NTZ: the base was unknown, the owner chose a node, and the next snapshot's base said that
        # same node as provisional. New data that agrees with the owner is no reason to ask the owner again.
        home = "consumer_discretionary.goods_retail.goods.home"
        for old_base in (None, "industrials"):
            with self.subTest(old_base=old_base):
                db = self._carry_db()
                self._approved_listing(db, "NTZ", approved=home, old_base=old_base, new_base=home)
                result = carry_forward_overrides(db, "new")
                self.assertEqual([row["ticker"] for row in result["base_changed_needs_review"]], ["MOVED"])
                self.assertEqual(result["carried"], 2)  # SAME and NTZ
                effective = "SELECT node_id,status FROM effective_listed_symbol WHERE snapshot_id='new' AND ticker='NTZ'"
                self.assertEqual(tuple(db.execute(effective).fetchone()), (home, "approved_provisional"))
                self.assertEqual(carry_forward_overrides(db, "new")["carried"], 0)
                rollback_batch(db, result["batch_id"], "tester")
                self.assertEqual(tuple(db.execute(effective).fetchone()), (home, "provisional"))

    def test_carry_forward_reopens_when_the_base_moved_to_another_node(self):
        # 2026-12-22, CAPS: the new base is neither what the owner saw nor what the owner approved.
        db = self._carry_db()
        specialty = "consumer_discretionary.goods_retail.retail.specialty"
        self._approved_listing(db, "CAPS", approved="industrials.business_services", old_base=None, new_base=specialty)
        result = carry_forward_overrides(db, "new")
        self.assertEqual([(row["ticker"], row["new_base"]) for row in result["base_changed_needs_review"]],
                         [("CAPS", specialty), ("MOVED", "industrials")])

    def _caps_history(self, decisions, *, new_base, new_type="equity_candidate", batch="classification-owner-decision-{}-CAPS"):
        """One listing decided on several nights: (base that night, node approved), oldest first."""
        db = self._carry_db()
        for number, (base, node) in enumerate(decisions):
            snapshot, batch_id, day = f"night{number}", batch.format(number), f"2026-12-{10 + number}"
            db.execute("INSERT INTO universe_snapshot VALUES(?,?,'{}','{}')", (snapshot, day))
            db.execute("INSERT INTO listed_symbol VALUES(?,'Q','CAPS','n','equity_candidate','s','2.1.0',?,'provisional','{}')",
                       (snapshot, base))
            db.execute("INSERT INTO classification_change_batch VALUES(?,'h',?,'2.1.0','owner','t',?,'applied')",
                       (batch_id, snapshot, day))
            db.execute("INSERT INTO listing_classification_override VALUES(?,'Q','CAPS','equity_candidate',?,"
                       "'approved_provisional',?,?)", (snapshot, node, batch_id, day))
        db.execute("INSERT INTO listed_symbol VALUES('new','Q','CAPS','n',?,'s','2.1.0',?,'provisional','{}')", (new_type, new_base))
        return db

    RETAIL, MEDICINES = "consumer_discretionary.goods_retail.retail.specialty", "healthcare.therapeutics.medicines"
    BUSINESS, PRODUCTS = "industrials.business_services", "industrials.capital_goods.construction.products"

    def test_carry_forward_keeps_the_owners_answer_when_the_base_returns_to_one_the_owner_rejected(self):
        # 2027-01-02, CAPS: the directory flips between retail and medicines; the owner had turned down both, and was
        # asked again at every flip (seven answers in December).
        db = self._caps_history([(self.MEDICINES, self.BUSINESS), (self.RETAIL, self.PRODUCTS)], new_base=self.MEDICINES)
        result = carry_forward_overrides(db, "new")
        self.assertEqual([row["ticker"] for row in result["base_changed_needs_review"]], ["MOVED"])
        effective = "SELECT node_id,status FROM effective_listed_symbol WHERE snapshot_id='new' AND ticker='CAPS'"
        self.assertEqual(tuple(db.execute(effective).fetchone()), (self.PRODUCTS, "approved_provisional"))  # the last answer
        rollback_batch(db, result["batch_id"], "tester")
        self.assertEqual(tuple(db.execute(effective).fetchone()), (self.MEDICINES, "provisional"))

    def test_carry_forward_still_asks_when_the_owner_did_not_reject_that_base(self):
        rejected = [(self.MEDICINES, self.BUSINESS), (self.RETAIL, self.PRODUCTS)]
        cases = {
            "a base never seen": dict(decisions=rejected, new_base="materials.resources.construction"),
            "a base the owner once confirmed": dict(
                decisions=[(self.MEDICINES, self.MEDICINES), (self.RETAIL, self.PRODUCTS)], new_base=self.MEDICINES),
            "rejected first, confirmed later": dict(
                decisions=[(self.MEDICINES, self.BUSINESS), (self.MEDICINES, self.MEDICINES), (self.RETAIL, self.PRODUCTS)],
                new_base=self.MEDICINES),
            "another instrument type": dict(decisions=rejected, new_base=self.MEDICINES, new_type="fund_candidate"),
            "approved by the sources, not by the owner": dict(
                decisions=rejected, new_base=self.MEDICINES, batch="classification-auto-{}"),
        }
        for name, case in cases.items():
            with self.subTest(name):
                result = carry_forward_overrides(self._caps_history(**case), "new")
                self.assertEqual([row["ticker"] for row in result["base_changed_needs_review"]], ["CAPS", "MOVED"])

    def test_carry_forward_ignores_a_rejection_that_was_rolled_back(self):
        db = self._caps_history([(self.MEDICINES, self.BUSINESS), (self.RETAIL, self.PRODUCTS)], new_base=self.MEDICINES)
        db.execute("UPDATE classification_change_batch SET status='rolled_back' WHERE batch_id LIKE '%-0-CAPS'")
        result = carry_forward_overrides(db, "new")
        self.assertEqual([row["ticker"] for row in result["base_changed_needs_review"]], ["CAPS", "MOVED"])

    def test_carry_forward_keeps_approval_when_the_base_moved_to_a_broader_node_above_it(self):
        # 2026-12-23, AATD: approved as biotech, then the base became "medicines", the group biotech belongs to. That
        # says less than the owner, not something else.
        medicines = "healthcare.therapeutics.medicines"
        db = self._carry_db()
        self._approved_listing(db, "AATD", approved=medicines + ".biotech", old_base=None, new_base=medicines)
        self._approved_listing(db, "DEEP", approved=medicines, old_base=None, new_base=medicines + ".pharma")  # says more
        self._approved_listing(db, "NAME", approved="technology.hardware_services", old_base=None,
                               new_base="technology.hardware")  # a similar name is not a node above
        self._approved_listing(db, "FUND", approved="financials.markets", old_base=None, new_base="financials",
                               new_type="fund_candidate")
        result = carry_forward_overrides(db, "new")
        self.assertEqual(sorted(row["ticker"] for row in result["base_changed_needs_review"]),
                         ["DEEP", "FUND", "MOVED", "NAME"])
        effective = "SELECT node_id,status FROM effective_listed_symbol WHERE snapshot_id='new' AND ticker='AATD'"
        self.assertEqual(tuple(db.execute(effective).fetchone()), (medicines + ".biotech", "approved_provisional"))
        rollback_batch(db, result["batch_id"], "tester")
        self.assertEqual(tuple(db.execute(effective).fetchone()), (medicines, "provisional"))

    def test_carry_forward_reopens_when_the_instrument_type_changed_with_the_approved_node(self):
        db = self._carry_db()
        self._approved_listing(db, "TYPE", approved="financials", old_base=None, new_base="financials",
                               new_type="fund_candidate")
        result = carry_forward_overrides(db, "new")
        self.assertEqual([row["ticker"] for row in result["base_changed_needs_review"]], ["TYPE", "MOVED"])

    def test_carry_forward_is_idempotent_and_reversible(self):
        db = self._carry_db()
        first = carry_forward_overrides(db, "new")
        second = carry_forward_overrides(db, "new")
        self.assertEqual(second["carried"], 0)
        self.assertEqual(second["already_current"], 1)
        rollback_batch(db, first["batch_id"], "tester")
        node = db.execute("SELECT node_id FROM effective_listed_symbol WHERE snapshot_id='new' AND ticker='SAME'").fetchone()[0]
        self.assertEqual(node, "real_estate")

    def test_tampered_batch_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); job = root / "job"; out = root / "batch"; job.mkdir()
            tax = taxonomy()[0]
            for name, value in (("input.json", {"snapshot_id": "s", "taxonomy_sha256": digest(tax), "symbols": 1}),
                                ("state.json", {"status": "finished_with_review_required"}),
                                ("proposals.json", [self.proposal()])):
                (job / name).write_text(json.dumps(value), encoding="utf-8")
            prepare_batch(job, out)
            (out / "changes.json").write_text("[]", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                validate_batch(out)


if __name__ == "__main__":
    unittest.main()
