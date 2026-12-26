"""Tests for the bounded SEC evidence refresh and the filing-history signals it stores."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from research_registry import babis_sec_catalog as catalog
from research_registry import classification_reassessment as r
from research_registry import sec_evidence_refresh as refresh

NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


def submission(forms, items=None, older=(), **extra):
    data = {"cik": "0000000001", "name": "X", "sic": "6770", "entityType": "operating", "tickers": ["X"],
            "filings": {"recent": {"form": list(forms), "items": list(items or [""] * len(forms))}, "files": list(older)}}
    data.update(extra)
    return data


def history(*args, **kwargs):
    return catalog.filing_history(submission(*args, **kwargs))


OPEN_SHELL = ("10-Q", "8-K", "424B4", "EFFECT", "S-1")


class FilingHistoryTests(unittest.TestCase):
    def test_summary_keeps_forms_and_the_shell_exit_items(self):
        self.assertEqual(history(("8-K", "S-1", "8-K"), ("1.01,5.06", "", "8.01")),
                         {"complete": True, "forms": ["8-K", "S-1"], "shell_exit_8k": True})

    def test_older_pages_mean_the_history_is_not_complete(self):
        self.assertFalse(history(OPEN_SHELL, older=[{"name": "more.json"}])["complete"])

    def test_missing_or_malformed_history_is_unknown(self):
        self.assertIsNone(catalog.filing_history({}))
        self.assertIsNone(catalog.filing_history({"filings": {"recent": {"form": ["8-K"]}, "files": []}}))
        self.assertIsNone(catalog.filing_history({"filings": {"recent": {"form": ["8-K"], "items": []}, "files": []}}))
        self.assertIsNone(catalog.filing_history({"filings": {"recent": {"form": ["8-K"], "items": [""]}}}))


class SpacSecondSignalTests(unittest.TestCase):
    @staticmethod
    def decide(name, sic, filings, profile=None, **extra):
        return r.instrument_decision({"name": name}, {"sic": sic, "filings": filings, "observed_at": r.now(), **extra}, profile)

    def test_blank_check_code_and_open_shell_history(self):
        self.assertEqual(self.decide("Churchill Capital Corp XIII", "6770", history(OPEN_SHELL)),
                         ("spac", "sic_6770_and_open_shell_filings"))

    def test_target_sic_needs_spac_name_open_history_and_merger_document(self):
        name = "Plum Acquisition Corp. IV"
        self.assertEqual(self.decide(name, "4911", history(OPEN_SHELL + ("425",))),
                         ("spac", "name_and_merger_in_open_shell_filings"))
        self.assertEqual(self.decide(name, "4911", history(OPEN_SHELL)), (None, "probable_spac_needs_second_signal"))

    def test_an_old_filing_list_does_not_prove_an_open_shell(self):
        old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
        for observed_at in (old, None):
            self.assertEqual(self.decide("Plain Holdings", "6770", history(OPEN_SHELL), observed_at=observed_at),
                             (None, "sic_6770_without_name_signal"))

    def test_a_finished_merger_is_not_an_open_shell(self):
        done = history(OPEN_SHELL + ("8-K",), ("",) * 5 + ("2.01,5.06",))
        self.assertEqual(self.decide("New Operating Corp", "6770", done), (None, "sic_6770_without_name_signal"))

    def test_foreign_filers_and_incomplete_or_unknown_history_stay_unknown(self):
        for filings in (history(OPEN_SHELL + ("6-K",)), history(OPEN_SHELL + ("20-F",)),
                        history(OPEN_SHELL, older=[{"name": "p"}]), history(("8-K", "S-1")), None):
            self.assertEqual(self.decide("Plain Holdings", "6770", filings), (None, "sic_6770_without_name_signal"))

    def test_fund_reports_are_an_official_fund_signal_but_n2_alone_is_not(self):
        name = "Ives Ultra AI Opportunities Inc."
        self.assertEqual(self.decide(name, "", history(("N-CSRS", "NPORT-P", "N-2"))),
                         ("fund_candidate", "fund_signals_2_of_3"))
        self.assertIsNone(self.decide(name, "", history(("N-2", "10-K")))[0])  # a BDC files N-2 and 10-K
        self.assertIsNone(self.decide("Acme Industries", "", history(("N-CSRS",)))[0])

    def test_a_former_fund_that_files_company_reports_is_not_a_fund(self):
        filings = history(("10-K", "10-Q", "N-CSR", "NPORT-P"))  # NXDT: a closed-end fund until 2022, now a REIT
        self.assertIsNone(self.decide("NexPoint Diversified Real Estate Trust", "6798", filings)[0])


def evidence_file(folder, records):
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "sec_evidence.sqlite3")
    db.execute("CREATE TABLE evidence(cik TEXT PRIMARY KEY,payload TEXT NOT NULL)")
    for cik, tickers, days in records:
        payload = {"status": "ok", "observed_at": (NOW - timedelta(days=days)).isoformat(),
                   "data": {"cik": cik, "sic": "7372", "tickers": tickers}}
        db.execute("INSERT INTO evidence VALUES(?,?)", (cik, json.dumps(payload)))
    db.commit(); db.close()


class SelectionTests(unittest.TestCase):
    IDENTITIES = {"fields": ["cik", "name", "ticker", "exchange"], "data": [
        [1, "New", "NEW", "Q"], [2, "Known", "KNWN", "Q"], [3, "Desk", "DESK", "Q"], [4, "Class", "CLS-B", "N"],
        [5, "Renamed", "RNMD", "Q"], [6, "Fund", "FUND", "Q"], [7, "Amb", "AMB", "Q"], [8, "Amb2", "AMB", "N"]]}

    def targets(self, stale_days=None):
        listings = [{"ticker": t, "venue_code": "Q", "name": t, "instrument_type": k} for t, k in (
            ("KNWN", "equity_candidate"), ("NEW", "equity_candidate"), ("DESK", "equity_candidate"),
            ("CLS.B", "equity_candidate"), ("RNMD", "adr_candidate"), ("FUND", "fund_candidate"),
            ("AMB", "equity_candidate"), ("NOID", "equity_candidate"))]
        secs = {}
        for cik, tickers, days in (("2", ["KNWN"], 97), ("3", ["DESK"], 97), ("4", ["CLS-B"], 97), ("5", ["OLD"], 97)):
            for ticker in tickers:
                secs[ticker] = {"cik": cik.zfill(10), "observed_at": (NOW - timedelta(days=days)).isoformat()}
        return refresh.select_targets(listings, secs, self.IDENTITIES, {("Q", "DESK")}, now=NOW, stale_days=stale_days)

    def test_desk_first_then_missing_and_renamed_but_not_known_or_ambiguous(self):
        targets, unidentified = self.targets()
        self.assertEqual([(t["ticker"], t["reason"]) for t in targets],
                         [("DESK", "open_desk_item"), ("NEW", "no_sec_record"), ("RNMD", "no_sec_record")])
        self.assertEqual(unidentified, ["AMB", "NOID"])

    def test_old_records_only_when_asked_and_last(self):
        targets, _ = self.targets(stale_days=90)
        self.assertEqual([t["ticker"] for t in targets][-2:], ["CLS.B", "KNWN"])

    def test_a_record_of_another_company_under_the_same_ticker_is_refreshed(self):
        secs = {"NEW": {"cik": "0000000099", "observed_at": NOW.isoformat()}}
        targets, _ = refresh.select_targets(
            [{"ticker": "NEW", "venue_code": "Q", "name": "New", "instrument_type": "equity_candidate"}],
            secs, self.IDENTITIES, set(), now=NOW)
        self.assertEqual(targets[0]["reason"], "record_of_other_company")


class FetchTests(unittest.TestCase):
    TARGETS = [{"ticker": f"T{i}", "venue_code": "Q", "cik": str(i), "reason": "no_sec_record"} for i in range(1, 9)]

    def fetch(self, responses, **kwargs):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(catalog.source_http, "load_env", side_effect=AssertionError(".env must not be read")), \
                mock.patch.object(catalog.source_http, "fetch_json", side_effect=responses) as http:
            result = refresh.fetch(self.TARGETS, Path(tmp), user_agent="test", interval=0, **kwargs)
            stored = r.load_sec(Path(tmp), extra=[Path(result["folder"]) / "sec_evidence.sqlite3"])
            return result, stored, http.call_count

    def test_budget_bounds_the_requests_and_evidence_is_readable(self):
        ok = [{"status": "ok", "data": submission(OPEN_SHELL, cik=str(i), tickers=[f"T{i}"])} for i in (1, 2)]
        result, stored, calls = self.fetch(ok, max_requests=2)
        self.assertEqual((calls, result["requests"], result["status"], result["left_for_next_run"]), (2, 2, "finished", 6))
        self.assertEqual(sorted(stored), ["T1", "T2"])
        self.assertEqual(stored["T1"]["filings"]["forms"], sorted(OPEN_SHELL))

    def test_no_network_stops_after_three_failures(self):
        result, stored, calls = self.fetch([{"status": "timeout_or_network"}] * 8, max_requests=8)
        self.assertEqual((calls, result["status"], stored), (3, "stopped:timeout_or_network", {}))

    def test_rate_limit_stops_at_once(self):
        result, _, calls = self.fetch([{"status": "rate_limited"}] * 8, max_requests=8)
        self.assertEqual((calls, result["status"]), (1, "stopped:rate_limited"))

    def test_one_unknown_company_does_not_stop_the_rest(self):
        responses = [{"status": "http_error"}] + [{"status": "ok", "data": submission(OPEN_SHELL)}] * 7
        result, _, calls = self.fetch(responses, max_requests=8)
        self.assertEqual((calls, result["status"]), (8, "finished"))


class CommandTests(unittest.TestCase):
    def test_a_stopped_run_is_not_a_success(self):
        for status, code in (("stopped:rate_limited", 1), ("finished", 0)):
            with mock.patch.object(refresh, "refresh", return_value={"status": status}), mock.patch("builtins.print"):
                self.assertEqual(refresh.main(["run"]), code)

    def test_preview_refuses_a_missing_evidence_file(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            refresh.main(["preview", "--evidence", "no-such-file.sqlite3"])


class LookupTests(unittest.TestCase):
    def test_share_class_is_found_under_the_sec_spelling(self):
        self.assertEqual(r.sec_record({"BF-B": {"sic": "2080"}}, "BF.B"), {"sic": "2080"})
        self.assertIsNone(r.sec_record({"BFB": {"sic": "1"}}, "BF.B"))


if __name__ == "__main__":
    unittest.main()
