"""The reading before the open: every held or proposed company ends in one state, and a gap is never silent."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import gzip
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest import mock
from urllib.error import HTTPError

import jarvis
import jarvis_facts
import jarvis_report
import press_release_reader as prr
import results_today as rt
from tests.test_press_release_reader import fact, facts, table

NY = rt.NEW_YORK
MORNING = datetime(2026, 12, 23, 1, 30, tzinfo=NY)   # a Wednesday, after the nightly
PREOPEN = datetime(2026, 12, 23, 8, 40, tzinfo=NY)
CIKS = {"ACN": 1467373, "GOOG": 1652044, "GOOGL": 1652044, "WB": 1595761, "IRM": 1020569, "ZZZ": 77}
ACN_1 = "0001467373-26-000001"
ACN_PAGE = table(["", "November 30, 2026", "November 30, 2025"], [
    ["Revenues", "19,400", "18,700"], ["Net income", "2,440", "2,212"], ["Diluted", "4.06", "3.54"]])


def filing(accession: str, accepted: str, form: str = "8-K", items: str = "2.02,9.01") -> dict:
    return {"accessionNumber": accession, "acceptanceDateTime": accepted, "form": form, "items": items,
            "filingDate": accepted[:10]}


class Sec:
    """The SEC's pages of a test: the list of filings by CIK, one index page and one exhibit per accession."""

    def __init__(self, filings: dict[str, list[dict]] | None = None, exhibits: dict[str, str] | None = None) -> None:
        self.filings, self.exhibits, self.urls, self.failing = filings or {}, exhibits or {}, [], set()

    def __call__(self, url: str) -> str:
        self.urls.append(url)
        if any(part in url for part in self.failing):
            raise OSError("no answer")
        if "/submissions/" in url:
            cik = int(url.split("CIK")[1][:10])
            rows = next((v for t, v in self.filings.items() if CIKS[t] == cik), [])
            keys = ("accessionNumber", "acceptanceDateTime", "form", "items", "filingDate")
            return json.dumps({"cik": cik, "filings": {"recent": {k: [r[k] for r in rows] for k in keys}}})
        accession = next(a for a in self.exhibits if a.replace("-", "") in url)
        if url.endswith("-index.htm"):
            link = f'<a href="/Archives/{accession.replace("-", "")}/ex.htm">ex</a>' if self.exhibits[accession] else ""
            return (f'<div class="formGrouping">Item 2.02 Results</div><table class="tableFile"><tr><td>2</td><td>x</td>'
                    f'<td>{link}</td><td>{"EX-99.1" if link else "GRAPHIC"}</td></tr></table>')
        return self.exhibits[accession]

    def asked(self) -> list[int]:
        return [int(u.split("CIK")[1][:10]) for u in self.urls if "/submissions/" in u]


def acn(accepted: str = "2026-12-22T21:45:00.000Z") -> Sec:
    return Sec({"ACN": [filing(ACN_1, accepted)]}, {ACN_1: ACN_PAGE})


