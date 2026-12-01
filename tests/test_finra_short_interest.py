"""FINRA short interest store and point-in-time factors (owner 2026-12-01, shadow only). No network."""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
import tempfile
import unittest

import finra_short_interest as fsi


def _api_row(symbol, settlement, short, previous=None, adv=1_000_000.0, dtc=2.0, change_pct=1.0,
             split=False, name="Microsoft Corporation Common S"):
    return {"symbol": symbol, "settlement_date": settlement, "current_short_position": short,
            "previous_short_position": previous, "avg_daily_volume": adv, "days_to_cover": dtc,
            "change_pct": change_pct, "revised": False, "stock_split": split, "issue_name": name}


def _row(settlement, short, dtc=2.0, change_pct=1.0, split=False, name="Microsoft Corporation"):
    return [settlement, short, None, 1_000_000.0, dtc, change_pct, False, split, name]


class AvailabilityTests(unittest.TestCase):
    def test_available_on_counts_business_days(self):
        self.assertEqual(fsi.available_on(date(2026, 11, 13)), date(2026, 11, 25))
        self.assertEqual(fsi.available_on(date(2026, 10, 30)), date(2026, 11, 11))


class FactorTests(unittest.TestCase):
    ROWS = [_row("2026-10-30", 60_941_334.0, dtc=2.73, change_pct=-7.21),
            _row("2026-11-13", 66_905_913.0, dtc=2.25, change_pct=9.79)]

    def test_factors_respect_availability(self):
        before = fsi.factors(self.ROWS, date(2026, 11, 24), 7.43e9)
        self.assertEqual(before["settlement_date"], "2026-10-30")
        self.assertEqual(before["days_to_cover"], 2.73)
        after = fsi.factors(self.ROWS, date(2026, 11, 25), 7.43e9)
        self.assertEqual(after["settlement_date"], "2026-11-13")

    def test_factors_values(self):
        out = fsi.factors(self.ROWS, date(2026, 12, 1), 7.43e9)
        self.assertAlmostEqual(out["short_interest_pct_shares"], 66_905_913.0 / 7.43e9)
        self.assertEqual(out["days_to_cover"], 2.25)
        self.assertAlmostEqual(out["short_interest_change_pct"], 0.0979)

    def test_factors_unknown_without_report_or_stale(self):
        none = fsi.factors(self.ROWS, date(2026, 11, 1), 7.43e9)  # 10-30 not yet available
        self.assertTrue(all(none[k] is None for k in fsi.FACTOR_NAMES))
        stale = fsi.factors(self.ROWS, date(2027, 1, 15), 7.43e9)  # newest available report > 35 days old
        self.assertTrue(all(stale[k] is None for k in fsi.FACTOR_NAMES))
        self.assertTrue(all(fsi.factors(None, date(2026, 12, 1), 1.0)[k] is None for k in fsi.FACTOR_NAMES))

    def test_factors_split_report_unknown(self):
        rows = [_row("2026-11-13", 5.0, split=True)]
        out = fsi.factors(rows, date(2026, 12, 1), 100.0)
        self.assertTrue(all(out[k] is None for k in fsi.FACTOR_NAMES))

    def test_factors_shares_unknown_only_pct_unknown(self):
        out = fsi.factors(self.ROWS, date(2026, 12, 1), None)
        self.assertIsNone(out["short_interest_pct_shares"])
        self.assertEqual(out["days_to_cover"], 2.25)

    def test_rows_of_another_issuer_dropped(self):
        rows = [_row("2022-01-14", 9.0, name="Old Company Inc"), _row("2026-11-13", 5.0, name="Microsoft Corp")]
        self.assertEqual([r[0] for r in fsi.same_issuer(rows)], ["2026-11-13"])
        out = fsi.factors(rows, date(2022, 2, 15), 100.0)
        self.assertIsNone(out["days_to_cover"])


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Path(self.tmp.name) / "short_interest.json.gz"
        self.now = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)

    def test_sync_merges_and_sets_fetched_at(self):
        def fetch(symbols):
            return [_api_row("MSFT", "2026-11-13", 66.0), _api_row("MSFT", "2026-10-30", 60.0)]
        result = fsi.sync(fetch, ["MSFT"], self.store, now=self.now, pause=0)
        self.assertEqual(result["fetched"], 1)
        store = fsi.load(self.store)
        self.assertEqual([r[0] for r in store.rows("MSFT")], ["2026-10-30", "2026-11-13"])
        self.assertEqual(store.fetched_at("MSFT"), self.now.isoformat(timespec="seconds"))
        self.assertEqual(store.newest_settlement, "2026-11-13")

    def test_sync_failed_chunk_keeps_old_rows(self):
        fsi.sync(lambda s: [_api_row("MSFT", "2026-10-30", 60.0)], ["MSFT"], self.store, now=self.now, pause=0)

        def broken(symbols):
            raise RuntimeError("FINRA 503")
        later = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)
        result = fsi.sync(broken, ["MSFT"], self.store, now=later, pause=0)
        self.assertEqual(result["failed"], ["MSFT"])
        store = fsi.load(self.store)
        self.assertEqual(len(store.rows("MSFT")), 1)
        self.assertEqual(store.fetched_at("MSFT"), self.now.isoformat(timespec="seconds"))

    def test_sync_symbol_without_rows_is_fetched_but_empty(self):
        result = fsi.sync(lambda s: [], ["ZZZZ"], self.store, now=self.now, pause=0)
        self.assertEqual(result["fetched"], 1)
        store = fsi.load(self.store)
        self.assertEqual(store.rows("ZZZZ"), [])
        self.assertIsNotNone(store.fetched_at("ZZZZ"))

    def test_sync_maps_alnum_symbol_back(self):
        seen = []

        def fetch(symbols):
            seen.extend(symbols)
            return [_api_row("BRKB", "2026-11-13", 7.0, name="Berkshire Hathaway Inc")]
        fsi.sync(fetch, ["BRK.B"], self.store, now=self.now, pause=0)
        self.assertEqual(seen, ["BRKB"])
        self.assertEqual(len(fsi.load(self.store).rows("BRK.B")), 1)

    def test_sync_stops_at_budget(self):
        clock = iter([0.0, 0.0, 1000.0, 1000.0, 1000.0])
        result = fsi.sync(lambda s: [], [f"S{i}" for i in range(250)], self.store, now=self.now, pause=0,
                          budget_seconds=600, chunk=100, timer=lambda: next(clock))
        self.assertTrue(result["stopped_by_budget"])
        self.assertEqual(result["fetched"], 100)

    def test_load_missing_store_is_empty(self):
        store = fsi.load(self.store)
        self.assertIsNone(store.newest_settlement)
        self.assertEqual(store.rows("MSFT"), [])
        self.assertIsNone(store.fetched_at("MSFT"))


class AnnotateAndNightlyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / "cache" / "finra_short" / "short_interest.json.gz"
        rows = lambda: [_api_row("MSFT", "2026-11-13", 66_905_913.0, dtc=2.25, change_pct=9.79)]  # noqa: E731
        fsi.sync(lambda s: rows() if "MSFT" in s else [], ["MSFT"], self.store_path,
                 now=datetime(2026, 11, 26, 3, 0, tzinfo=timezone.utc), pause=0)
        fsi.sync(lambda s: [_api_row("OLD", "2026-10-30", 5.0, name="Old Co")], ["OLD"], self.store_path,
                 now=datetime(2026, 11, 20, 3, 0, tzinfo=timezone.utc), pause=0)  # before 11-13's availability

    def test_annotate_sets_factors(self):
        rows = [{"ticker": "MSFT", "shares_outstanding": 7.43e9}]
        known = fsi.annotate(rows, fsi.load(self.store_path), today=date(2026, 12, 1))
        self.assertEqual(known, 1)
        tag = rows[0]["finra_short"]
        self.assertEqual(tag["as_of"], "2026-12-01")
        self.assertEqual(tag["settlement_date"], "2026-11-13")
        self.assertEqual(tag["days_to_cover"], 2.25)
        self.assertAlmostEqual(tag["short_interest_pct_shares"], 66_905_913.0 / 7.43e9)

    def test_annotate_pending_symbol_unknown(self):
        rows = [{"ticker": "OLD", "shares_outstanding": 100.0}]
        self.assertEqual(fsi.annotate(rows, fsi.load(self.store_path), today=date(2026, 12, 1)), 0)
        self.assertTrue(all(rows[0]["finra_short"][k] is None for k in fsi.FACTOR_NAMES))
        self.assertTrue(rows[0]["finra_short"]["pending"])

    def test_annotate_missing_store_all_unknown(self):
        rows = [{"ticker": "MSFT", "shares_outstanding": 7.43e9}]
        self.assertEqual(fsi.annotate(rows, fsi.load(self.root / "none.json.gz"), today=date(2026, 12, 1)), 0)
        self.assertTrue(all(rows[0]["finra_short"][k] is None for k in fsi.FACTOR_NAMES))

    def test_priority_symbols_shortlist_first(self):
        (self.root / "output").mkdir()
        (self.root / "data" / "price_history").mkdir(parents=True)
        for name in ("AAA", "MSFT", "ZZZ"):
            (self.root / "data" / "price_history" / f"{name}.csv.gz").write_bytes(b"")
        (self.root / "output" / "babis_shortlist_latest.json").write_text(
            '{"shortlist": [{"ticker": "zzz"}]}', encoding="utf-8")
        (self.root / "data" / "paper_positions.json").write_text('{"AAA": {}}', encoding="utf-8")
        order = fsi.priority_symbols(self.root, fsi.load(self.store_path))
        self.assertEqual(order[:2], ["AAA", "ZZZ"])  # held, then shortlist
        self.assertLess(order.index("OLD"), order.index("MSFT"))  # fetched longer ago first
        self.assertEqual(len(order), len(set(order)))

    def test_sync_nightly_skips_when_nothing_due(self):
        calls = []
        store = fsi.ShortStore({"symbols": {"MSFT": {"fetched_at": "2026-11-26T03:00:00+00:00",
                                                     "rows": [_row("2026-11-13", 5.0)]}}})
        # next settlement after 11-13 is 11-30, available 2026-12-10: nothing due on 12-01, nothing pending
        self.assertFalse(fsi.report_due(store, date(2026, 12, 1)))
        self.assertTrue(fsi.report_due(store, date(2026, 12, 10)))
        result = fsi.sync_nightly(date(2026, 12, 1), fetch=lambda s: calls.append(s) or [],
                                  root=self.root, store=store)
        self.assertEqual(result["status"], "nothing_due")
        self.assertEqual(calls, [])

    def test_next_settlement_dates(self):
        self.assertEqual(fsi.next_settlement(date(2026, 11, 13)), date(2026, 11, 30))
        self.assertEqual(fsi.next_settlement(date(2026, 11, 30)), date(2026, 12, 15))
        self.assertEqual(fsi.next_settlement(date(2027, 1, 29)), date(2027, 2, 15))
        self.assertEqual(fsi.next_settlement(date(2026, 1, 30)), date(2026, 2, 13))  # 2026-02-15 is a Sunday


class ReviewFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Path(self.tmp.name) / "short_interest.json.gz"
        self.now = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)

    def test_empty_answer_keeps_a_symbols_history(self):
        fsi.sync(lambda s: [_api_row("MSFT", "2026-10-30", 60.0), _api_row("MSFT", "2026-11-13", 66.0)],
                 ["MSFT"], self.store, now=self.now, pause=0)
        later = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)
        result = fsi.sync(lambda s: [], ["MSFT"], self.store, now=later, pause=0)
        self.assertEqual(result["failed"], ["MSFT"])
        store = fsi.load(self.store)
        self.assertEqual(len(store.rows("MSFT")), 2)
        self.assertEqual(store.fetched_at("MSFT"), self.now.isoformat(timespec="seconds"))

    def test_short_page_merges_by_settlement(self):
        fsi.sync(lambda s: [_api_row("MSFT", "2026-10-30", 60.0), _api_row("MSFT", "2026-11-13", 66.0)],
                 ["MSFT"], self.store, now=self.now, pause=0)
        fsi.sync(lambda s: [_api_row("MSFT", "2026-11-13", 67.0), _api_row("MSFT", "2026-11-30", 70.0)],
                 ["MSFT"], self.store, now=self.now, pause=0)
        rows = fsi.load(self.store).rows("MSFT")
        self.assertEqual([r[0] for r in rows], ["2026-10-30", "2026-11-13", "2026-11-30"])
        self.assertEqual(rows[1][fsi.SHORT], 67.0)  # the newer answer wins

    def test_finra_sentinels_are_unknown(self):
        rows = [[ "2026-11-13", 5.0, 0.0, 0.0, 999.99, 100.0, False, False, "New Co"]]
        out = fsi.factors(rows, date(2026, 12, 1), 100.0)
        self.assertIsNone(out["days_to_cover"])  # no average volume: FINRA writes 999.99
        self.assertIsNone(out["short_interest_change_pct"])  # no previous position: FINRA writes 100%
        self.assertEqual(out["short_interest_pct_shares"], 0.05)
        stored = fsi._store_row(_api_row("NEW", "2026-11-13", 5.0, previous=0.0, adv=0.0, dtc=999.99,
                                         change_pct=100.0))
        self.assertIsNone(stored[fsi.DTC])
        self.assertIsNone(stored[fsi.CHANGE_PCT])

    def test_class_share_keys_match_across_spellings(self):
        fsi.sync(lambda s: [_api_row("BRKB", "2026-11-13", 7.0, name="Berkshire Hathaway Inc")], ["BRK_B"],
                 self.store, now=self.now, pause=0)
        store = fsi.load(self.store)
        for spelling in ("BRK.B", "BRK-B", "brk_b"):
            self.assertEqual(len(store.rows(spelling)), 1, spelling)
            self.assertIsNotNone(store.fetched_at(spelling))

    def test_one_bad_symbol_does_not_block_its_chunk(self):
        def fetch(symbols):
            if "BAD" in symbols:
                raise ValueError("pydantic rejected a row")
            return [_api_row(sym, "2026-11-13", 1.0) for sym in symbols]
        result = fsi.sync(fetch, ["AAA", "BAD", "CCC", "DDD"], self.store, now=self.now, pause=0, chunk=4)
        self.assertEqual(result["failed"], ["BAD"])
        self.assertEqual(result["fetched"], 3)
        store = fsi.load(self.store)
        self.assertIsNone(store.fetched_at("BAD"))
        self.assertIsNotNone(store.failed_at("BAD"))

    def test_nightly_without_due_report_fetches_only_unfetched(self):
        root = Path(self.tmp.name)
        (root / "data" / "price_history").mkdir(parents=True)
        for name in ("MSFT", "NEW", "BAD"):
            (root / "data" / "price_history" / f"{name}.csv.gz").write_bytes(b"")
        store = fsi.ShortStore({"symbols": {
            "MSFT": {"fetched_at": "2026-11-26T03:00:00+00:00", "rows": [_row("2026-11-13", 5.0)]},
            "BAD": {"failed_at": "2026-11-30T03:00:00+00:00", "rows": []}}})
        asked = []
        result = fsi.sync_nightly(date(2026, 12, 1), fetch=lambda s: asked.extend(s) or [], root=root,
                                  store=store, store_path=self.store)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(asked, ["NEW"])  # BAD failed within the week: not retried yet

    def test_issuer_names_that_only_reword_stay(self):
        rows = [_row("2022-01-14", 9.0, name="Dillard's Inc"), _row("2024-01-12", 9.0, name="The AES Corp"),
                _row("2026-11-13", 5.0, name="Dillards Inc")]
        self.assertEqual(len(fsi.same_issuer([rows[0], rows[2]])), 2)
        self.assertEqual(len(fsi.same_issuer([_row("2024-01-12", 9.0, name="The AES Corp"),
                                              _row("2026-11-13", 5.0, name="AES Corp")])), 2)


class IssuerRuleTests(unittest.TestCase):
    def _kept(self, old_name, new_name):
        rows = [_row("2022-01-14", 9.0, name=old_name), _row("2026-11-13", 5.0, name=new_name)]
        return len(fsi.same_issuer(rows)) == 2

    def test_renames_and_respellings_keep_their_history(self):
        self.assertTrue(self._kept("Exxon Mobil Corporation", "ExxonMobil Holdings Corporatio"))
        self.assertTrue(self._kept("Nextra Energy, Inc.", "NextEra Energy, Inc."))
        self.assertTrue(self._kept("Inter Parfums, Inc. Common Sto", "Interparfums, Inc. Common Stoc"))

    def test_another_issuer_under_the_ticker_is_dropped(self):
        self.assertFalse(self._kept("Barnes Group Inc.", "Barrick Mining Corporation"))
        self.assertFalse(self._kept("Identiv, Inc. Common Stock", "INVE Technologies, Inc. Common"))
        self.assertFalse(self._kept("Barrick Gold Corp.", "Gold.com, Inc."))


if __name__ == "__main__":
    unittest.main()
