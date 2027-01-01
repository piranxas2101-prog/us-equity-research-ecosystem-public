"""Sector packets: a sentence is not a figure, and a rule's minimum is not a bank's ratio (owner's yes 2026-12-29)."""
from __future__ import annotations

import unittest

import filing_business_description as fbd
import filing_sector_text as fst
from sector_context_handoff import build_from_profile
import sector_evidence_sec as se

OWN = (
    "Regions' CET1 ratio at December 31, 2025 was estimated to be 10.89%.",
    "The Company also had a Tier 1 leverage ratio of 12.39% and a tangible equity ratio of 10.86%.",
    "As of December 31, 2025, the Bank was well-capitalized for regulatory capital purposes, with a total risk-based capital "
    "ratio of 13.67% and a common equity tier 1 capital ratio of 12.47%.",
    "The Company's capital also remained strong, with Common Equity Tier 1 capital of 12.7% as of December 31, 2025, exceeding "
    "the regulatory standards for \"well-capitalized\" institutions.",
)
RULE = (
    "The required minimum leverage ratio for all banks is 4%.",
    "At December 31, 2025, the adequately-capitalized minimums were a 7.0% Common Equity Tier 1 Risk-Based Capital ratio.",
    "In addition, the Bank is also subject to a leverage ratio of 4%.",
    "At December 31, 2025, our common equity Tier 1 risk-based capital ratio exceeded 6.50% and our leverage ratio exceeded 5.00%.",
    "The financial covenant requires us to maintain a total leverage ratio of less than or equal to 3.75:1.00.",
    "Our stockholders' equity ($628 million at December 31, 2025) relative to total assets denotes a high leverage ratio.",
    "To be adequately capitalized, the Bank has a common equity Tier 1 capital ratio of 4.5% or more.",
)


def packet(kpis: dict, node: str = "financials.banking_credit") -> dict:
    sources = [{"source_id": "s", "provider": "sec_10k", "as_of": "2026-02-01", "evidence_label": "issuer_management_claim"}]
    fields = ("value_chain_position", "revenue_drivers", "cost_drivers", "competitive_position", "industry_risks",
              "company_specific_risks", "catalysts")
    evidence = {"business_model": "A bank.", "sector_kpis": kpis, "source_references": sources,
                "peer_group": [{"ticker": "X"}], **{f: [{"text": "t"}] for f in fields},
                "claim_sources": {f: ["s"] for f in ("business_model", "sector_kpis", "peer_group", *fields)}}
    profile = {"profile_id": "p", "snapshot_id": "s1", "ticker": "ABC", "venue_code": "Q", "taxonomy_node": node,
               "status": "identity_only", "source_references": [], "unknown_fields": []}
    return build_from_profile(profile, "run", evidence)


SENTENCE = {"statements": [{"text": "Our net interest margin was 3.2%."}], "basis": "issuer_management_claim"}


class SectorPacketCleanupTests(unittest.TestCase):
    def test_only_the_companys_own_ratio_is_kept(self):
        for text in OWN:
            self.assertTrue(fst.states_own_ratio(text), text)
        for text in RULE:
            self.assertFalse(fst.states_own_ratio(text), text)

    def test_the_extractor_goes_on_to_the_own_ratio(self):
        found = fst.kpi_sentences([("Item 1", text) for text in (*RULE, OWN[0])])
        self.assertEqual([s["text"] for s in found["capital_ratios"]], [OWN[0]])

    def test_stored_sentences_are_filtered_without_a_new_download(self):
        def described(*texts):
            return {"cik": 1, "accession": "a", "sentences": ["A bank."], "filing_date": "2026-02-01", "url": "u",
                    "form": "10-K", "document_sha256": "h",
                    "evidence": {"kpis": {"capital_ratios": [{"text": t} for t in texts], "churn": [{"text": "churn 5%"}]}}}

        kpis = fbd.as_evidence(described(RULE[0], OWN[0]), ["capital_ratios", "churn"])["sector_kpis"]
        self.assertEqual([s["text"] for s in kpis["capital_ratios"]["statements"]], [OWN[0]])
        self.assertIn("churn", kpis)
        self.assertNotIn("sector_kpis", fbd.as_evidence(described(RULE[0]), ["capital_ratios"]))
        self.assertEqual(fst.EXTRACTOR_VERSION, "filing-sector-text.v1")  # a new version downloads every 10-K again

    def test_sentences_alone_do_not_make_a_packet_adequate(self):
        text = packet({"net_interest_margin": SENTENCE})
        self.assertEqual(text["sector_kpi_counts"], {"numeric": 0, "text_only": 1})
        self.assertEqual(text["evidence_tier"], "partial")
        self.assertNotIn("sector_kpis.net_interest_margin", text["unknown_fields"])  # it stays as description
        figure = packet({"net_interest_margin": {"value": 3.2, "basis": "fact_source_reported"}})
        self.assertEqual((figure["sector_kpi_counts"]["numeric"], figure["evidence_tier"]), (1, "adequate"))

    def test_every_field_answered_by_words_is_not_complete(self):
        names = packet({})["required_sector_kpis"]
        self.assertEqual(packet({name: SENTENCE for name in names})["evidence_tier"], "partial")

    def test_a_dollar_level_says_it_is_not_for_ranking(self):
        from datetime import date

        def fact(val, start=None):
            return {"end": "2025-12-31", "val": val, "form": "10-K", "filed": "2026-02-01", "accn": "A",
                    **({"start": start} if start else {})}

        doc = {"facts": {"us-gaap": {name: {"units": {"USD": rows}} for name, rows in {
            "RevenueRemainingPerformanceObligation": [fact(100.0)], "ShareBasedCompensation": [fact(5.0, "2025-01-01")],
            "Revenues": [fact(50.0, "2025-01-01")]}.items()}}}
        kpis, _ = se.sector_kpis(doc, "technology", "software", date(2026, 6, 1))
        self.assertFalse(kpis["remaining_performance_obligations"]["comparable_across_companies"])
        self.assertTrue(kpis["stock_based_compensation_context"]["comparable_across_companies"])


if __name__ == "__main__":
    unittest.main()
