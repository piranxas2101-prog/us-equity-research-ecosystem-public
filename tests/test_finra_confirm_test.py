"""The confirmatory test's rules (docs/superpowers/specs/2026-12-22-finra-confirmatory-test-design.md), on made-up data."""
from __future__ import annotations

import contextlib
from datetime import date, timedelta
import gzip
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

import finra_confirm_test as fct
import finra_short_interest as fsi
import fundamental_lab as fl
import jarvis_checks


def weekdays(start: date, count: int) -> list[date]:
    out, day = [], start
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def facts(*points: tuple[str, float]) -> dict:
    """Company facts holding cover-page share counts as (filed, shares)."""
    return {"facts": {"dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
        {"filed": filed, "end": filed, "val": value} for filed, value in points]}}}}}


def report(settlement: str, adv: float, *, cover: float = 2.0, split: bool = False) -> list:
    return [settlement, adv * cover, adv * cover, adv, cover, 0.0, False, split, "ACME INC"]


def micro_rows(month_day: str, top: float, rest: float, *, n: int = 300, unknown: int = 0) -> list[dict]:
    """``n`` micro caps with known turnover; the tenth most traded earn ``top``, the others ``rest``."""
    rows = [{"ticker": f"T{i:04d}", "date": month_day, "market_cap": 1e8, "turnover": i / 1000,
             "excess": {60: top if i >= n - n // 10 else rest, 20: 0.0}, "stopped": False, "price": 5.0, "move20": 0.1}
            for i in range(n)]
    rows += [{"ticker": f"U{i:04d}", "date": month_day, "market_cap": 1e8, "turnover": None,
              "excess": {60: 9.0, 20: 0.0}, "stopped": False, "price": 5.0, "move20": 0.1} for i in range(unknown)]
    return rows


def months_result(diffs: list[float], *, medians: list[float] | None = None, **extra) -> list[dict]:
    medians = medians or diffs
    return [{"month": f"m{i:02d}", "top": 100, "rest": 900, "micro": 1050, "known": 1000, "no_outcome_top": 0,
             "diff_pct": d, "median_diff_pct": m, **extra} for i, (d, m) in enumerate(zip(diffs, medians))]


NOISE = [0.8, -0.5, 0.3, -0.9, 0.6, -0.3, 0.4, -0.7, 0.2, 0.5, -0.4, 0.1, -0.6, 0.7, -0.2, 0.9, -0.8, 0.0]


class Samples(unittest.TestCase):
    def test_the_two_samples_are_the_registered_ones(self):
        self.assertEqual((fct.FORWARD.months[0], fct.FORWARD.months[-1], len(fct.FORWARD.months)), ("2026-12", "2028-05", 18))
        self.assertEqual((fct.HISTORY.months[0], fct.HISTORY.months[-1], len(fct.HISTORY.months)), ("2018-02", "2021-07", 42))
        self.assertEqual((fct.FORWARD.critical, fct.HISTORY.critical), (2.015, 1.771))
        self.assertEqual((fct.SPENT.months[0], fct.SPENT.months[-1], len(fct.SPENT.months)), ("2021-11", "2026-11", 61))

    def test_a_month_starts_on_its_first_session_and_matures_sixty_sessions_later(self):
        calendar = weekdays(date(2026, 11, 30), 63)
        starts = fct.month_starts(calendar, ("2026-12", "2027-01", "2027-12"))
        self.assertEqual(starts, {"2026-12": date(2026, 12, 1), "2027-01": date(2027, 1, 1)})
        self.assertTrue(fct.matured(calendar, date(2026, 12, 1)))
        self.assertFalse(fct.matured(calendar, date(2027, 1, 1)))

    def test_a_calendar_that_begins_inside_a_month_does_not_give_that_month_a_start(self):
        calendar = weekdays(date(2026, 12, 10), 80)
        self.assertNotIn("2026-12", fct.month_starts(calendar, ("2026-12", "2027-01")))


class Company(unittest.TestCase):
    def setUp(self):
        self.calendar = weekdays(date(2026, 10, 1), 160)
        self.start = date(2026, 12, 1)
        self.k = self.calendar.index(self.start)

    def company(self, closes: list[float], **extra) -> dict:
        days = self.calendar[:len(closes)]
        return {"ticker": "ACME", "raw": facts(("2026-09-01", 1_000_000)), "days": days, "closes": closes,
                "volumes": {d: 30_000.0 for d in days}, "finra": [report("2026-10-30", 20_000), report("2026-11-13", 30_000)],
                "splits": [("2026-01-01", "2027-12-31", 1.0)], **extra}

    def row(self, company: dict) -> dict:
        rows = fct.company_rows(company, [self.start], self.calendar)
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_size_and_turnover_are_the_days_own(self):
        row = self.row(self.company([10.0] * 160))
        self.assertEqual(row["market_cap"], 10_000_000)
        self.assertAlmostEqual(row["turnover"], 0.03)  # the 13 November report, out since 25 November
        self.assertEqual(row["days_to_cover"], 2.0)

    def test_a_report_not_published_yet_is_not_used(self):
        company = self.company([10.0] * 160)
        company["finra"].append(report("2026-11-30", 900_000))
        self.assertAlmostEqual(self.row(company)["turnover"], 0.03)

    def test_an_old_report_or_one_with_a_split_leaves_turnover_unknown(self):
        for rows in ([report("2026-10-15", 30_000)], [report("2026-11-13", 30_000, split=True)], []):
            with self.subTest(rows=rows):
                self.assertIsNone(self.row(self.company([10.0] * 160, finra=rows))["turnover"])

    def test_unknown_shares_leave_size_and_turnover_unknown(self):
        row = self.row(self.company([10.0] * 160, raw=facts(("2026-12-15", 1_000_000))))
        self.assertIsNone(row["market_cap"])
        self.assertIsNone(row["turnover"])

    def test_the_outcome_is_the_close_sixty_sessions_later(self):
        closes = [10.0] * 160
        closes[self.k + 60], closes[self.k + 20] = 12.0, 9.0
        row = self.row(self.company(closes))
        self.assertAlmostEqual(row["forward"][60], 0.2)
        self.assertAlmostEqual(row["forward"][20], -0.1)
        self.assertFalse(row["stopped"])

    def test_a_stock_that_stopped_trading_takes_its_last_close(self):
        closes = [10.0] * (self.k + 30)
        closes[-1] = 4.0
        row = self.row(self.company(closes))
        self.assertAlmostEqual(row["forward"][60], -0.6)
        self.assertTrue(row["stopped"])

    def test_no_close_after_the_start_is_no_outcome(self):
        row = self.row(self.company([10.0] * (self.k + 1)))
        self.assertIsNone(row["forward"][60])

    def test_an_outcome_that_has_not_matured_is_unknown_not_the_latest_close(self):
        rows = fct.company_rows(self.company([10.0] * 100), [self.start], self.calendar[:self.k + 40])
        self.assertIsNone(rows[0]["forward"][60])
        self.assertAlmostEqual(rows[0]["forward"][20], 0.0)

    def test_no_price_on_the_start_day_is_no_observation(self):
        self.assertEqual(fct.company_rows(self.company([10.0] * 5), [self.start], self.calendar), [])

    def test_the_report_choice_agrees_with_the_nightly_factor(self):
        rows = [report("2026-10-30", 20_000, cover=3.0), report("2026-11-13", 30_000, cover=4.0)]
        for offset in range(0, 60, 3):
            day = date(2026, 11, 1) + timedelta(days=offset)
            newest = fct.newest_report(fct.dated_reports(rows), day)
            self.assertEqual(newest[fsi.DTC] if newest else None, fsi.factors(rows, day, None)["days_to_cover"], day)


class ShareFacts(unittest.TestCase):
    def test_reads_only_the_cover_page_part_of_the_file(self):
        raw = {"cik": 1, "facts": {**facts(("2026-09-01", 5))["facts"], "us-gaap": {"Assets": {"units": {}}}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "CIK.json.gz"
            for order in (raw, {"cik": 1, "facts": dict(reversed(list(raw["facts"].items())))}):
                path.write_bytes(gzip.compress(json.dumps(order).encode()))
                self.assertEqual(fl._shares_point(fct.share_facts(path), None), ("2026-09-01", "2026-09-01", 5.0))
            path.write_bytes(gzip.compress(b'{"cik": 1, "facts": {"us-gaap": {}}}'))
            self.assertIsNone(fl._shares_point(fct.share_facts(path), None))


class Monthly(unittest.TestCase):
    def test_the_top_tenth_by_turnover_against_the_other_micro_caps(self):
        month = fct.monthly(micro_rows("2026-12-01", -0.10, 0.02, unknown=20))[0]
        self.assertEqual((month["month"], month["top"], month["rest"], month["micro"], month["known"]),
                         ("2026-12", 30, 270, 320, 300))
        self.assertAlmostEqual(month["diff_pct"], -12.0)
        self.assertAlmostEqual(month["median_diff_pct"], -12.0)

    def test_large_caps_and_unknown_sizes_are_left_out(self):
        rows = micro_rows("2026-12-01", -0.10, 0.02)
        extra = [{**rows[0], "ticker": f"X{i}", "market_cap": cap, "turnover": 99.0} for i, cap in enumerate((3e8, 5e9, None))]
        month = fct.monthly(rows + extra)[0]
        self.assertEqual((month["top"], month["micro"], month["size_unknown"]), (30, 300, 1))
        self.assertAlmostEqual(month["diff_pct"], -12.0)

    def test_the_group_is_chosen_before_the_outcome_is_known(self):
        rows = micro_rows("2026-12-01", -0.10, 0.02)
        rows[-1]["excess"] = {60: None, 20: None}
        month = fct.monthly(rows)[0]
        self.assertEqual((month["top"], month["no_outcome_top"]), (30, 1))
        self.assertAlmostEqual(month["diff_pct"], -12.0)


class Verdict(unittest.TestCase):
    def judge(self, months, **kw):
        return fct.verdict(months, fct.FORWARD, **kw)

    def test_a_clear_effect_passes(self):
        result = self.judge(months_result([-6 + n for n in NOISE]))
        self.assertEqual(result["verdict"], "passed")
        self.assertEqual(result["blocks"], 6)

    def test_t_is_taken_on_the_block_means(self):
        diffs = [v for v in (-2.0, -4.0, -6.0, -8.0, -10.0, -12.0) for _ in range(3)]
        result = self.judge(months_result(diffs))
        self.assertAlmostEqual(result["mean_diff_pct"], -7.0)
        self.assertAlmostEqual(result["t"], -7.0 / (3.7416573867739413 / 6 ** 0.5), places=3)

    def test_each_condition_alone_fails_it(self):
        cases = {
            "effect": months_result([-2.9] * 18),
            "t": months_result([v for v in (-30.0, 9.0, -28.0, 12.0, -20.0, 10.0) for _ in range(3)]),
            "median": months_result([-6 + n for n in NOISE], medians=[0.5] * 18),
            "halves": months_result([-14 + n for n in NOISE[:9]] + [0.5 + n / 10 for n in NOISE[9:]]),
        }
        for name, months in cases.items():
            with self.subTest(name=name):
                result = self.judge(months)
                self.assertEqual(result["verdict"], "failed")
                self.assertFalse(result["conditions"][name])

    def test_the_effect_limit_is_three_points_inclusive(self):
        self.assertTrue(self.judge(months_result([-3.0] * 18))["conditions"]["effect"])

    def test_too_little_data_is_decided_without_showing_the_result(self):
        good = [-6 + n for n in NOISE]
        cases = [months_result(good, top=29), months_result(good, known=839), months_result(good, no_outcome_top=6),
                 months_result(good)[:17]]
        for months in cases:
            with self.subTest(months=months[0]):
                result = self.judge(months)
                self.assertEqual(result["verdict"], "insufficient")
                self.assertTrue(result["reasons"])
                self.assertNotIn("mean_diff_pct", result)
                self.assertNotIn("t", result)

    def test_exactly_at_the_data_limits_is_enough(self):
        good = [-6 + n for n in NOISE]
        for extra in ({"top": 30}, {"known": 840}, {"no_outcome_top": 5}):
            with self.subTest(extra=extra):
                self.assertEqual(self.judge(months_result(good, **extra))["verdict"], "passed")

    def test_a_source_with_survivors_only_is_insufficient(self):
        result = self.judge(months_result([-6 + n for n in NOISE]), has_delisted=False)
        self.assertEqual(result["verdict"], "insufficient")

    def test_fourteen_blocks_for_the_history(self):
        result = fct.verdict(months_result([-6.0 + (i % 5) / 5 for i in range(42)]), fct.HISTORY)
        self.assertEqual((result["verdict"], result["blocks"]), ("passed", 14))


class SideReports(unittest.TestCase):
    def test_the_top_group_is_split_by_price_move_and_by_penny_price(self):
        rows = micro_rows("2026-12-01", -0.10, 0.02)
        for i, row in enumerate(rows[-30:]):
            row["price"], row["move20"] = (0.5, 0.4) if i < 10 else (5.0, -0.1)
            row["excess"][60] = -0.30 if i < 10 else 0.02
            row["stopped"] = i < 10
        side = fct.side_reports(rows, {"2026-12": {rows[-1]["ticker"], "T0000", "ELSE"}})
        self.assertAlmostEqual(side["top_group"]["price_below_1"]["diff_pct"], -32.0)
        self.assertAlmostEqual(side["top_group"]["price_1_or_more"]["diff_pct"], 0.0)
        self.assertAlmostEqual(side["top_group"]["rose_last_20_sessions"]["diff_pct"], -32.0)
        self.assertAlmostEqual(side["without_stopped_diff_pct"], 0.0)
        self.assertEqual(side["trader_candidates"], {"candidates": 3, "in_top_group": 1})

    def test_unknown_price_or_move_is_in_neither_part(self):
        rows = micro_rows("2026-12-01", -0.10, 0.02)
        for row in rows[-30:]:
            row["price"] = row["move20"] = None
        top = fct.side_reports(rows, {})["top_group"]
        self.assertTrue(all(part["stocks"] == 0 and part["diff_pct"] is None for part in top.values()))


class Members(unittest.TestCase):
    """Ticker and CIK frozen per month: the SEC's ticker file drops a company once it is delisted."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for folder in ("data/price_history", "cache", "output"):
            (self.root / folder).mkdir(parents=True)
        db = sqlite3.connect(self.root / "data/research_registry.db")
        db.execute("CREATE TABLE universe_snapshot(snapshot_id TEXT, retrieved_at TEXT)")
        db.execute("CREATE TABLE listed_symbol(snapshot_id TEXT, venue_code TEXT, ticker TEXT)")
        db.executemany("INSERT INTO universe_snapshot VALUES(?,?)", [
            ("old", "2026-11-28T22:00:00+00:00"), ("start", "2026-11-30T22:00:00+00:00"), ("late", "2026-12-01T22:00:00+00:00")])
        db.executemany("INSERT INTO listed_symbol VALUES(?,?,?)", [
            ("old", "Q", "OLDCO"), ("start", "Q", "GONE"), ("start", "N", "BRK.B"), ("start", "Q", "NOCIK"), ("late", "Q", "NEWCO")])
        db.execute("CREATE TABLE identity_observation(source_id TEXT, ticker TEXT, company_id TEXT, observed_at TEXT, venue TEXT)")
        db.commit()
        db.close()
        self.tickers({"GONE": 11, "BRK-B": 22, "NEWCO": 33})

    def tickers(self, mapping: dict[str, int]) -> None:
        (self.root / "cache/sec_company_tickers_exchange.json").write_text(json.dumps(
            {"fields": ["cik", "name", "ticker", "exchange"], "data": [[c, "x", t, "Q"] for t, c in mapping.items()]}))

    def test_the_list_known_at_the_start_of_the_month_is_kept_with_its_ciks(self):
        frozen = fct.freeze_members(self.root, "2026-12", date(2026, 12, 1))
        self.assertEqual(frozen["members"], {"GONE": "11", "BRK.B": "22"})
        self.assertEqual((frozen["snapshot_id"], frozen["without_cik"]), ("start", ["NOCIK"]))

    def test_a_company_the_sec_file_dropped_keeps_the_cik_seen_earlier(self):
        db = sqlite3.connect(self.root / "data/research_registry.db")
        db.executemany("INSERT INTO identity_observation VALUES('s',?,?,?,'Q')", [
            ("GONE", "sec:0000000099", "2026-09-02"), ("NOCIK", "sec:0000000044", "2026-08-01"),
            ("NOCIK", "sec:0000000045", "2026-09-02"), ("NOCIK", "sec:0000000046", "2026-12-05"), ("OLDCO", "sec:0000000047", "2026-09-02")])
        db.execute("INSERT INTO listed_symbol VALUES('start','Q','OTHER')")
        db.commit()
        db.close()
        (self.root / "cache/sec_company_tickers.json").write_text(json.dumps(
            {"0": {"cik_str": 98, "ticker": "GONE"}, "1": {"cik_str": 55, "ticker": "OTHER"}}))
        frozen = fct.freeze_members(self.root, "2026-12", date(2026, 12, 1))
        self.assertEqual(frozen["members"], {"GONE": "11", "BRK.B": "22", "OTHER": "55", "NOCIK": "45"})
        self.assertEqual(frozen["from_older_sources"], {"OTHER": "sec_company_tickers.json", "NOCIK": "registry 2026-09-02"})

    def test_a_frozen_month_is_never_written_again(self):
        fct.freeze_members(self.root, "2026-12", date(2026, 12, 1))
        self.tickers({"BRK-B": 22})
        self.assertIn("GONE", fct.freeze_members(self.root, "2026-12", date(2026, 12, 1))["members"])
        self.assertIn("GONE", fct.load_members(self.root)["2026-12"]["members"])

    def test_no_snapshot_near_the_start_is_an_error_not_an_empty_month(self):
        with self.assertRaises(ValueError):
            fct.freeze_members(self.root, "2027-03", date(2027, 3, 1))

    def test_an_unreadable_sec_file_writes_no_list(self):
        # the reader answers {} for a missing or broken file, and a list is written once: a poor one would stay for good
        (self.root / "cache/sec_company_tickers_exchange.json").write_text("{broken")
        with self.assertRaisesRegex(ValueError, "SEC"):
            fct.freeze_members(self.root, "2026-12", date(2026, 12, 1))
        self.assertFalse((self.root / fct.OUT / "members_2026-12.json").exists())

    def freeze_command(self) -> tuple[int, dict]:
        """January has no registry snapshot near its start; December and February have one."""
        db = sqlite3.connect(self.root / "data/research_registry.db")
        db.execute("INSERT INTO universe_snapshot VALUES('feb', '2027-01-30T22:00:00+00:00')")
        db.execute("INSERT INTO listed_symbol VALUES('feb', 'Q', 'NEWCO')")
        db.commit()
        db.close()
        lines = ["date,open,high,low,close,volume"] + [f"{d},1,1,1,10,100" for d in weekdays(date(2026, 11, 2), 70)]
        (self.root / "data/price_history/SPY.csv.gz").write_bytes(gzip.compress("\n".join(lines).encode()))
        with contextlib.redirect_stdout(io.StringIO()):
            code = fct.main(["freeze", "--root", str(self.root)])
        return code, json.loads((self.root / fct.OUT / "freeze_latest.json").read_text(encoding="utf-8"))

    def test_a_month_that_cannot_be_frozen_fails_without_stopping_the_next(self):
        code, out = self.freeze_command()
        self.assertEqual((code, out["companies"]), (1, {"2026-12": 2, "2027-02": 1}))
        self.assertEqual(list(out["not_frozen"]), ["2027-01"])

    def test_all_months_frozen_is_a_success(self):
        fct._write_once(self.root / fct.OUT / "members_2027-01.json", {"members": {"A": "1"}})
        code, out = self.freeze_command()
        self.assertEqual((code, out["not_frozen"]), (0, {}))

    def test_jarvis_freezes_in_every_pass_and_asks_nothing(self):
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(fct.__file__).with_name("jarvis_checks.json"))}
        check = checks["finra_confirm_freeze"]
        self.assertEqual(check["due"], {"kind": "every_pass"})
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["finra_confirm_test.py", "freeze"])
        self.assertEqual(check["output"], (fct.OUT / "freeze_latest.json").as_posix())
        self.freeze_command()
        done = jarvis_checks.run_check({**check, "producer": None}, root=self.root, python="x", deadline=0)
        self.assertEqual(done["state"], "ready")
        self.assertIsNone(jarvis_checks.check_proposal(done, check))


class JudgedOnce(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_nothing_is_judged_before_the_last_month_matures(self):
        def never():
            raise AssertionError("outcomes were read")
        calendar = weekdays(date(2026, 11, 30), 200)
        out = fct.judge(self.root, fct.FORWARD, calendar, never)
        self.assertEqual(out["status"], "waiting")
        self.assertEqual((out["months_matured"], out["months"]), (7, 18))
        self.assertFalse((self.root / fct.OUT / "forward_verdict.json").exists())

    def test_a_verdict_is_written_once_and_then_only_read(self):
        calendar = weekdays(date(2026, 11, 30), 500)
        rows = [r for m in fct.FORWARD.months
                for r in micro_rows(fct.month_starts(calendar, (m,))[m].isoformat(), -0.10, 0.02)]
        first = fct.judge(self.root, fct.FORWARD, calendar, lambda: (rows, True, {"read": 7}))
        self.assertEqual(first["coverage"], {"read": 7})
        self.assertEqual(first["result"]["verdict"], "passed")
        self.assertEqual(len(first["rules_sha256"]), 64)

        def never():
            raise AssertionError("judged twice")
        self.assertEqual(fct.judge(self.root, fct.FORWARD, calendar, never), first)

    def test_an_insufficient_verdict_carries_no_outcome_anywhere(self):
        calendar = weekdays(date(2026, 11, 30), 500)
        rows = [r for m in fct.FORWARD.months
                for r in micro_rows(fct.month_starts(calendar, (m,))[m].isoformat(), -0.10, 0.02, n=200)]
        out = fct.judge(self.root, fct.FORWARD, calendar, lambda: (rows, True, {}))
        self.assertEqual(out["result"]["verdict"], "insufficient")
        self.assertNotIn("diff_pct", json.dumps(out))


class StoreFiles(unittest.TestCase):
    """Files laid out like the ecosystem's own stores."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.calendar = weekdays(date(2026, 10, 1), 130)
        self.start = date(2026, 12, 1)
        self.prices("SPY", len(self.calendar))
        store = {"symbols": {}}
        for ticker, cik, days in (("AAA", 1, 130), ("BRK_B", 2, 130), ("GONE", 3, 70)):
            self.prices(ticker, days)
            path = self.root / f"cache/sec_companyfacts/CIK{cik:010d}.json.gz"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(gzip.compress(json.dumps(facts(("2026-09-01", 1_000_000))).encode()))
            store["symbols"][ticker] = {"rows": [report(f"2026-{d}", 100.0) for d in ("10-15", "10-30", "11-13", "11-30")]}
        path = self.root / "cache/finra_short/short_interest.json.gz"
        path.parent.mkdir(parents=True)
        path.write_bytes(gzip.compress(json.dumps(store).encode()))

    def prices(self, ticker: str, days: int) -> None:
        path = self.root / f"data/price_history/{ticker}.csv.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["date,open,high,low,close,volume"] + [f"{d},1,1,1,{10 + i},100" for i, d in enumerate(self.calendar[:days])]
        path.write_bytes(gzip.compress("\n".join(lines).encode()))


class StoredData(StoreFiles):
    def rows(self, **kw) -> dict[str, dict]:
        members = {"2026-12": {"AAA": "1", "BRK.B": "2", "GONE": "3", "NOFILE": "4"}}
        rows = fct.store_rows(self.root, {"2026-12": self.start}, members, fct.store_calendar(self.root), 1, **kw)
        return {r["ticker"]: r for r in rows}

    def test_the_frozen_companies_are_read_with_their_files(self):
        rows = self.rows()
        self.assertEqual(set(rows), {"AAA", "BRK.B", "GONE"})
        self.assertAlmostEqual(rows["AAA"]["turnover"], 0.0001)
        self.assertTrue(rows["GONE"]["stopped"])
        self.assertEqual(set(rows["AAA"]["excess"]), {20, 60})

    def test_counting_computes_no_outcome(self):
        for row in self.rows(horizons=()).values():
            self.assertEqual((row["forward"], row["excess"], row["stopped"]), ({}, {}, False))

    def test_group_counts_carry_no_return(self):
        (self.root / fct.OUT).mkdir(parents=True)
        (self.root / fct.OUT / "members_2026-12.json").write_text(json.dumps(
            {"members": {"AAA": "1", "BRK.B": "2", "GONE": "3"}, "without_cik": [], "frozen_at": "x"}))
        counts = fct.group_counts(self.root, fct.store_calendar(self.root), 1)
        self.assertEqual((counts[0]["month"], counts[0]["micro"], counts[0]["known"]), ("2026-12", 3, 3))
        self.assertNotIn("diff_pct", json.dumps(counts))
        self.assertNotIn("no_outcome", json.dumps(counts))

    def test_the_traders_candidates_come_from_the_ledger(self):
        db = sqlite3.connect(self.root / "data/paper_learning.db")
        db.execute("CREATE TABLE paper_trade_ledger(session_date TEXT, record_json TEXT)")
        db.executemany("INSERT INTO paper_trade_ledger VALUES(?,?)", [
            ("2026-12-02", '{"ticker": "AAA"}'), ("2026-12-03", '{"ticker": "AAA"}'), ("2026-11-02", '{"ticker": "OLD"}')])
        db.commit()
        db.close()
        self.assertEqual(fct.ledger_candidates(self.root, ("2026-12", "2027-01")), {"2026-12": {"AAA"}, "2027-01": set()})

    def test_frozen_companies_without_files_are_counted(self):
        members = {"2026-12": {"members": {"AAA": "1", "GONE": "3", "NOFILE": "4"}, "without_cik": ["X", "Y"]}}
        rows = list(self.rows().values())
        self.assertEqual(fct.coverage_of(members, rows), {"2026-12": {"listed": 5, "without_cik": 2, "read": 3}})

    def test_a_month_that_was_never_frozen_stops_the_judging(self):
        with self.assertRaisesRegex(fct.NotFrozen, "2026-12"):
            fct.forward_rows(self.root, self.calendar, 1)


class Calibration(unittest.TestCase):
    def test_a_code_that_does_not_give_the_rules_table_again_is_not_calibrated(self):
        rows = [r for m in ("2022-01", "2022-02") for r in micro_rows(f"{m}-03", -0.10, 0.02)]
        for r in rows:
            r["days_to_cover"] = 1.0
        out = fct.calibration(rows)
        self.assertFalse(out["ok"])
        self.assertTrue(out["lines"]["top_turnover_diff_pct"]["ok"])
        self.assertFalse(out["lines"]["turnover_micro_ic"]["ok"])

    def test_judging_needs_a_calibration_by_this_very_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(fct.calibrated(root))
            path = root / fct.OUT / "calibration.json"
            path.parent.mkdir(parents=True)
            for payload, expected in (({"ok": True, "code_sha256": "other"}, False),
                                      ({"ok": False, "code_sha256": fct.code_sha()}, False),
                                      ({"ok": True, "code_sha256": fct.code_sha()}, True)):
                path.write_text(json.dumps(payload))
                self.assertEqual(fct.calibrated(root), expected)

    def test_a_failed_calibration_never_replaces_a_passed_one(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(fct, "store_calendar", return_value=[]), \
                mock.patch.object(fct, "_cik_map", return_value={}), mock.patch.object(fct, "store_rows", return_value=[]):
            path = Path(tmp) / fct.OUT / "calibration.json"
            for ok, kept in ((False, False), (True, True), (False, True)):
                with mock.patch.object(fct, "calibration", return_value={"ok": ok}):
                    self.assertEqual(fct.calibrate(Path(tmp), 1)["ok"], ok)
                self.assertEqual(json.loads(path.read_text())["ok"], kept)

    def test_a_change_in_the_shared_lab_code_ends_the_calibration(self):
        # size, turnover, splits and the clipped outcome come from the two shared modules, not from the judge's file
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(fct, "ROOT", Path(tmp)):
            for name in fct.CODE:
                (Path(tmp) / name).write_text("x = 1\n")
            seen = {fct.code_sha()}
            for name in ("finra_confirm_test.py", "finra_short_interest.py", "fundamental_lab.py"):
                (Path(tmp) / name).write_text("x = 2\n")
                seen.add(fct.code_sha())
        self.assertEqual(len(seen), 4)


class CommandLine(StoreFiles):
    def run_main(self, *args: str) -> tuple[int, dict]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fct.main([*args, "--root", str(self.root)])
        return code, json.loads(out.getvalue())

    def test_status_before_maturity(self):
        code, out = self.run_main("status")
        self.assertEqual((code, out["months_started"], out["not_frozen"][0]), (0, 4, "2026-12"))
        self.assertNotIn("diff_pct", json.dumps(out))

    def test_judging_early_only_says_waiting(self):
        code, out = self.run_main("judge")
        self.assertEqual((code, out["status"]), (0, "waiting"))

    def test_judging_uncalibrated_code_is_refused(self):
        self.calendar = weekdays(date(2026, 10, 1), 560)
        self.prices("SPY", 560)
        code, out = self.run_main("judge")
        self.assertEqual((code, out["status"], out["calibrated_commit"]), (2, "not_calibrated", None))
        self.assertFalse((self.root / fct.OUT / "forward_verdict.json").exists())

    def test_code_changed_after_the_calibration_names_the_commit_to_judge_from(self):
        self.calendar = weekdays(date(2026, 10, 1), 560)
        self.prices("SPY", 560)
        path = self.root / fct.OUT / "calibration.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"ok": True, "code_sha256": "older", "commit": "abc123"}))
        code, out = self.run_main("judge")
        self.assertEqual((code, out["status"], out["calibrated_commit"]), (2, "not_calibrated", "abc123"))

    def test_a_month_without_a_list_is_named_and_no_verdict_is_written(self):
        self.calendar = weekdays(date(2026, 10, 1), 560)
        self.prices("SPY", 560)
        with mock.patch.object(fct, "calibrated", return_value=True):
            code, out = self.run_main("judge")
        self.assertEqual((code, out["status"], len(out["months"])), (2, "months_not_frozen", 18))
        self.assertFalse((self.root / fct.OUT / "forward_verdict.json").exists())


if __name__ == "__main__":
    unittest.main()
