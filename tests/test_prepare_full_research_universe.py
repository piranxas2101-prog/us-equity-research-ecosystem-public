from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import prepare_full_research_universe as prepare_module
from prepare_full_research_universe import build_route_manifest


class PrepareFullResearchUniverseTests(unittest.TestCase):
    def test_route_manifest_reconciles_every_listed_symbol(self) -> None:
        routes = {
            "ABC": {"ticker": "ABC", "instrument_type": "equity_candidate",
                    "research_route": "company_fundamental_research",
                    "company_fundamental_eligible": True,
                    "sec_eligibility_ticker": "ABC"},
            "ETF": {"ticker": "ETF", "instrument_type": "etf",
                    "research_route": "fund_or_etp_observation",
                    "company_fundamental_eligible": False},
        }
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "routes.json"
            payload = build_route_manifest(
                routes=routes, snapshot_id="dated", eligible_symbols=["ABC"], output_path=output
            )
            stored = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(payload["listed_symbol_count"], 2)
        self.assertEqual(payload["instrument_observation_route_count"], 1)
        self.assertEqual(stored["snapshot_id"], "dated")

    def test_route_manifest_blocks_company_count_mismatch(self) -> None:
        routes = {
            "ABC": {"ticker": "ABC", "instrument_type": "equity_candidate",
                    "research_route": "company_fundamental_research",
                    "company_fundamental_eligible": True},
        }
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "reconciliation failed"):
                build_route_manifest(
                    routes=routes, snapshot_id="dated", eligible_symbols=["ABC", "XYZ"],
                    output_path=Path(temp) / "routes.json",
                )


class SecEvidenceSwitchTests(unittest.TestCase):
    def run_with(self, settings, **mocked):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(prepare_module.sec_evidence_refresh, "refresh", **mocked) as refresh:
            root = Path(temp)
            (root / "scanner_config.json").write_text(json.dumps({"universe": settings}), encoding="utf-8")
            return prepare_module.refresh_sec_evidence(root), refresh

    def test_on_in_the_project_config_with_its_limit(self) -> None:
        """Owner 2026-12-28: «Ναι, άναψέ τη»; at most 200 requests a night."""
        config = json.loads((prepare_module.ROOT / "scanner_config.json").read_text(encoding="utf-8-sig"))
        _, refresh = self.run_with(config["universe"], return_value={"status": "finished"})
        self.assertEqual(refresh.call_args.kwargs, {"max_requests": 200})

    def test_off_when_missing_or_not_true(self) -> None:
        for settings in ({}, {"sec_evidence_refresh": {"enabled": False, "max_requests": 200}}):
            result, refresh = self.run_with(settings)
            self.assertEqual(result, {"status": "off"})
            refresh.assert_not_called()

    def test_on_passes_the_budget_and_a_failure_is_reported(self) -> None:
        settings = {"sec_evidence_refresh": {"enabled": True, "max_requests": 50}}
        _, refresh = self.run_with(settings, return_value={"status": "finished"})
        self.assertEqual(refresh.call_args.kwargs, {"max_requests": 50})
        result, _ = self.run_with(settings, side_effect=OSError("x"))
        self.assertEqual((result["status"], result["error_type"]), ("failed", "OSError"))


if __name__ == "__main__":
    unittest.main()
