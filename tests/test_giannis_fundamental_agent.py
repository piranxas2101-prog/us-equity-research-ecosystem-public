import copy
import unittest
import sqlite3
from pathlib import Path
import tempfile
from financial_evidence_packet import build_financial_evidence_packet, readiness_gate
from giannis_fundamental_agent import (
    analyze_financial_packet,
    load_financial_packet_from_control_plane,
    publish_fundamental_analysis_control_plane,
)
from research_information_flow import ObservationEnvelope, ResearchPacketRegistry
from research_workflow_orchestrator import publish_financial_evidence_control_plane
from sec_fundamental_ratios import MAX_PERIOD_AGE_DAYS

class GiannisFundamentalAgentTests(unittest.TestCase):
    def packet(self):
        facts = {field: {"value": value, "unit": "USD", "period_end": "2025-12-31", "accession": "a"}
                 for field, value in {"revenue": 100, "net_income": 10, "cash": 30,
                     "debt": 5, "operating_cash_flow": 12, "stockholders_equity": 50}.items()}
        packet = build_financial_evidence_packet(subject_id="sec:cik:1", ticker="ABC",
            sec_observation={"payload": {"fields": facts, "as_of": "2026-01-01"}})
        packet["readiness"] = readiness_gate(packet)
        return packet
    def test_emits_v2_packet_without_llm_or_technical_inputs(self):
        result = analyze_financial_packet(self.packet(), run_id="run-1", sector_context_packet_id="sector-1")
        self.assertEqual(result["schema"], "ecosystem.fundamental_analysis_packet.v2")
        self.assertEqual(result["balance_sheet_analysis"]["net_cash"], 25)
        self.assertEqual(result["llm_calls"], 0)
        self.assertFalse(result["technical_inputs_used"])
        self.assertTrue(result["claim_source_links"])

    def aged_packet(self, field, period_end, as_of="2026-12-31"):
        packet = self.packet()
        for name, fact in packet["values"].items():
            fact["period_end"] = period_end if name == field else "2026-09-30"
        packet["as_of"] = as_of
        packet["readiness"] = readiness_gate(packet)
        return packet

    def test_an_old_item_is_unknown_and_listed_with_its_date(self):
        packet = self.aged_packet("debt", "2010-06-30")
        before = copy.deepcopy(packet)
        result = analyze_financial_packet(packet, run_id="run-1")
        self.assertIsNone(result["balance_sheet_analysis"]["debt"])
        self.assertIsNone(result["balance_sheet_analysis"]["net_cash"])
        self.assertEqual(result["balance_sheet_analysis"]["cash"], 30)
        self.assertEqual(result["stale_items"], [{"field": "debt", "value": 5, "unit": "USD",
                                                  "period_end": "2010-06-30", "age_days": 6028}])
        self.assertIn({"field": "debt", "reason_code": "stale", "provider": "sec_edgar",
                       "period_end": "2010-06-30"}, result["unknown_fields"])
        self.assertNotIn("reported_debt", [link["claim"] for link in result["claim_source_links"]])
        self.assertEqual(packet, before)  # the evidence packet keeps the item

    def test_the_age_limit_itself_is_still_current(self):
        self.assertEqual(MAX_PERIOD_AGE_DAYS, 456)
        at_limit = analyze_financial_packet(self.aged_packet("debt", "2025-10-01"), run_id="run-1")
        self.assertEqual(at_limit["balance_sheet_analysis"]["net_cash"], 25)
        self.assertEqual(at_limit["stale_items"], [])
        over = analyze_financial_packet(self.aged_packet("debt", "2025-09-30"), run_id="run-1")
        self.assertIsNone(over["balance_sheet_analysis"]["net_cash"])

    def test_old_items_do_not_count_as_coverage(self):
        packet = self.aged_packet("debt", "2010-06-30")
        packet["values"]["cash"]["period_end"] = "2012-06-30"
        self.assertEqual(analyze_financial_packet(self.packet(), run_id="r")["confidence"], "medium")
        self.assertEqual(analyze_financial_packet(packet, run_id="r")["confidence"], "low")

    def test_an_item_without_a_period_is_not_judged(self):
        packet = self.aged_packet("debt", "2026-09-30")
        del packet["values"]["debt"]["period_end"]
        self.assertEqual(analyze_financial_packet(packet, run_id="r")["balance_sheet_analysis"]["net_cash"], 25)

    def test_consumes_financial_evidence_by_control_packet_id_and_publishes_handoff(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "flow.sqlite3"
            registry = ResearchPacketRegistry(db_path)
            financial = self.packet()
            observation = ObservationEnvelope.create(
                provider="sec", capability="company_facts", subject_id="sec:cik:1", ticker="ABC",
                payload_schema="test.v1", payload={"fields": financial["values"]},
                observed_at="2026-09-18T00:00:00+00:00", as_of="2026-01-01",
            )
            registry.put_observation(observation)
            registry_packet_id = registry.put_packet(
                financial["schema"], observation.subject_id, financial, [observation.observation_id]
            )
            source = publish_financial_evidence_control_plane(
                registry=registry, observation=observation, financial_packet=financial,
                registry_packet_id=registry_packet_id, readiness=financial["readiness"], run_id="run-1",
            )
            loaded, reference = load_financial_packet_from_control_plane(
                control_plane_db=db_path, control_packet_id=source["control_packet_id"]
            )
            self.assertEqual(loaded["ticker"], "ABC")
            self.assertEqual(reference["subject_id"], "sec:cik:1")
            analysis = analyze_financial_packet(loaded, run_id="run-1")
            first = publish_fundamental_analysis_control_plane(
                control_plane_db=db_path, analysis=analysis,
                input_control_packet_id=source["control_packet_id"], subject_id=reference["subject_id"],
            )
            repeated = publish_fundamental_analysis_control_plane(
                control_plane_db=db_path, analysis=analysis,
                input_control_packet_id=source["control_packet_id"], subject_id=reference["subject_id"],
            )
            self.assertEqual(first["status"], "completed")
            self.assertEqual(repeated["status"], "reused")
            self.assertEqual(first["control_packet_id"], repeated["control_packet_id"])
            db = sqlite3.connect(db_path)
            try:
                structured = db.execute(
                    "SELECT predicate,object_value_json,source_locator_json "
                    "FROM ecosystem_claim_semantics WHERE predicate='reported_net_cash'"
                ).fetchone()
                self.assertEqual(structured[0], "reported_net_cash")
                self.assertEqual(float(structured[1]), 25.0)
                self.assertIn(first["control_packet_id"], structured[2])
            finally:
                db.close()

if __name__ == "__main__": unittest.main()