class Root(unittest.TestCase):
    """A small copy of the project's files: one position, no candidates, the SEC's tickers, one companyfacts."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.positions({"ACN": {"agent": "periklis", "direction": "long", "opened_session": "2026-12-01"}})
        self.board("yankos", [])
        self.board("periklis", [])
        self.waits: list[float] = []
        self.write("cache/sec_company_tickers_exchange.json", {"fields": ["cik", "name", "ticker", "exchange"], "data": [
            [cik, t, t, "NYSE"] for t, cik in CIKS.items()]})
        rows = [("2025-09-01", "2025-11-30", 18_700e6, 2_212e6, 3.54, "2025-12-18"),
                ("2025-12-01", "2026-02-28", 18_000e6, 2_000e6, 3.2, "2026-03-20"),
                ("2026-03-01", "2026-05-31", 18_500e6, 2_100e6, 3.4, "2026-06-20"),
                ("2026-06-01", "2026-08-31", 18_100e6, 2_050e6, 3.3, "2026-09-25"),
                ("2025-06-01", "2025-08-31", 17_900e6, 2_010e6, 3.1, "2025-09-25")]
        self.companyfacts("ACN", facts(Revenues=[fact(a, b, r, f) for a, b, r, n, e, f in rows],
                                       NetIncomeLoss=[fact(a, b, n, f) for a, b, r, n, e, f in rows],
                                       EarningsPerShareDiluted=[fact(a, b, e, f) for a, b, r, n, e, f in rows]))

    def write(self, rel: str, payload: object) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")

    def positions(self, held: dict) -> None:
        self.write("data/paper_positions.json", held)

    def board(self, agent: str, tickers: list[str]) -> None:
        self.write(f"output/{agent}_strategy_latest.json", {"results": [
            {"ticker": t, "post_gate_verdict": "candidate"} for t in tickers]})

    def companyfacts(self, ticker: str, raw: dict) -> None:
        path = self.root / "cache" / "sec_companyfacts" / f"CIK{CIKS[ticker]:010d}.json.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(json.dumps(raw).encode()))

    def journal(self, right: int, wrong: int) -> None:
        with closing(sqlite3.connect(self.root / "data" / "earnings_journal.db")) as conn:
            prr.schema(conn)
            conn.execute("DELETE FROM press_release")
            conn.executemany("INSERT INTO press_release (accession, ticker, cik, filed, numbers_json, status, recorded_at,"
                             " reader_version) VALUES (?,'T','1','2026-12-01',?,'read','x',?)", [
                                 (str(i), json.dumps({"revenue": {"check": "confirmed" if i < right else "differs"}}),
                                  prr.READER_VERSION) for i in range(right + wrong)])
            conn.commit()

    def run_at(self, sec: Sec, now: datetime = MORNING, label: str = "morning", seconds: float = 300,
               tick: float = 0.0) -> dict:
        moment = [now]

        def clock() -> datetime:
            moment[0] += timedelta(seconds=tick)
            return moment[0]

        def sleep(seconds: float) -> None:
            self.waits.append(seconds)
            moment[0] += timedelta(seconds=seconds)
        return rt.run(self.root, label, fetch=sec, until=now + timedelta(seconds=seconds), clock=clock, sleep=sleep)

    def states(self, summary: dict) -> dict[str, str]:
        return {c["ticker"]: c["state"] for c in summary["companies"]}


class ReadingTests(Root):
    def test_a_held_company_that_reported_is_explained(self):
        got = self.run_at(acn())
        report = got["reports"][0]
        self.assertEqual((report["ticker"], report["state"], report["announced"], report["view"]),
                         ("ACN", "read", "2026-12-22", "with"))
        self.assertEqual(report["position"], {"agent": "periklis", "direction": "long", "since": "2026-12-01"})
        self.assertIn("Έσοδα 19,4 δισ., +3,7% από πέρυσι.", report["sentences"])
        self.assertIn("Περίπου ίδιος ρυθμός με το προηγούμενο τρίμηνο (+1,1%).", report["sentences"])
        self.assertNotIn("νόμισμα", " ".join(report["sentences"]))
        self.assertEqual(got["counts"], {"read": 1})
        text = (self.root / "output" / "results_today_latest.md").read_text(encoding="utf-8")
        for words in ("Ανάγνωση 23/12 στις 08:30", "**ACN** · ανακοίνωσε 22/12", "periklis, long από 1/12",
                      "υπέρ της θέσης", "ex.htm"):
            self.assertIn(words, text)
        self.assertEqual(rt.latest(self.root)["reports"], got["reports"])
        self.assertFalse(got["active_decisions_changed"])

    def test_the_second_reading_opens_nothing_twice_and_still_shows_the_first(self):
        sec = acn()
        self.run_at(sec)
        sec.urls.clear()
        got = self.run_at(sec, PREOPEN, "preopen")
        self.assertEqual(len(sec.urls), 1)  # the list of filings only
        self.assertEqual([r["ticker"] for r in got["reports"]], ["ACN"])

    def test_only_results_since_the_last_reading_before_an_open(self):
        old = filing("0001467373-26-000000", "2026-12-22T13:39:00.000Z")          # 08:39 New York, yesterday
        other = filing("0001467373-26-000002", "2026-12-22T21:00:00.000Z", items="5.02")
        got = self.run_at(Sec({"ACN": [old, other]}))
        self.assertEqual((self.states(got), got["reports"]), ({"ACN": "no_news"}, []))
        self.assertIn("Κανένα νέο δελτίο αποτελεσμάτων (8-K 2.02 ή 6-K) στη μία εταιρεία", rt.render(got))
        undated = {**filing("0001467373-26-000003", "2026-12-22T21:00:00.000Z"), "acceptanceDateTime": ""}
        got = self.run_at(Sec({"ACN": [undated]}, {"0001467373-26-000003": ACN_PAGE}))
        self.assertEqual(self.states(got), {"ACN": "read"})  # no time: the filing day decides

    def test_a_release_of_a_day_the_computer_was_off_is_found(self):
        self.run_at(Sec(), MORNING - timedelta(days=5))
        got = self.run_at(acn("2026-12-21T12:00:00.000Z"))
        self.assertEqual(self.states(got), {"ACN": "read"})

    def test_an_old_release_of_a_company_not_asked_for_weeks_is_no_news(self):
        self.run_at(Sec(), MORNING - timedelta(days=30))
        self.assertEqual(self.states(self.run_at(acn("2026-12-10T12:00:00.000Z"))), {"ACN": "no_news"})

    def test_a_page_that_does_not_open_is_said_and_tried_again_the_next_day(self):
        sec = acn("2026-12-22T12:00:00.000Z")
        sec.failing.add("ex.htm")
        got = self.run_at(sec, PREOPEN - timedelta(days=1), "preopen")
        self.assertEqual((self.states(got), got["reports"][0]["state"]), ({"ACN": "not_opened"}, "not_opened"))
        self.assertIn("δεν άνοιξε", rt.render(got))
        sec.failing.clear()
        self.assertEqual(self.states(self.run_at(sec, PREOPEN, "preopen")), {"ACN": "read"})

    def test_no_page_is_opened_after_the_end(self):
        sec = acn()
        got = self.run_at(sec, seconds=50, tick=20)  # the list in time, the page not
        self.assertEqual((self.states(got), len(sec.urls), self.waits), ({"ACN": "not_opened"}, 1, []))

    def test_results_that_cannot_be_read_are_listed_with_their_link(self):
        self.positions({"IRM": {"agent": "yankos", "direction": "long", "opened_session": "2026-12-01"}})
        for n, (page, why) in enumerate((("", "δεν έχει συνημμένο δελτίο"),
                                         ("<p>pictures</p>", "κανένα νούμερο που να αποδεικνύεται"))):
            accession = f"0001020569-26-00000{n}"
            got = self.run_at(Sec({"IRM": [filing(accession, "2026-12-22T21:45:00.000Z")]}, {accession: page}))
            self.assertEqual(self.states(got), {"IRM": "not_readable"})
            text = rt.render(got)
            self.assertIn(why, text)
            self.assertIn("(https://www.sec.gov/", text)

    def test_a_damaged_companyfacts_file_stops_nobody(self):
        (self.root / "cache/sec_companyfacts" / f"CIK{CIKS['ACN']:010d}.json.gz").write_bytes(b"\x1f\x8bbroken")
        self.board("yankos", ["IRM"])
        self.assertEqual(self.states(self.run_at(acn())), {"ACN": "not_readable", "IRM": "no_news"})

    def test_a_6k_without_figures_is_not_called_results(self):
        self.positions({})
        self.board("yankos", ["WB"])
        sec = Sec({"WB": [filing("0001595761-26-000001", "2026-12-22T11:00:00.000Z", "6-K", ""),
                          filing("0001595761-26-000002", "2026-12-22T21:00:00.000Z", "6-K", "")]},
                  {"0001595761-26-000001": "<p>x</p>", "0001595761-26-000002": "<p>a new director</p>"})
        got = self.run_at(sec)
        self.assertEqual((self.states(got), got["counts"]), ({"WB": "foreign_report"}, {"foreign_report": 1}))
        self.assertIn("6-K χωρίς νούμερα αποτελεσμάτων", rt.render(got))

    def test_two_tickers_of_one_company_are_asked_once(self):
        self.positions({t: {"agent": "yankos", "direction": d, "opened_session": "2026-12-01"}
                        for t, d in (("GOOG", "long"), ("GOOGL", "short"))})
        self.companyfacts("GOOG", prr.load_facts(self.root / "cache/sec_companyfacts", str(CIKS["ACN"])))
        sec = Sec({"GOOG": [filing("0001652044-26-000001", "2026-12-22T21:45:00.000Z")]}, {"0001652044-26-000001": ACN_PAGE})
        got = self.run_at(sec)
        self.assertEqual(sec.asked(), [CIKS["GOOG"]])
        self.assertEqual([(r["ticker"], r["view"]) for r in got["reports"]], [("GOOG", "with"), ("GOOGL", "against")])

    def test_time_runs_out_and_the_rest_come_first_the_next_time(self):
        self.board("yankos", ["IRM", "ZZZ", "WB"])
        got = self.run_at(Sec(), seconds=100, tick=40)
        states = self.states(got)
        self.assertEqual(states["ACN"], "no_news")  # the held company first
        late = [t for t, s in states.items() if s == "not_asked"]
        self.assertTrue(late)
        self.assertIn("τελείωσε ο χρόνος", rt.render(got))
        sec = Sec()
        self.run_at(sec, PREOPEN, "preopen")
        self.assertEqual(sec.asked()[:len(late)], [CIKS[t] for t in late])
        self.assertEqual(len(sec.asked()), 4)

    def test_the_sec_stops_answering(self):
        self.board("yankos", ["IRM", "ZZZ", "WB", "GOOG"])
        sec = Sec()
        sec.failing.add("submissions")
        got = self.run_at(sec, seconds=120)
        self.assertEqual((self.waits, got["counts"]), ([5, 15, 30, 30, 30, 10], {"not_asked": 5}))  # until the end
        self.assertEqual({c["reason"] for c in got["companies"]}, {rt.NO_ANSWER})
        self.assertNotIn("Κανένα νέο", rt.render(got))

    def test_one_company_alone_is_tried_until_the_end(self):
        sec = Sec()
        sec.failing.add("submissions")
        self.run_at(sec, seconds=120)
        self.assertEqual(self.waits, [5, 15, 30, 30, 30, 10])

    def test_after_a_refusal_the_companys_other_filings_are_not_opened(self):
        sec, calls = Sec({"ACN": [filing(f"0001467373-26-00000{n}", "2026-12-22T21:45:00.000Z") for n in (1, 2, 3)]}), []

        def fetch(url: str) -> str:
            calls.append(url)
            if len(calls) == 2:
                raise rt.Refused("429")
            return sec(url)
        self.assertEqual((self.states(self.run_at(fetch)), len(calls)), ({"ACN": "not_opened"}, 2))

    def test_a_company_that_does_not_answer_stops_nobody(self):
        self.board("yankos", ["IRM", "ZZZ", "WB", "GOOG"])
        sec = Sec()
        sec.failing.add(f"CIK{CIKS['ACN']:010d}")
        got = self.run_at(sec)
        self.assertEqual((sec.asked().count(CIKS["ACN"]), got["counts"]), (1 + rt.TRIES + 1, {"not_asked": 1, "no_news": 4}))
        self.assertEqual(self.waits, [5, 5, 5, 60])  # nobody had answered yet; three times; once more after a minute
        self.assertEqual([c["ticker"] for c in got["companies"]], ["ACN", "IRM", "ZZZ", "WB", "GOOG"])

    def test_refusals_of_the_first_seconds_lose_nobody(self):  # no network yet, or another program holds the turn
        self.board("yankos", ["IRM", "ZZZ", "WB", "GOOG"])
        sec, calls = acn(), []

        def fetch(url: str) -> str:
            calls.append(url)
            if len(calls) <= 6:
                raise RuntimeError("SEC rate limit")
            return sec(url)
        self.assertEqual(self.run_at(fetch)["counts"], {"read": 1, "no_news": 4})

    def test_tries_while_nobody_answered_do_not_count(self):
        self.positions({t: {"agent": "yankos", "direction": "long"} for t in ("GOOG", "GOOGL")})
        calls = []

        def fetch(url: str) -> str:  # down for seven requests, one answer, one more failure
            calls.append(url)
            if len(calls) <= 7 or len(calls) == 9:
                raise OSError("no answer")
            return Sec()(url)
        with mock.patch.object(rt, "new_filings", side_effect=lambda page, since: []):
            self.assertEqual(self.run_at(fetch)["counts"], {"no_news": 2})

    def test_only_the_first_answer_clears_the_tries(self):
        self.board("yankos", ["IRM", "ZZZ"])
        asked = []

        def fetch(url: str) -> str:  # ACN never answers; IRM the third time, when the SEC has long been answering
            asked.append(url)
            if f"{CIKS['ACN']:010d}" in url or f"{CIKS['IRM']:010d}" in url and sum(u == url for u in asked) < 3:
                raise OSError("no answer")
            return Sec()(url)
        self.assertEqual(self.run_at(fetch)["counts"], {"no_news": 2, "not_asked": 1})
        self.assertEqual(sum(f"{CIKS['ACN']:010d}" in url for url in asked), 1 + rt.TRIES + 1)

    def test_one_failure_long_ago_is_not_why_the_time_ended(self):
        self.board("yankos", ["IRM", "ZZZ"])
        sec = Sec()
        sec.failing.add(f"CIK{CIKS['ACN']:010d}")
        got = self.run_at(sec, seconds=9.5, tick=1)  # ACN fails, IRM answers, then the time is over
        self.assertEqual([(c["ticker"], c["state"], c["reason"]) for c in got["companies"]][1:],
                         [("IRM", "no_news", None), ("ZZZ", "not_asked", rt.NO_TIME)])

    def test_companies_that_never_answer_do_not_use_up_the_time(self):
        self.board("yankos", ["IRM", "ZZZ", "WB", "GOOG"])
        sec = Sec()
        sec.failing |= {f"CIK{CIKS[t]:010d}" for t in ("IRM", "ZZZ", "WB")}
        self.assertEqual(self.run_at(sec)["counts"], {"no_news": 2, "not_asked": 3})
        self.assertEqual((set(self.waits[:-1]), self.waits[-1], sum(self.waits) < 120), ({5}, rt.LAST_WAIT, True))

    def test_a_trouble_of_a_minute_does_not_cost_the_last_companies(self):
        moment, sec = [MORNING], Sec()
        self.board("yankos", ["IRM", "ZZZ", "WB"])

        def fetch(url: str) -> str:  # ACN answers, then the SEC is down for a minute
            if sec.urls and moment[0] < MORNING + timedelta(seconds=60):
                raise OSError("no answer")
            return sec(url)

        def sleep(seconds: float) -> None:
            moment[0] += timedelta(seconds=seconds)
        got = rt.run(self.root, "preopen", fetch=fetch, until=MORNING + timedelta(seconds=600), clock=lambda: moment[0],
                     sleep=sleep)
        self.assertEqual(got["counts"], {"no_news": 4})
        self.assertLess(moment[0], MORNING + timedelta(seconds=150))

    def test_the_last_wait_never_passes_the_end_nor_follows_a_refusal(self):
        self.board("yankos", ["IRM", "ZZZ"])
        sec = Sec()
        sec.failing.add(f"CIK{CIKS['ACN']:010d}")
        self.run_at(sec, seconds=40)
        self.assertEqual(self.waits, [5, 5, 5, 25])
        self.waits.clear()
        asked = []

        def fetch(url: str) -> str:  # ACN is given up, then the SEC refuses
            asked.append(url)
            if f"{CIKS['IRM']:010d}" in url and sum(u == url for u in asked) > 3:
                raise rt.Refused("429")
            if f"{CIKS['ZZZ']:010d}" not in url:
                raise OSError("no answer")
            return Sec()(url)
        self.assertEqual(self.run_at(fetch)["counts"], {"no_news": 1, "not_asked": 2})
        self.assertNotIn(rt.LAST_WAIT, self.waits)

    def test_a_page_not_published_yet_stops_nobody_else(self):  # 403, seventh review 2026-12-23
        self.board("yankos", ["IRM", "ZZZ", "WB", "GOOG"])
        sec, limiter = acn(), mock.Mock()

        def fetch(url: str) -> str:
            if "/Archives/" in url:
                raise HTTPError(url, 403, "forbidden", None, None)
            return sec(url)
        got = self.run_at(rt.told(fetch, limiter))
        self.assertEqual(self.states(got), {"ACN": "not_opened", "IRM": "no_news", "ZZZ": "no_news", "WB": "no_news",
                                            "GOOG": "no_news"})
        self.assertFalse(limiter.record_result.called)

    def test_a_list_that_opens_only_later_is_still_said(self):
        with mock.patch.object(rt, "gaps", side_effect=[["οι θέσεις που κρατάμε"], []]):
            self.assertEqual(self.run_at(Sec())["gaps"], ["οι θέσεις που κρατάμε"])

    def test_a_page_that_opens_the_second_time(self):
        sec, calls = acn(), []

        def fetch(url: str) -> str:
            calls.append(url)
            if len(calls) == 2:
                raise OSError("no answer")
            return sec(url)
        self.assertEqual((self.states(self.run_at(fetch)), len(sec.asked()), self.waits), ({"ACN": "read"}, 1, [5]))

    def test_too_many_requests_stops_at_once(self):
        self.board("yankos", ["IRM", "ZZZ"])
        for allowed, state in ((0, "not_asked"), (1, "not_opened")):  # refused on the list, refused on a page
            sec, calls = acn(), []

            def fetch(url: str, sec: Sec = sec, calls: list = calls, allowed: int = allowed) -> str:
                calls.append(url)
                if len(calls) > allowed:
                    raise rt.Refused("429")
                return sec(url)
            got = self.run_at(fetch)
            self.assertEqual((len(calls), self.waits), (allowed + 1, []))
            self.assertEqual(self.states(got), {"ACN": state, "IRM": "not_asked", "ZZZ": "not_asked"})
            self.assertIn("ζήτησε να σταματήσουμε", rt.render(got))

    def test_what_the_morning_found_stays_when_the_sec_does_not_answer_before_the_open(self):
        self.board("yankos", ["IRM"])
        self.run_at(acn())
        down = Sec()
        down.failing.add("sec.gov")
        for got in (self.run_at(down, PREOPEN, "preopen"), rt.run(self.root, "preopen", fetch=None, until=PREOPEN,
                                                                 clock=lambda: PREOPEN, why_not="x")):
            text = rt.render(got)
            self.assertEqual(got["counts"], {"not_asked": 2})
            self.assertIn("Έσοδα 19,4", text)
            self.assertIn("Δεν ξαναρωτήθηκε 1", text)
            self.assertIn("Δεν ρωτήθηκε 1", text)
            self.assertIn("Έσοδα 19,4", "\n".join(rt.answer(self.root, "ACN")))
        self.assertEqual(rt.run(self.root, "morning", fetch=None, until=MORNING, clock=lambda: MORNING + timedelta(days=1),
                                why_not="x")["reports"], [])  # another session's page

    def test_both_readings_of_a_session_look_back_equally_far(self):  # the computer was off since Friday
        self.run_at(Sec(), MORNING - timedelta(days=5))
        sec = acn("2026-12-21T12:00:00.000Z")
        for now, label in ((MORNING, "morning"), (PREOPEN, "preopen")):
            self.assertEqual(self.states(self.run_at(sec, now, label)), {"ACN": "read"}, label)

    def test_a_list_of_companies_that_cannot_be_read_is_said(self):
        self.board("yankos", ["IRM"])
        self.assertEqual(self.run_at(Sec())["gaps"], [])
        (self.root / "data" / "paper_positions.json").write_text('{"ACN": {"agent"', encoding="utf-8")
        got = self.run_at(Sec())
        self.assertEqual(self.states(got), {"IRM": "no_news"})
        self.assertIn("Δεν διαβάστηκαν οι θέσεις που κρατάμε", rt.render(got))
        self.assertIn("Δεν διαβάστηκαν", "\n".join(rt.answer(self.root, "ACN")))
        self.assertNotIn("Δεν διαβάστηκαν", "\n".join(rt.answer(self.root, "IRM")))
        (self.root / "data" / "paper_positions.json").unlink()
        (self.root / "output" / "yankos_strategy_latest.json").unlink()
        self.write("output/periklis_strategy_latest.json", {"status": "failed"})
        text = rt.render(self.run_at(Sec()))
        self.assertIn("οι θέσεις που κρατάμε και οι υποψήφιοι του Yankos και οι υποψήφιοι του Periklis", text)
        self.assertNotIn("Δεν υπάρχουν", text)

    def test_an_explanation_that_fails_stops_nobody(self):
        self.board("yankos", ["IRM"])
        with mock.patch.object(rt.results_explainer, "explain", side_effect=KeyError("x")):
            got = self.run_at(acn())
        self.assertEqual(self.states(got), {"ACN": "not_readable", "IRM": "no_news"})
        self.assertIn("η εξήγηση απέτυχε. [δελτίο](https://www.sec.gov/", rt.render(got))

    def test_the_page_keeps_the_order_of_the_positions(self):
        held = {"agent": "yankos", "direction": "long", "opened_session": "2026-12-01"}
        self.positions({"ACN": held, "GOOG": held})
        self.companyfacts("GOOG", prr.load_facts(self.root / "cache/sec_companyfacts", str(CIKS["ACN"])))
        second = "0001652044-26-000001"
        sec = Sec({"ACN": [filing(ACN_1, "2026-12-22T21:45:00.000Z")], "GOOG": [filing(second, "2026-12-22T21:45:00.000Z")]},
                  {ACN_1: ACN_PAGE, second: ACN_PAGE})
        self.assertEqual(self.states(self.run_at(sec, seconds=100, tick=20)), {"ACN": "read", "GOOG": "not_asked"})
        sec.urls.clear()
        got = self.run_at(sec, PREOPEN, "preopen")
        self.assertEqual(sec.asked(), [CIKS["GOOG"], CIKS["ACN"]])
        self.assertEqual([r["ticker"] for r in got["reports"]], ["ACN", "GOOG"])

    def test_an_answer_of_another_shape_is_not_no_news(self):
        for answer in ("{}", '{"filings": {"recent": {}}}', "<html>busy</html>"):
            self.assertEqual(self.states(self.run_at(lambda url, a=answer: a)), {"ACN": "not_asked"})

    def test_a_company_the_sec_does_not_know(self):
        self.positions({"BRK.B": {"direction": "long"}, "XXXX": {"direction": "long"}})
        self.write("cache/sec_company_tickers_exchange.json", {"fields": ["cik", "ticker"], "data": [[5, "BRK-B"]]})
        got = self.run_at(Sec())
        self.assertEqual(self.states(got), {"BRK.B": "no_news", "XXXX": "not_asked"})
        self.assertIn("δεν βρέθηκε στον κατάλογο της SEC", rt.render(got))

    def test_a_nightly_that_ends_before_seven_belongs_to_the_day_that_opens(self):
        early = datetime(2026, 12, 22, 23, 30, tzinfo=NY)  # 06:30 in Athens on the 23rd
        sec = acn()
        self.assertEqual((self.run_at(sec, early)["session_date"], self.run_at(sec, PREOPEN)["session_date"]),
                         ("2026-12-23", "2026-12-23"))
        old = Sec({"ACN": [filing(ACN_1, "2026-12-22T12:00:00.000Z")]}, {ACN_1: ACN_PAGE})  # before the last open
        with closing(sqlite3.connect(self.root / rt.STORE)) as conn:
            conn.execute("DELETE FROM asked")
            conn.commit()
        self.assertEqual(self.states(self.run_at(old, early)), {"ACN": "no_news"})

    def test_nobody_to_ask(self):
        self.positions({})
        got = self.run_at(Sec())
        self.assertEqual((got["companies"], got["reports"]), ([], []))
        self.assertIn("Δεν υπάρχουν", rt.render(got))

    def test_below_the_bar_the_explanations_stop(self):
        sec = acn()
        for right, wrong, stopped in ((189, 11, True), (190, 10, False), (100, 50, False)):  # 150 are too few to judge
            self.journal(right, wrong)
            got = self.run_at(sec)
            self.assertEqual(got["explanations_stopped"], stopped, (right, wrong))
            self.assertEqual("Έσοδα 19,4" in rt.render(got), not stopped)
            self.assertEqual(bool(got["reports"][0]["sentences"]), not stopped)
            self.assertEqual(rt.about(self.root, "ACN") is None, stopped)
        self.assertIn("100 από 150", rt.render(got))

    def test_the_journal_is_only_read_and_may_be_missing(self):
        self.assertIsNone(self.run_at(Sec())["accuracy"])
        self.assertFalse((self.root / "data" / "earnings_journal.db").exists())
        sqlite3.connect(self.root / "data" / "earnings_journal.db").close()
        self.assertIsNone(self.run_at(Sec())["accuracy"])  # an older table, or none

    def test_an_older_explanation_stays_for_the_chat(self):
        self.run_at(acn())
        got = self.run_at(Sec(), MORNING + timedelta(days=2))
        self.assertEqual(got["reports"], [])
        self.assertEqual(rt.about(self.root, "ACN")["announced"], "2026-12-22")
        self.assertIsNone(rt.about(self.root, "IRM"))

    def test_the_chat_never_shows_a_position_that_closed(self):
        self.run_at(acn())
        self.positions({"ACN": {"agent": "yankos", "direction": "short", "opened_session": "2026-12-23"}})
        self.assertEqual((rt.about(self.root, "ACN")["position"]["agent"], rt.about(self.root, "ACN")["view"]),
                         ("yankos", "against"))
        self.positions({})
        self.assertNotIn("θέση", rt.report_text(rt.about(self.root, "ACN")))

    def test_the_answer_about_one_company(self):
        self.board("yankos", ["IRM"])
        self.assertIn("Δεν υπάρχει ακόμα καμία", "\n".join(rt.answer(self.root, "ACN")))
        self.run_at(acn())
        text = "\n".join(rt.answer(self.root, "ACN"))
        self.assertEqual((text.count("Έσοδα 19,4"), "IRM" in text), (1, False))
        self.assertIn("δεν είχε νέο δελτίο", "\n".join(rt.answer(self.root, "IRM")))
        self.assertIn("δεν ήταν στις εταιρείες", "\n".join(rt.answer(self.root, "WB")))
        self.run_at(Sec(), MORNING + timedelta(days=1))
        text = "\n".join(rt.answer(self.root, "ACN"))
        self.assertIn("(8-K 2.02 ή 6-K) στην ανάγνωση για τις 24/12", text)
        self.assertIn("Το τελευταίο δελτίο που διάβασα: **ACN** · ανακοίνωσε 22/12", text)


class JarvisTests(Root):
    """Jarvis shows the reading and answers from the files; he reads no page himself inside his pass."""

    def ask(self, question: str) -> str | None:
        got = jarvis_facts.answer_facts(question, self.root)
        return got and got["answer"]

    def test_the_section_after_the_session(self):
        day = date(2026, 12, 23)
        self.assertIn("δεν έγινε", " ".join(jarvis.results_section(self.root, "after-session", day)["lines"]))
        self.run_at(acn())
        lines = jarvis.results_section(self.root, "after-session", day)["lines"]
        self.assertIn("πριν το σημερινό άνοιγμα δεν έγινε", lines[0])  # only the morning's: said, and still shown
        self.assertIn("Έσοδα 19,4", " ".join(lines))
        self.run_at(acn(), PREOPEN, "preopen")
        self.assertNotIn("δεν έγινε", " ".join(jarvis.results_section(self.root, "after-session", day)["lines"]))
        self.assertIn("δεν έγινε", " ".join(jarvis.results_section(self.root, "after-session", date(2026, 12, 24))["lines"]))
        self.assertNotIn("δεν έγινε", " ".join(jarvis.results_section(self.root, "after-session", date(2026, 12, 25))["lines"]))

    def test_the_morning_report_says_when_todays_reading_did_not_happen(self):
        def lines(today: date) -> str:
            with mock.patch.object(jarvis, "morning_session_day", return_value=today):
                return " ".join(jarvis.results_section(self.root, "after-nightly", date(2026, 12, 22))["lines"])
        self.assertIn("πρωινή ανάγνωση δεν έγινε.", lines(date(2026, 12, 23)))
        self.run_at(acn())
        self.assertNotIn("δεν έγινε", lines(date(2026, 12, 23)))
        self.assertIn("δεν έγινε· δείχνω την προηγούμενη", lines(date(2026, 12, 24)))
        self.assertNotIn("δεν έγινε", lines(date(2026, 12, 26)))  # a Saturday

    def test_the_report_has_the_section_and_a_problem_below_the_bar(self):
        self.run_at(acn(), PREOPEN, "preopen")
        for right, wrong, problem in ((190, 10, False), (189, 11, True)):
            self.journal(right, wrong)
            section = jarvis.results_section(self.root, "after-session", date(2026, 12, 23))
            md, data = jarvis_report.render({"day": "2026-12-23", "sections": {"results": section}})
            self.assertIn("## Αποτελέσματα εταιρειών", md)
            self.assertLess(md.index("## Συνεδρία"), md.index("## Αποτελέσματα εταιρειών"))
            self.assertLess(md.index("## Αποτελέσματα εταιρειών"), md.index("## Τι πήγε στραβά"))
            self.assertEqual("Έσοδα 19,4" in md, not problem)
            self.assertEqual(data["problems"], int(problem))
        self.assertIn("189 από 200", data["problem_lines"][0])
        md, data = jarvis_report.render({"sections": {"results": {"error": "OSError: x"}}})
        self.assertIn("το κομμάτι απέτυχε", md)
        self.assertNotIn("Αποτελέσματα εταιρειών", jarvis_report.render({"sections": {}})[0])

    def test_the_pass_only_reads_files_and_the_reading_comes_before_it(self):
        self.write("jarvis_checks.json", {"schema": "x", "checks": []})
        with mock.patch.object(rt, "read_live", side_effect=AssertionError("asked the SEC")):
            got = jarvis.run_pass("after-nightly", root=self.root, today=date(2026, 12, 22), python="py")
        self.assertIn("lines", got["sections"]["results"])
        order: list[str] = []
        with mock.patch.object(jarvis, "run_results_morning", side_effect=lambda root: order.append("reading")), \
                mock.patch.object(jarvis, "run_pass", side_effect=lambda *a, **k: order.append("pass") or {}), \
                mock.patch.object(jarvis, "run_debate_morning", side_effect=lambda *a: order.append("debate")), \
                mock.patch.object(jarvis, "run_coder_morning"), mock.patch.object(jarvis, "keep_awake"), \
                mock.patch.object(jarvis, "session_expected", return_value=True):
            jarvis.main(["after-nightly", "--root", str(self.root), "--today", "2026-12-22"])
            self.assertEqual(order, ["reading", "pass", "debate"])
            jarvis.main(["after-session", "--root", str(self.root), "--today", "2026-12-22"])
            self.assertEqual(order, ["reading", "pass", "debate", "pass"])

    def test_the_reading_is_a_process_of_its_own_with_an_end(self):
        def go(**outcome) -> tuple[mock.Mock, str]:
            runner = mock.Mock(**outcome)
            with mock.patch("builtins.print") as said:
                jarvis.run_results_morning(self.root, runner)
            return runner, said.call_args.args[0]
        runner, said = go(return_value=subprocess.CompletedProcess([], 0, "[RESULTS] x\n{\"read\": 1}\n", ""))
        self.assertEqual(said, 'RESULTS {"read": 1}')
        args = runner.call_args.args[0]
        self.assertEqual((Path(args[3]).name, args[4:]), ("results_today.py", ["morning", "--root", str(self.root)]))
        self.assertEqual(runner.call_args.kwargs["timeout"], 420)
        _, said = go(return_value=subprocess.CompletedProcess([], 1, "", "Traceback\nOSError: δίσκος\n"))
        self.assertTrue(said.startswith("RESULTS failed: OSError: ") and said.isascii())
        for wrong in (subprocess.TimeoutExpired("x", 420), OSError("x")):  # the pass goes on
            self.assertIn("RESULTS failed: ", go(side_effect=wrong)[1])
        source = Path(jarvis.__file__).read_text(encoding="utf-8")
        self.assertNotIn("results_today.morning", source)
        self.assertNotIn("read_live", source)

    def test_the_chat_answers_from_the_files(self):
        self.board("yankos", ["IRM"])
        self.assertIn("άγνωστο", self.ask("Ποιες εταιρείες ανακοίνωσαν αποτελέσματα;"))
        self.run_at(acn())
        for question in ("Τι ανακοίνωσε η ACN;", "τι είπε η ACN", "αποτελέσματα acn", "Τι έσοδα είχε η ACN χθες;"):
            self.assertIn("Έσοδα 19,4", self.ask(question) or "", question)
        self.assertIn("δεν είχε νέο δελτίο", self.ask("ανακοίνωσε κάτι η IRM;"))
        self.assertIn("δεν ήταν στις εταιρείες", self.ask("Τι αποτελέσματα είχε η WB;"))
        for question in ("Ποιες εταιρείες ανακοίνωσαν;", "οικονομικά αποτελέσματα των θέσεων που κρατάμε",
                         "Ποιες θέσεις ανακοίνωσαν αποτελέσματα;", "Ποιες από τις θέσεις μου έβγαλαν αποτελέσματα;",
                         "Έβγαλε καμία θέση μας αποτελέσματα;", "Βγήκαν αποτελέσματα σήμερα;", "Τι ανακοινώθηκε σήμερα;",
                         "Ποιος έβγαλε αποτελέσματα σήμερα;", "Ποιες εταιρείες ανακοίνωσαν πριν ανοίξει η αγορά;",
                         "Τι ανακοίνωσε η ACN μετά το κλείσιμο της αγοράς;", "Διάβασες το δελτίο της ACN;",
                         "Τα αποτελέσματα της ACN είναι καλά για τη θέση μας;", "Ποιες εταιρείες είχαν αρνητικό αποτέλεσμα;",
                         "Είχαμε αποτελέσματα εταιρειών σήμερα;", "Είχαμε ανακοινώσεις εταιρειών σήμερα;",
                         "Έβγαλε αποτελέσματα η ACN μετά το κλείσιμο;", "Βγήκαν αποτελέσματα μετά το κλείσιμο;",
                         "Ποιες θέσεις μου έβγαλαν αποτελέσματα μετά το κλείσιμο;"):
            self.assertIn("**ACN**", self.ask(question) or "", question)

    def test_other_questions_keep_their_answers(self):
        self.run_at(acn())
        self.write("cache/sec_company_tickers_exchange.json", {"fields": ["cik", "ticker"], "data": [
            [n, t] for n, t in enumerate(("ACN", "IRM", "AI", "GAP", "OPEN", "LLM", "P", "RSI"), 1)]})
        for question in ("Τι αποτελέσματα είχαμε χθες;", "τι είπε ο Koulis για την ACN;", "Τι έγινε με το run;",
                         "Τι αποτέλεσμα είχε η στρατηγική;", "Πώς πήγε η συνεδρία με την ACN;", "Τι είπε ο Jarvis;",
                         "Τι αποτελέσματα έβγαλε το nightly;", "Ποιο ήταν το αποτέλεσμα της θέσης ACN;",
                         "Τι αποτέλεσμα είχε το trade στο ACN;", "Τι αποτέλεσμα έδωσε το stop στο ACN;",
                         "Τι αποτελέσματα είχε η θέση ACN;", "Τι αποτέλεσμα είχε η ACN;",
                         "Τι αποτέλεσμα είχαν οι θέσεις σήμερα;", "Ποιες θέσεις είχαν αρνητικό αποτέλεσμα;",
                         "Ποιος agent είχε το καλύτερο αποτέλεσμα;", "Ποια είναι τα αποτελέσματα του P1;",
                         "Ποια είναι τα αποτελέσματα του debate;", "Ποια είναι τα αποτελέσματα του backtest;",
                         "Ποια είναι τα αποτελέσματα των ελέγχων;", "Τι είπε το debate για την ACN;",
                         "Τι είπε ο Jarvis για την ACN;", "Τι είπε το LLM για την ACN;", "Τι είπε το AI για την αγορά;",
                         "Τι είπε το AI;", "Τι είπε η IRM;", "το αποτέλεσμα του gap στο άνοιγμα",
                         "τα αποτελέσματα του open", "τα αποτελέσματα του AI", "τα αποτελέσματα του RSI", "Πόσα έσοδα είχα σήμερα από τις θέσεις;",
                         "Τι αποτελέσματα έβγαλε η θέση στο IRM;", "Τι αποτελέσματα βγάζουν οι θέσεις που έκλεισαν;",
                         "Τι αποτελέσματα έβγαλαν οι κλεισμένες θέσεις;",
                         "Τι αποτελέσματα έβγαλε το short στην IRM;", "Βγήκαν τα αποτελέσματα της περιόδου μέτρησης;",
                         "Βγήκαν τα αποτελέσματα του πειράματος;", "Βγήκαν τα αποτελέσματα της εβδομάδας;",
                         "Ποιες θέσεις έχει το δελτίο;", "Ποια αποτελέσματα έβγαλε ο έλεγχος;", "Ποια ήταν τα αποτελέσματα εχθές;", "Ποιος κέρδισε το τρίμηνο;"):
            self.assertNotIn("results_today", json.dumps(jarvis_facts.answer_facts(question, self.root)), question)


class PreopenTests(unittest.TestCase):
    def go(self, now: datetime, slept: float = 0) -> tuple[list[float], mock.Mock, str]:
        waits: list[float] = []
        moment = [now]

        def sleep(seconds: float) -> None:
            waits.append(seconds)
            moment[0] += timedelta(seconds=seconds + slept)
        with mock.patch.object(rt, "read_live", return_value={"counts": {}}) as live:
            said = rt.preopen(Path("nowhere"), clock=lambda: moment[0], sleep=sleep)
        return waits, live, said

    def test_it_waits_for_0840_and_ends_at_0850(self):
        athens = timezone(timedelta(hours=2))
        waits, live, _ = self.go(datetime(2026, 12, 23, 14, 30, tzinfo=athens))
        self.assertEqual(sum(waits), 70 * 60)
        self.assertEqual(live.call_args.kwargs["until"], datetime(2026, 12, 23, 8, 50, tzinfo=NY))
        waits, live, _ = self.go(datetime(2027, 3, 16, 14, 30, tzinfo=athens))
        self.assertEqual(sum(waits), 10 * 60)  # the weeks with six hours between Athens and New York

    def test_too_late_or_no_session_asks_nothing(self):
        for now, slept, why in ((datetime(2026, 12, 23, 8, 50, tzinfo=NY), 0, "too late"),
                                (datetime(2026, 12, 23, 8, 0, tzinfo=NY), 3600, "too late"),
                                (datetime(2026, 12, 25, 7, 30, tzinfo=NY), 0, "no session"),
                                (datetime(2026, 12, 26, 7, 30, tzinfo=NY), 0, "no session")):
            _, live, said = self.go(now, slept)
            self.assertFalse(live.called)
            self.assertIn(why, said)

    def test_the_window_starts_at_the_reading_before_the_previous_open(self):
        self.assertEqual(rt.window_start(date(2026, 12, 23)), datetime(2026, 12, 22, 8, 40, tzinfo=NY))
        self.assertEqual(rt.window_start(date(2026, 12, 28)), datetime(2026, 12, 24, 8, 40, tzinfo=NY))  # Christmas


class MorningTests(unittest.TestCase):
    def go(self, now: datetime) -> tuple[mock.Mock, str]:
        with mock.patch.object(rt, "read_live", return_value={"counts": {}}) as live:
            return live, rt.morning(Path("nowhere"), clock=lambda: now)

    def test_five_minutes_and_only_before_a_session(self):
        now = datetime(2026, 12, 22, 23, 30, tzinfo=NY)
        live, _ = self.go(now)
        self.assertEqual(live.call_args.kwargs["until"], now + timedelta(minutes=5))
        live, _ = self.go(datetime(2026, 12, 23, 8, 37, tzinfo=NY))
        self.assertEqual(live.call_args.kwargs["until"], datetime(2026, 12, 23, 8, 40, tzinfo=NY))
        for now, why in ((datetime(2026, 12, 25, 0, 30, tzinfo=NY), "no session"),   # Christmas
                         (datetime(2026, 12, 25, 23, 30, tzinfo=NY), "no session"),  # Saturday in Athens
                         (datetime(2026, 12, 23, 8, 40, tzinfo=NY), "too late")):
            live, said = self.go(now)
            self.assertFalse(live.called)
            self.assertIn(why, said)


class InstallationTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def test_the_task_runs_the_reading_and_no_other_program(self):
        text = (self.ROOT / "register_results_today_task.ps1").read_text(encoding="utf-8-sig")
        for words in ("<WakeToRun>true</WakeToRun>", "<StartWhenAvailable>true</StartWhenAvailable>",
                      "-W ignore results_today.py preopen", "AddHours(14).AddMinutes(30)", "pythonw.exe"):
            self.assertIn(words, text)
        self.assertNotIn("<Saturday", text)
        self.assertEqual(text.count("<Exec>"), 1)

    def test_nothing_that_reaches_an_order_reads_it(self):
        manifest = (self.ROOT / "release_manifest.json").read_text(encoding="utf-8")
        for name in ("results_today", "results_explainer"):
            self.assertNotIn(name, manifest)
            readers = {p.name for p in self.ROOT.glob("*.py")
                       if p.stem != name and f"import {name}" in p.read_text(encoding="utf-8", errors="replace")}
            self.assertLessEqual(readers, {"jarvis.py", "jarvis_facts.py", "results_today.py"})

    def test_the_knowledge_map_knows_the_results(self):
        topics = json.loads((self.ROOT / "jarvis_knowledge.json").read_text(encoding="utf-8"))["topics"]
        topic = next(t for t in topics if t["id"] == "company_results")
        self.assertIn(rt.LATEST.with_suffix(".md").as_posix(), topic["files"])


class LiveTests(unittest.TestCase):
    def test_without_companies_or_contact_no_request_is_made(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict("os.environ", {"SEC_USER_AGENT": ""}), \
                mock.patch.object(prr, "sec_fetcher") as fetcher:
            self.assertEqual(rt.read_live(Path(folder), "morning", until=PREOPEN)["companies"], [])
            (Path(folder) / "data" / "paper_positions.json").write_text('{"ACN": {}}', encoding="utf-8")
            (Path(folder) / "cache").mkdir()
            (Path(folder) / "cache" / "sec_company_tickers_exchange.json").write_text(
                '{"fields": ["cik", "ticker"], "data": [[5, "ACN"]]}', encoding="utf-8")
            got = rt.read_live(Path(folder), "morning", until=PREOPEN)
            self.assertEqual(got["counts"], {"not_asked": 1})
            self.assertIn("λείπει η ταυτότητα", rt.render(got))
            self.assertFalse(fetcher.called)

    def test_a_refusal_before_the_open_never_blocks_the_pre_open_check(self):
        """The check reads the filings through the same limiter at 09:01; refused there, it would keep a candidate it
        should have stopped."""
        def refuse(url: str) -> str:
            raise HTTPError(url, 429, "slow down", None, None)
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict("os.environ", {"SEC_USER_AGENT": "test"}), \
                mock.patch.object(prr, "sec_fetcher", return_value=refuse), \
                mock.patch("provider_rate_limiter.SharedProviderRateLimiter") as limiter:
            root = Path(folder)
            for path, text in (("data/paper_positions.json", '{"ACN": {}, "IRM": {}}'), (
                    "cache/sec_company_tickers_exchange.json",
                    '{"fields": ["cik", "ticker"], "data": [[5, "ACN"], [6, "IRM"]]}')):
                (root / path).parent.mkdir(exist_ok=True)
                (root / path).write_text(text, encoding="utf-8")
            for label, told in (("preopen", []), ("morning", [mock.call("sec", "rate_limited")])):
                got = rt.read_live(root, label, until=rt._now() + timedelta(minutes=1))
                self.assertEqual({c["reason"] for c in got["companies"]}, {rt.TOO_MANY})
                self.assertEqual(limiter.return_value.record_result.call_args_list, told, label)

    def test_403_is_a_refusal_only_from_three_addresses_in_a_row(self):
        limiter, bad = mock.Mock(), {"a", "b", "c", "d"}

        def fetch(url: str) -> str:
            if url in bad:
                raise HTTPError(url, 403, "forbidden", None, None)
            if url == "busy":
                raise HTTPError(url, 503, "busy", None, None)
            return "page"
        ask = rt.told(fetch, limiter)
        for url in ("a", "a", "a", "b", "ok", "c", "busy", "busy", "d"):  # the same page again, a page between, a 503
            if url == "ok":
                self.assertEqual(ask(url), "page")
            else:
                with self.assertRaises(HTTPError, msg=url):
                    ask(url)
        self.assertFalse(limiter.record_result.called)
        with self.assertRaises(rt.Refused):
            ask("a")
        limiter.record_result.assert_called_once_with("sec", "rate_limited")

    def test_the_new_pages_of_one_company_are_one_company(self):
        def fetch(url: str) -> str:
            raise HTTPError(url, 403, "forbidden", None, None)
        ask, folder = rt.told(fetch), "https://www.sec.gov/Archives/edgar/data/{}/00014673732600000{}/"
        for url in (rt.SUBMISSIONS.format(cik=5), folder.format(5, 1), folder.format(5, 2), folder.format(5, 3), folder.format(6, 1)):
            with self.assertRaises(HTTPError):
                ask(url)
        with self.assertRaises(rt.Refused):
            ask(rt.SUBMISSIONS.format(cik=7))

    def test_another_error_of_the_sec_is_not_a_refusal(self):
        limiter = mock.Mock()

        def wrong(url: str) -> str:
            raise HTTPError(url, 503, "busy", None, None)
        with self.assertRaises(HTTPError):
            rt.told(wrong, limiter)("https://www.sec.gov/x")
        self.assertFalse(limiter.record_result.called)

    def test_the_task_writes_a_log_and_never_a_traceback(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(rt, "preopen", side_effect=OSError("disk")), \
                mock.patch("jarvis.keep_awake") as awake:
            self.assertEqual(rt.main(["preopen", "--root", folder]), 1)
            self.assertIn("failed: OSError", (Path(folder) / "logs" / "results_today.log").read_text(encoding="utf-8"))
            self.assertEqual([c.args for c in awake.call_args_list], [(True,), (False,)])


if __name__ == "__main__":
    unittest.main()
