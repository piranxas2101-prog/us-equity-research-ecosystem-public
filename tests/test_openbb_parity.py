from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "openbb_parity.py"
spec = importlib.util.spec_from_file_location("openbb_parity", SCRIPT)
assert spec and spec.loader
parity = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = parity
spec.loader.exec_module(parity)


def _snap(symbols: dict) -> dict:
    return {"openbb_version": "x", "taken_at": "t", "symbols": symbols}


class CompareTests(unittest.TestCase):
    def test_compare_flags_known_to_missing(self):
        old = _snap({"ABC": {"share_statistics": {"short_percent_of_float": 0.12}}})
        new = _snap({"ABC": {"share_statistics": {"short_percent_of_float": None}}})
        self.assertEqual({d["kind"] for d in parity.compare(old, new)}, {"known_to_missing"})

    def test_compare_flags_field_absent_in_new_as_known_to_missing(self):
        old = _snap({"ABC": {"share_statistics": {"short_percent_of_float": 0.12}}})
        new = _snap({"ABC": {"share_statistics": {}}})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "known_to_missing")

    def test_compare_flags_missing_to_known(self):
        old = _snap({"ABC": {"share_statistics": {"days_to_cover": None}}})
        new = _snap({"ABC": {"share_statistics": {"days_to_cover": 2.5}}})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "missing_to_known")

    def test_compare_flags_scale_x100(self):
        old = _snap({"ABC": {"share_statistics": {"short_percent_of_float": 0.12}}})
        new = _snap({"ABC": {"share_statistics": {"short_percent_of_float": 12.0}}})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "scale_x100")

    def test_compare_flags_count_drop_to_zero(self):
        old = _snap({"ABC": {"insider_trading": {"open_market_buy_count": 3}}})
        new = _snap({"ABC": {"insider_trading": {"open_market_buy_count": 0}}})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "count_drop_to_zero")

    def test_compare_within_tolerance_is_silent(self):
        old = _snap({"ABC": {"share_statistics": {"float_shares": 1_000_000.0}}})
        new = _snap({"ABC": {"share_statistics": {"float_shares": 1_010_000.0}}})
        self.assertEqual(parity.compare(old, new), [])

    def test_compare_flags_value_differs(self):
        old = _snap({"ABC": {"share_statistics": {"float_shares": 1_000_000.0}}})
        new = _snap({"ABC": {"share_statistics": {"float_shares": 2_000_000.0}}})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "value_differs")

    def test_compare_flags_new_error(self):
        old = _snap({"ABC": {"darkpool_otc": {"activity_ratio": 1.1}}})
        new = _snap({"ABC": {"darkpool_otc": {"error": "no command"}}})
        diffs = parity.compare(old, new)
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0]["kind"], "error_new")

    def test_compare_flags_fixed_error(self):
        old = _snap({"ABC": {"darkpool_otc": {"error": "boom"}}})
        new = _snap({"ABC": {"darkpool_otc": {"activity_ratio": 1.1}}})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "error_fixed")

    def test_compare_strings_exact_and_lists_as_sets(self):
        old = _snap({"ABC": {"insider_trading": {"latest_filing_date": "2026-11-01",
                                                 "recent_owner_names": ["A", "B"]}}})
        same = _snap({"ABC": {"insider_trading": {"latest_filing_date": "2026-11-01",
                                                  "recent_owner_names": ["B", "A"]}}})
        self.assertEqual(parity.compare(old, same), [])
        moved = _snap({"ABC": {"insider_trading": {"latest_filing_date": "2026-11-02",
                                                   "recent_owner_names": ["A", "B"]}}})
        self.assertEqual(parity.compare(old, moved)[0]["kind"], "value_differs")

    def test_compare_reports_symbol_only_in_new(self):
        old = _snap({})
        new = _snap({"ABC": {"share_statistics": {"float_shares": 1.0}}})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "new_only")

    def test_compare_marks_unsupported_openbb_history_as_expected(self):
        old = _snap({"ABC": {"history": {"rows": 300}}})
        new = _snap({"ABC": {"history": {"error": "ValueError: OpenBB provider 'yfinance' is not installed with "
                                                  "OpenBB 5 here; use the direct 'yfinance' market-data provider "
                                                  "instead."}}})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "error_expected")

    def test_compare_other_history_error_is_still_new(self):
        old = _snap({"ABC": {"history": {"rows": 300}}})
        new = _snap({"ABC": {"history": {"error": "KeyError: Date"}}})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "error_new")

    def test_compare_symbol_missing_in_new_is_reported(self):
        old = _snap({"ABC": {"share_statistics": {"float_shares": 1.0}}})
        new = _snap({})
        self.assertEqual(parity.compare(old, new)[0]["kind"], "error_new")


class ReportAndSymbolsTests(unittest.TestCase):
    def test_report_markdown_counts_kinds(self):
        old = _snap({"ABC": {"share_statistics": {"short_percent_of_float": 0.12}}})
        new = _snap({"ABC": {"share_statistics": {"short_percent_of_float": 12.0}}})
        text = parity.report_markdown(old, new, parity.compare(old, new))
        self.assertIn("scale_x100", text)
        self.assertIn("ABC", text)

    def test_read_symbols_from_shortlist_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shortlist.json"
            path.write_text(json.dumps({"shortlist": [{"ticker": "AAA"}, {"ticker": "BBB"}, {"ticker": "AAA"}]}),
                            encoding="utf-8")
            self.assertEqual(parity.read_symbols(path, limit=5), ["AAA", "BBB"])
            self.assertEqual(parity.read_symbols(path, limit=1), ["AAA"])

    def test_read_symbols_from_plain_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "symbols.json"
            path.write_text(json.dumps(["xyz", "QQQ"]), encoding="utf-8")
            self.assertEqual(parity.read_symbols(path, limit=10), ["XYZ", "QQQ"])


if __name__ == "__main__":
    unittest.main()
