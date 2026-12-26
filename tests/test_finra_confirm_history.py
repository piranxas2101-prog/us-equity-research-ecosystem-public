"""Reading a Sharadar download for the 2018-2021 variant of the confirmatory test, on made-up files."""
from __future__ import annotations

import contextlib
from datetime import date, timedelta
import gzip
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import finra_confirm_history as fch
import finra_confirm_test as fct
import finra_short_interest as fsi
from provider_rate_limiter import RateDecision
from tests.test_finra_confirm_test import facts, report, weekdays

TICKER_HEAD = ("table,permaticker,ticker,name,exchange,isdelisted,category,relatedtickers,firstpricedate,lastpricedate,"
               "secfilings")
SEC = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK="


class Download(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = Path(self.tmp.name) / "sharadar"
        self.source.mkdir()
        self.root = Path(self.tmp.name) / "root"
        self.days = weekdays(date(2017, 12, 1), 1100)  # to early 2022
        self.tickers = [
            f"stocks,1,LIVE,Live Inc,NASDAQ,N,Domestic Common Stock,,2010-01-01,2026-12-01,{SEC}0000000001",
            f"fundamentals,1,LIVE,Live Inc,NASDAQ,N,Domestic Common Stock,,2010-01-01,2026-12-01,{SEC}0000000001",
            f"stocks,2,GONE1,Gone Inc,NYSE,Y,Domestic Common Stock Primary Class,,2010-01-01,2019-06-03,{SEC}0000000002",
            f"stocks,3,FUND,A Fund,NYSE,N,CEF,,2010-01-01,2026-12-01,{SEC}0000000003",
            "stocks,4,NOCIK,No Cik,NYSE,N,Domestic Common Stock,,2010-01-01,2026-12-01,",
            f"stocks,5,PINK,Pink Inc,OTC,N,Domestic Common Stock,,2010-01-01,2026-12-01,{SEC}0000000005",
            f"stocks,6,LATE,Late Inc,NYSE,N,Domestic Common Stock,,2023-01-01,2026-12-01,{SEC}0000000006"]
        self.actions = ["2019-03-01,tickerchangefrom,LIVE,Live Inc,,OLDL,", "2020-01-02,dividend,LIVE,Live Inc,0.1,,"]
        self.stocks = {"LIVE": self.days, "GONE1": [d for d in self.days if d <= date(2019, 6, 3)],
                       "FUND": self.days, "PINK": self.days, "NOCIK": self.days}
        self.write()

    def write(self, zipped: bool = True, factor=lambda ticker, day: 1.0) -> None:
        lines = ["ticker,date,open,high,low,close,volume,closeadj,closeunadj,lastupdated"]
        for ticker, days in self.stocks.items():
            for day in reversed(days):  # the page promises no row order
                lines.append(f"{ticker},{day},1,1,1,10,1000,9,{10 * factor(ticker, day)},2026-12-01")
        tables = {"tickers": [TICKER_HEAD, *self.tickers], "stocks": lines,
                  "actions": ["date,action,ticker,name,value,contraticker,contraname", *self.actions]}
        for name, content in tables.items():
            text = "\n".join(content)
            if zipped:
                with zipfile.ZipFile(self.source / f"{name}.csv.zip", "w") as archive:
                    archive.writestr(f"{name}.csv", text)
            else:
                (self.source / f"{name}.csv").write_text(text, encoding="utf-8")


class Companies(Download):
    def test_listed_common_stocks_of_those_years_including_the_delisted(self):
        found = fch.companies(self.source)
        self.assertEqual({c["ticker"]: c["cik"] for c in found}, {"LIVE": 1, "GONE1": 2, "NOCIK": None})
        self.assertEqual({c["ticker"] for c in found if c["delisted"]}, {"GONE1"})

    def test_a_file_without_an_expected_column_is_refused(self):
        with zipfile.ZipFile(self.source / "tickers.csv.zip", "w") as archive:
            archive.writestr("tickers.csv", "ticker,name\nLIVE,Live Inc")
        with self.assertRaisesRegex(ValueError, "isdelisted"):
            fch.companies(self.source)

    def test_the_symbols_a_company_traded_under(self):
        names = {c["ticker"]: c["symbols"] for c in fch.companies(self.source)}
        self.assertEqual(names["LIVE"], [("OLDL", date.min, date(2019, 2, 28)), ("LIVE", date(2019, 3, 1), date.max)])
        self.assertEqual(names["GONE1"], [("GONE", date.min, date.max)])  # the number only marks a reused ticker

    def test_two_renames_make_three_periods(self):
        periods = fch.symbols_used("NEW", [(date(2020, 5, 1), "MID"), (date(2019, 3, 1), "OLD")])
        self.assertEqual([p[0] for p in periods], ["OLD", "MID", "NEW"])
        self.assertEqual(periods[1][1:], (date(2019, 3, 1), date(2020, 4, 30)))


class Prices(Download):
    def test_days_are_sorted_and_cut_before_the_stores_first_day(self):
        for zipped in (True, False):
            with self.subTest(zipped=zipped):
                for path in self.source.iterdir():
                    path.unlink()
                self.write(zipped)
                prices = fch.read_prices(self.source, {"LIVE", "GONE1"})
                self.assertEqual(set(prices), {"LIVE", "GONE1"})
                self.assertEqual(prices["LIVE"]["days"], [d for d in self.days if d <= fch.LAST_CLOSE])
                self.assertEqual(prices["LIVE"]["closes"][0], 10.0)

    def test_the_split_factor_is_the_traded_close_over_the_adjusted_one(self):
        split = date(2020, 6, 1)
        self.write(factor=lambda ticker, day: 4.0 if day < split else 1.0)
        splits = fch.read_prices(self.source, {"LIVE"})["LIVE"]["splits"]
        import fundamental_lab as fl
        self.assertEqual(fl.split_on(splits, "2018-02-01"), 4.0)
        self.assertEqual(fl.split_on(splits, "2020-05-29"), 4.0)
        self.assertEqual(fl.split_on(splits, "2020-06-01"), 1.0)
        self.assertEqual(fl.split_on(splits, "2026-11-01"), 1.0)

    def test_a_split_after_the_window_still_counts(self):
        self.write(factor=lambda ticker, day: 2.0 if day < date(2021, 12, 1) else 1.0)
        prices = fch.read_prices(self.source, {"LIVE"})["LIVE"]
        self.assertEqual(prices["splits"][0][2], 2.0)
        self.assertEqual(prices["splits"][-1][2], 1.0)
        self.assertLessEqual(prices["days"][-1], fch.LAST_CLOSE)

    def test_the_calendar_is_the_days_most_companies_traded(self):
        prices = {f"T{i}": {"days": self.days[:50]} for i in range(9)}
        prices["ODD"] = {"days": self.days[:50] + [self.days[49] + timedelta(days=30)]}
        self.assertEqual(fch.calendar_of(prices), self.days[:50])


class Reports(unittest.TestCase):
    def test_each_report_comes_from_the_symbol_in_use_that_day(self):
        store = fsi.ShortStore({"symbols": {
            "OLDL": {"rows": [report("2019-01-31", 1.0), report("2019-06-28", 99.0)]},
            "LIVE": {"rows": [report("2018-01-31", 88.0), report("2019-06-28", 2.0)]}}})
        company = {"symbols": fch.symbols_used("LIVE", [(date(2019, 3, 1), "OLDL")]),
                   "first": date(2018, 6, 1), "last": date(2026, 12, 1)}
        self.assertEqual([(r[0], r[fsi.ADV]) for r in fch.reports_of(company, store)], [("2019-01-31", 1.0), ("2019-06-28", 2.0)])

    def test_a_reused_ticker_does_not_lend_its_reports_to_the_delisted_company(self):
        store = fsi.ShortStore({"symbols": {"GONE": {"rows": [report("2019-05-31", 1.0), report("2021-05-28", 9.0)]}}})
        company = {"symbols": fch.symbols_used("GONE", []), "first": date(2010, 1, 1), "last": date(2019, 6, 3)}
        self.assertEqual([r[0] for r in fch.reports_of(company, store)], ["2019-05-31"])


class Judging(Download):
    def setUp(self):
        super().setUp()
        for cik in (1, 2):
            path = self.source / "companyfacts" / f"CIK{cik:010d}.json.gz"
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(gzip.compress(json.dumps(facts(("2018-01-05", 1_000_000))).encode()))
        store = {"symbols": {s: {"rows": [report("2018-01-31", 500.0), report("2018-02-15", 700.0)]} for s in ("OLDL", "GONE")}}
        (self.source / "finra.json.gz").write_bytes(gzip.compress(json.dumps(store).encode()))

    def test_rows_of_living_and_delisted_companies(self):
        rows, calendar, has_delisted, coverage = fch.history_rows(self.root, self.source, 1)
        self.assertTrue(has_delisted)
        self.assertEqual(calendar[-1], fch.LAST_CLOSE)
        march = {r["ticker"]: r for r in rows if r["date"] == "2018-03-01"}
        self.assertEqual(set(march), {"LIVE", "GONE1"})
        self.assertAlmostEqual(march["GONE1"]["turnover"], 0.0007)
        self.assertEqual(march["LIVE"]["market_cap"], 10_000_000)
        self.assertTrue(any(r["stopped"] for r in rows if r["ticker"] == "GONE1"))
        self.assertEqual(len({r["date"] for r in rows}), 42)
        self.assertEqual(coverage, {"companies": 3, "delisted": 1, "read": 2, "without_cik_listed": 1})

    def test_survivors_only_is_noticed(self):
        self.tickers = [t for t in self.tickers if "GONE1" not in t]
        self.write()
        self.assertFalse(fch.history_rows(self.root, self.source, 1)[2])

    def test_what_is_still_missing_is_listed_without_reading_prices(self):
        (self.source / "companyfacts" / "CIK0000000002.json.gz").unlink()
        (self.source / "stocks.csv.zip").unlink()
        need = fch.missing_inputs(self.root, self.source)
        self.assertEqual(need["ciks"], [2])
        self.assertEqual(need["symbols"], ["LIVE"])
        self.assertEqual(need["without_cik"], ["NOCIK"])

    def test_uncalibrated_code_does_not_read_the_download(self):
        with self.assertRaises(fct.NotCalibrated):
            fch.judge_history(self.root, self.source, 1)

    def test_too_few_companies_end_as_insufficient_without_any_return(self):
        path = self.root / fct.OUT / "calibration.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"ok": True, "code_sha256": fct.code_sha()}))
        out = fch.judge_history(self.root, self.source, 1)
        self.assertEqual((out["sample"], out["result"]["verdict"]), ("history", "insufficient"))
        self.assertNotIn("diff_pct", json.dumps(out))
        self.assertEqual(fch.judge_history(self.root, self.source, 1), out)

    def test_the_check_command_counts_what_is_missing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fch.main(["check", "--source", str(self.source), "--root", str(self.root)])
        found = json.loads(out.getvalue())
        self.assertEqual((code, found["companies"], found["delisted"], found["symbols"], found["ciks"]), (0, 3, 1, 1, 0))
        self.assertEqual(found["without_cik_examples"], ["NOCIK"])

    def test_the_judge_command_refuses_uncalibrated_code(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fch.main(["judge", "--source", str(self.source), "--root", str(self.root)])
        self.assertEqual((code, json.loads(out.getvalue())["status"]), (2, "not_calibrated"))


class Permits:
    """A limiter that gives the answers it was built with, then permits."""

    def __init__(self, *reasons: str) -> None:
        self.reasons, self.results = list(reasons), []

    def permit(self, provider: str, *, max_interval_wait_seconds: float = 0.0) -> RateDecision:
        reason = self.reasons.pop(0) if self.reasons else "permitted"
        return RateDecision(provider, reason == "permitted", reason, "", None, 0, 0, 0, 0)

    def record_result(self, provider: str, status: str) -> None:
        self.results.append(status)


class Facts(unittest.TestCase):
    def run_fetch(self, limiter: Permits, answers: dict) -> tuple[dict, list[str], list[float]]:
        def fetch(cik: int) -> dict:
            if isinstance(answers[cik], Exception):
                raise answers[cik]
            return answers[cik]
        waits: list[float] = []
        with tempfile.TemporaryDirectory() as tmp:
            counts = fch.fetch_facts(sorted(answers), Path(tmp), fetch, limiter, waits.append)
            return counts, sorted(p.name for p in Path(tmp).glob("*.json.gz")), waits

    def test_a_company_without_facts_is_counted_and_the_rest_go_on(self):
        limiter = Permits("minute_budget_exhausted", "minimum_interval")
        counts, files, waits = self.run_fetch(limiter, {1: RuntimeError("HTTP 404"), 2: {"facts": {}}, 3: OSError("x")})
        self.assertEqual(counts, {"downloaded": 1, "absent": 1, "failed": 1, "left": 0})
        self.assertEqual((files, len(waits)), (["CIK0000000002.json.gz"], 2))
        self.assertEqual(limiter.results, ["ok", "ok", "failed"])

    def test_a_refusal_or_a_spent_day_stops_the_pass(self):
        counts, _, _ = self.run_fetch(Permits(), {1: RuntimeError("HTTP 429"), 2: {}})
        self.assertEqual(counts, {"downloaded": 0, "absent": 0, "failed": 0, "left": 2})  # the refused one still waits
        counts, _, _ = self.run_fetch(Permits("daily_budget_exhausted"), {1: {}, 2: {}})
        self.assertEqual(counts["left"], 2)


if __name__ == "__main__":
    unittest.main()
