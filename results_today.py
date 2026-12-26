"""The results reading before the open: which held or proposed companies reported, what they said, what it means.

Owner 2026-12-23 (docs/superpowers/specs/2026-12-23-results-reading-design.md): the nightly reads press releases from the
SEC's daily index, which comes a day late. This asks the SEC's own list of filings (``data.sec.gov/submissions``), one
request per company, for the positions in ``data/paper_positions.json`` and the day's candidates of Yankos and
Periklis. Only a new 8-K with item 2.02 or a new 6-K is opened, through ``press_release_reader``; Giannis's fixed rules
(``results_explainer``) say in Greek what the figures mean.

    results_today.py morning    # after the nightly, by Jarvis: what came out the evening before; at most 5 minutes
    results_today.py preopen    # Windows task: waits for 08:40 New York, stops at 08:50, before the pre-open check

Every company ends in one state: no_news, read, not_readable (results without a figure that could be proven),
foreign_report (a 6-K without figures: most are not results), not_opened (tried again next time) or not_asked, with the
reason. A session's page holds everything its two readings found. Kept in ``data/results_today.sqlite3``; shown in ``output/results_today_latest.json`` and ``.md``.

Shadow: no score, limit, candidate, order or exit reads any of this. The nightly compares the same reader's figures
with the 10-Q for every company; from ``JUDGED_FROM`` figures on, below ``RIGHT_PCT`` the explanations stop.
"""
from __future__ import annotations

import argparse
from collections import Counter, deque
from contextlib import closing, redirect_stdout
from datetime import date, datetime, time as dtime, timedelta, timezone
import json
import os
import re
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

import news_watch
import periodic_filing
import periodic_results
import press_release_reader as prr
import results_explainer
import trading_clock

ROOT = Path(__file__).resolve().parent
NEW_YORK = ZoneInfo("America/New_York")
ATHENS = ZoneInfo("Europe/Athens")
STORE = Path("data") / "results_today.sqlite3"
LATEST = Path("output") / "results_today_latest.json"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
START, STOP = dtime(8, 40), dtime(8, 50)  # New York; ten quiet minutes for the SEC before the pre-open check of 09:00
MORNING_SECONDS = 300
LOOKBACK_DAYS = 7          # how far back a company not asked for some days is looked up
PAGES_PER_COMPANY = 10
WAITS = (5, 15, 30)        # seconds after one, two, three or more failures in a row; the first once anybody answered
TRIES = 3                  # per company, once the SEC has answered anybody
JUDGED_FROM, RIGHT_PCT = 200, 95.0
WORST_FIRST = ("not_opened", "read", "not_readable", "foreign_report")  # the state of a company with several filings
VIEW_GR = {"with": "υπέρ της θέσης", "against": "εναντίον της θέσης", "mixed": "ανάμικτα για τη θέση",
           "unknown": "άγνωστο αν είναι υπέρ ή εναντίον της θέσης"}
REASON_GR = {"no_exhibit": "δεν έχει συνημμένο δελτίο", "no_anchored_figure": "κανένα νούμερο που να αποδεικνύεται",
             "not_results": "η σελίδα της SEC δεν το δείχνει ως αποτελέσματα"}
NO_ANSWER, NO_TIME = "η SEC δεν απάντησε", "τελείωσε ο χρόνος"
FORBIDDEN = 3              # different companies answering 403 one after the other: the SEC refuses this computer
OF_COMPANY = re.compile(r"(?:CIK|/data/)0*(\d+)")  # in the address of its list and of its filings
LAST_WAIT = 60             # seconds before the companies that failed are asked one last time
TOO_MANY = "η SEC ζήτησε να σταματήσουμε, πολλά αιτήματα"
Fetch = Callable[[str], str]
Clock = Callable[[], datetime]


class Refused(Exception):
    """The SEC said "too many requests" (429), or answers 403 for one company after the other: nothing more is asked in
    this reading."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    prr.schema(conn)
    conn.execute("CREATE TABLE IF NOT EXISTS asked (label TEXT NOT NULL, session_date TEXT NOT NULL, ticker TEXT NOT NULL,"
                 " asked_at TEXT NOT NULL, state TEXT NOT NULL, reason TEXT, filings TEXT NOT NULL,"
                 " PRIMARY KEY (session_date, label, ticker))")
    conn.execute("CREATE TABLE IF NOT EXISTS explanation (accession TEXT NOT NULL, ticker TEXT NOT NULL,"
                 " announced TEXT NOT NULL, report_json TEXT NOT NULL, PRIMARY KEY (accession, ticker))")
    return conn


def session_day(moment: datetime) -> date:
    """The day of the open a reading prepares: the date in Athens. When the nightly ends before 07:00 Athens, New York
    still has the day before."""
    return moment.astimezone(ATHENS).date()


def window_start(session_date: date) -> datetime:
    """08:40 New York of the session before: where the last reading before an open began."""
    day = session_date - timedelta(days=1)
    while trading_clock.session(day) is None:
        day -= timedelta(days=1)
    return datetime.combine(day, START, tzinfo=NEW_YORK)


def _moment(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def new_filings(submissions: dict[str, Any], since: datetime) -> list[dict[str, Any]]:
    """The results 8-Ks and the 6-Ks accepted since a moment; without an acceptance time the filing day decides."""
    recent = submissions["filings"]["recent"]  # another shape is no answer, never "no news"
    out = []
    for accession, accepted, form, items, filed in zip(*(recent[k] for k in (
            "accessionNumber", "acceptanceDateTime", "form", "items", "filingDate")), strict=True):
        foreign = str(form).startswith("6-K")
        if not foreign and not (str(form).startswith("8-K") and "2.02" in str(items or "").split(",")):
            continue
        at = _moment(accepted)
        if (at < since) if at else (str(filed) < since.astimezone(NEW_YORK).date().isoformat()):
            continue
        out.append({"accession": str(accession), "form": str(form), "filed": str(filed), "foreign": foreign,
                    "announced": at.astimezone(NEW_YORK).date().isoformat() if at else str(filed)})
    return out


def _since(conn: sqlite3.Connection, ticker: str, start: datetime, session_date: date) -> datetime:
    """The window, or the last time the company was fully asked for an earlier session when that is earlier: the
    computer was off, or a page did not open. The same for both readings of a session."""
    last, first = conn.execute(
        "SELECT MAX(CASE WHEN state NOT IN ('not_asked', 'not_opened') THEN asked_at END), MIN(asked_at) FROM asked"
        " WHERE ticker=? AND session_date<?", (ticker, str(session_date))).fetchone()
    asked = _moment(last) if last else _moment(first) - timedelta(days=1) if first else start
    return max(min(start, asked), datetime.combine(session_date - timedelta(days=LOOKBACK_DAYS), START, tzinfo=NEW_YORK))


def _found_earlier(conn: sqlite3.Connection, ticker: str, session_date: date) -> list[dict[str, Any]]:
    """The filings the session's other reading found, for a company this one did not reach."""
    row = conn.execute("SELECT filings FROM asked WHERE ticker=? AND session_date=? ORDER BY asked_at DESC LIMIT 1",
                       (ticker, str(session_date))).fetchone()
    return json.loads(row[0]) if row else []


def gaps(root: Path) -> list[str]:
    """Which of the lists of companies could not be read: their companies are missing, not zero."""
    def rows(path: str, encoding: str = "utf-8-sig") -> Any:
        try:
            return json.loads((root / path).read_text(encoding=encoding))
        except (OSError, ValueError):
            return None
    out = [] if isinstance(rows("data/paper_positions.json", "utf-8"), dict) else ["οι θέσεις που κρατάμε"]
    for agent in ("yankos", "periklis"):
        board = rows(f"output/{agent}_strategy_latest.json")
        if not isinstance(board, dict) or not isinstance(board.get("results"), list):
            out.append(f"οι υποψήφιοι του {agent.capitalize()}")
    return out


def _position(held: Any, ticker: str) -> dict[str, Any] | None:
    row = held.get(ticker) if isinstance(held, dict) else None
    return None if not isinstance(row, dict) else {"agent": row.get("agent"), "direction": row.get("direction"),
                                                   "since": row.get("opened_session")}


def _report(conn: sqlite3.Connection, item: dict[str, Any], cik: str, raw: dict[str, Any] | None) -> dict[str, Any]:
    """One filing as it will be shown, before the position of each ticker is added."""
    row = conn.execute("SELECT status, numbers_json, exhibit_url FROM press_release WHERE accession=?",
                       (item["accession"],)).fetchone()
    base = {"accession": item["accession"], "form": item["form"], "announced": item["announced"], "sentences": [],
            "signs": {}, "reason": None, "url": prr._folder(cik, item["accession"])}
    if row is None:
        return {**base, "state": "not_opened", "reason": "η σελίδα της SEC δεν άνοιξε"}
    status, numbers = row[0], json.loads(row[1] or "{}")
    base["url"] = row[2] or base["url"]
    if status != "read":
        return {**base, "state": "foreign_report" if item["foreign"] else "not_readable", "reason": REASON_GR.get(status)}
    filed = date.fromisoformat(item["filed"])
    before = results_explainer.previous_growth(raw, filed, numbers.get("revenue") or {})
    units = {f["unit"] for name in ("revenue", "net_income") if name in numbers and raw
             for f in periodic_results.concept_facts(raw, periodic_results.FLOWS[name], filed)}
    currency = units.pop() if len(units) == 1 else None  # two currencies: not known which one the page prints
    return {**base, "state": "read", **results_explainer.explain(numbers, before, currency)}


def _shown(conn: sqlite3.Connection, item: dict[str, Any], cik: str, raw: dict[str, Any] | None, ticker: str,
           roles: list[str], position: dict[str, Any] | None) -> dict[str, Any]:
    """The report of one ticker. A filing whose explanation fails is listed as not read; the others go on."""
    who = {"ticker": ticker, "roles": roles, "position": position, "view": None}
    try:
        report = {**who, **_report(conn, item, cik, raw)}
        if position and report["state"] == "read":
            report["view"] = results_explainer.view(report["signs"], position["direction"])
        return report
    except Exception as exc:  # noqa: BLE001 - said on the page, with the link
        print(f"[RESULTS] {ticker} {item['accession']} not explained: {type(exc).__name__}", flush=True)
        return {**who, "accession": item["accession"], "form": item["form"], "announced": item["announced"],
                "sentences": [], "signs": {}, "state": "not_readable", "reason": "η εξήγηση απέτυχε",
                "url": prr._folder(cik, item["accession"])}


def accuracy(root: Path) -> dict[str, Any] | None:
    """How many figures of new releases the 10-Q confirmed, from the nightly's journal, only read; None: unknown."""
    path = root / "data" / "earnings_journal.db"
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as conn:
            return prr.accuracy(conn)["new"]
    except sqlite3.Error:
        return None


def below_bar(right: dict[str, Any] | None) -> bool:
    """Enough figures to judge the reader, and too many of them wrong."""
    return bool(right and right["compared"] >= JUDGED_FROM and right["right_pct"] < RIGHT_PCT)


def run(root: Path, label: str, *, fetch: Fetch | None, until: datetime, clock: Clock = _now,
        sleep: Callable[[float], None] = time.sleep, why_not: str = "") -> dict[str, Any]:
    """Ask every held or proposed company until ``until``; one that does not answer is asked again after a wait. Without
    ``fetch`` all are not asked, because ``why_not``."""
    started = clock()
    session_date = session_day(started)
    start = window_start(session_date)
    unread, roles = gaps(root), news_watch.watched_symbols(root)
    held = _json(root / "data" / "paper_positions.json")
    ciks = periodic_filing.ticker_to_cik(root / "cache" / periodic_filing.DEFAULT_TICKERS.name)
    folder = root / "cache" / periodic_filing.DEFAULT_DIR.name
    companies, reports, lists, refused, failed, tries = [], [], {}, [], 0, Counter()

    def facts(cik: str) -> dict[str, Any] | None:
        try:
            return prr.load_facts(folder, cik)
        except Exception as exc:  # noqa: BLE001 - a damaged file: no anchors, the release is unreadable, not lost
            print(f"[RESULTS] CIK {cik} companyfacts unreadable: {type(exc).__name__}", flush=True)
            return None

    def anchors(cik: str, filed: date) -> dict[str, Any]:
        raw = facts(cik)
        return prr.anchors_from(raw, filed) if raw else {}

    def ask(url: str) -> str:
        if refused:
            raise Refused(TOO_MANY)
        try:
            return fetch(url)
        except Refused:
            refused.append(url)
            raise

    def in_time(url: str) -> str:
        if clock() >= until:
            raise TimeoutError(NO_TIME)
        return ask(url)

    with closing(connect(root / STORE)) as conn:
        seen = {t for (t,) in conn.execute("SELECT ticker FROM asked WHERE session_date=? AND state NOT IN"
                                           " ('not_asked', 'not_opened')", (str(session_date),))}
        waiting = deque(sorted(roles, key=lambda t: t in seen))  # those the morning did not reach come first
        given_up: deque[str] = deque()
        last_time = False
        while waiting or given_up:
            if not waiting:  # a short trouble of the SEC must not cost the last companies: once more after a while
                waiting, given_up, last_time = given_up, waiting, True
                left = (until - clock()).total_seconds()
                if left > 0 and not refused:
                    sleep(min(left, LAST_WAIT))
            ticker = waiting.popleft()
            cik = ciks.get(ticker) or ciks.get(ticker.replace(".", "-"))
            state, reason, items, wrong = "not_asked", None, None, False
            now = clock()
            if cik is None:
                reason = "δεν βρέθηκε στον κατάλογο της SEC"
            elif fetch is None:
                reason = why_not
            elif cik not in lists and now >= until:
                reason = NO_ANSWER if failed or tries[ticker] else NO_TIME
            else:
                try:
                    page = lists.get(cik) or json.loads(ask(SUBMISSIONS.format(cik=int(cik))))
                    items = new_filings(page, _since(conn, ticker, start, session_date))
                    if not lists:
                        tries.clear()  # the SEC answers now: what failed before says nothing about a company
                    lists[cik] = page  # for the company's other tickers
                    state = "no_news"
                except Refused:
                    reason = TOO_MANY
                except Exception as exc:  # noqa: BLE001 - asked again after a wait; in the end said on the page
                    reason, wrong = NO_ANSWER, True
                    print(f"[RESULTS] {ticker} list of filings: {type(exc).__name__}", flush=True)
            if items is None:  # not reached now: what the session's other reading found stays on the page
                items = _found_earlier(conn, ticker, session_date) if cik else []
            shown = []
            if items:
                if fetch is not None:
                    prr.update(conn, [(i["accession"], ticker, cik, i["filed"], i["form"]) for i in items], in_time,
                               PAGES_PER_COMPANY, anchors)
                raw, position = facts(cik), _position(held, ticker)
                shown = [_shown(conn, i, cik, raw, ticker, roles[ticker], position) for i in items]
                if state != "not_asked":
                    state = min((r["state"] for r in shown), key=WORST_FIRST.index)
                    wrong = state == "not_opened"
            if wrong and not refused:
                failed, tries[ticker] = failed + 1, tries[ticker] + 1
                left = (until - clock()).total_seconds()
                if left > 0 and (tries[ticker] < TRIES or not lists):  # nobody answered yet: tried until the end
                    sleep(min(left, WAITS[0 if lists else min(failed, len(WAITS)) - 1]))
                    waiting.append(ticker)
                    continue
                if left > 0 and not last_time:
                    given_up.append(ticker)
                    continue
            elif state != "not_asked":
                failed = 0
            for report in shown:
                if report["state"] == "read":
                    conn.execute("INSERT OR REPLACE INTO explanation VALUES (?,?,?,?)", (
                        report["accession"], ticker, report["announced"], json.dumps(report, ensure_ascii=False)))
            reports += shown
            companies.append({"ticker": ticker, "state": state, "reason": reason})
            conn.execute("INSERT OR REPLACE INTO asked VALUES (?,?,?,?,?,?,?)", (
                label, str(session_date), ticker, now.astimezone(timezone.utc).isoformat(), state, reason,
                json.dumps(items)))
            conn.commit()
    right = accuracy(root)
    stopped = below_bar(right)
    if stopped:
        reports = [{**r, "sentences": [], "signs": {}, "view": None} for r in reports]
    order = {ticker: k for k, ticker in enumerate(roles)}
    summary = {"schema": "ecosystem.results_today.v1", "label": label, "session_date": str(session_date),
               "started_at": started.astimezone(timezone.utc).isoformat(timespec="seconds"),
               "finished_at": clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
               "since": start.isoformat(), "gaps": unread,
               "companies": sorted(companies, key=lambda c: order[c["ticker"]]),
               "counts": dict(Counter(c["state"] for c in companies)),
               "reports": sorted(reports, key=lambda r: order[r["ticker"]]), "accuracy": right,
               "explanations_stopped": stopped, "active_decisions_changed": False}
    out = root / LATEST
    out.parent.mkdir(parents=True, exist_ok=True)
    for path, text in ((out, json.dumps(summary, ensure_ascii=False, indent=2)), (out.with_suffix(".md"), render(summary))):
        part = path.with_name(path.name + ".part")
        part.write_text(text, encoding="utf-8")
        part.replace(path)  # the page never reads half a file
    return summary


def latest(root: Path) -> dict[str, Any] | None:
    value = _json(root / LATEST)
    return value if isinstance(value, dict) and "companies" in value else None


def about(root: Path, ticker: str) -> dict[str, Any] | None:
    """The last explained release of a company, however old, beside the position of now; None when none was read or the
    explanations stopped."""
    path = root / STORE
    if not path.is_file() or below_bar(accuracy(root)):
        return None
    try:
        with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as conn:
            row = conn.execute("SELECT report_json FROM explanation WHERE ticker=? ORDER BY announced DESC, accession DESC"
                               " LIMIT 1", (ticker,)).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    report = json.loads(row[0])
    position = _position(_json(root / "data" / "paper_positions.json"), ticker)  # the one of that day may be closed
    return {**report, "position": position,
            "view": results_explainer.view(report["signs"], position["direction"]) if position else None}


def day_month(value: Any) -> str:
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        return "άγνωστο πότε"
    return f"{day.day}/{day.month}"


def report_text(report: dict[str, Any]) -> str:
    """One release: who, when, our position, the sentences, the link."""
    head = f"**{report['ticker']}** · ανακοίνωσε {day_month(report['announced'])}"
    position = report.get("position")
    if position:
        head += (f" · θέση {position.get('agent') or 'άγνωστο'}, {position.get('direction') or 'άγνωστο'} από "
                 f"{day_month(position.get('since'))}")
        if report.get("view"):
            head += f": {VIEW_GR[report['view']]}"
    return f"{head}. {' '.join(report['sentences'])} [δελτίο]({report['url']})"


def unread_lines(summary: dict[str, Any]) -> list[str]:
    return [f"- Δεν διαβάστηκαν {' και '.join(summary['gaps'])}: λείπει ή δεν ανοίγει το αρχείο. Οι εταιρείες τους "
            "λείπουν από εδώ."] if summary["gaps"] else []


def section_lines(summary: dict[str, Any]) -> list[str]:
    """The owner's lines: the companies that reported, then what was not read, then how right the reader is."""
    companies, reports = summary["companies"], summary["reports"]
    if not companies:
        return unread_lines(summary) or ["- Δεν υπάρχουν θέσεις ή υποψήφιοι για να ρωτήσω."]
    read = [r for r in reports if r["state"] == "read"]
    if summary["explanations_stopped"]:
        lines = ["- Οι εξηγήσεις σταμάτησαν: ο αναγνώστης είναι κάτω από το όριο ακρίβειας. Ανακοίνωσαν: "
                 + (", ".join(dict.fromkeys(r["ticker"] for r in read)) or "καμία") + "."]
    else:
        lines = [f"- {report_text(r)}" for r in sorted(read, key=lambda r: not r.get("position"))]
    for state, words in (("not_readable", "ανακοίνωσε αποτελέσματα που δεν διάβασα"),
                         ("not_opened", "έβγαλε ανακοίνωση που δεν άνοιξε· ξαναδοκιμάζω στην επόμενη ανάγνωση")):
        for r in reports:
            if r["state"] == state:
                why = f": {r['reason']}" if state == "not_readable" and r.get("reason") else ""
                lines.append(f"- **{r['ticker']}** ({day_month(r['announced'])}) {words}{why}. [δελτίο]({r['url']})")
    foreign = [f"[{r['ticker']}]({r['url']})" for r in reports if r["state"] == "foreign_report"]
    if foreign:  # one line for all: most are not results
        lines.append(f"- 6-K χωρίς νούμερα αποτελεσμάτων (τα περισσότερα δεν είναι αποτελέσματα): {', '.join(foreign)}.")
    missing: dict[tuple[str, str], list[str]] = {}
    shown = {r["ticker"] for r in reports}
    for c in companies:
        if c["state"] == "not_asked":  # with a report: the session's other reading had asked it
            missing.setdefault(("Δεν ξαναρωτήθηκ" if c["ticker"] in shown else "Δεν ρωτήθηκ",
                                c["reason"] or "άγνωστο γιατί"), []).append(c["ticker"])
    asked = len(companies) - sum(map(len, missing.values()))
    if asked and not reports:
        lines.append("- Κανένα νέο δελτίο αποτελεσμάτων (8-K 2.02 ή 6-K) "
                     + (f"στις {asked} εταιρείες" if asked > 1 else "στη μία εταιρεία") + " που ρώτησα.")
    for (what, reason), tickers in missing.items():
        lines.append(f"- {what}{'ε' if len(tickers) == 1 else 'αν'} {len(tickers)} ({reason}): {', '.join(tickers[:20])}"
                     + (f" και {len(tickers) - 20} ακόμη" if len(tickers) > 20 else "") + ".")
    right = summary.get("accuracy")
    if right and right["compared"]:
        lines.append(f"- Ακρίβεια του αναγνώστη στα νέα δελτία: {right['right']} από {right['compared']} νούμερα σωστά "
                     f"({results_explainer.number(right['right_pct'], 1)}%), σε σύγκριση με το επίσημο 10-Q ή 10-K."
                     + ("" if right["compared"] >= JUDGED_FROM else f" Κρίνεται από τα {JUDGED_FROM} και πάνω."))
    return unread_lines(summary) + lines


def watched(root: Path, ticker: str) -> bool:
    """Whether the last reading had this company."""
    return any(c["ticker"] == ticker for c in (latest(root) or {}).get("companies", []))


def known(root: Path, ticker: str) -> bool:
    """Whether a word of a question is a company the SEC lists or the last reading had."""
    return watched(root, ticker) or bool(
        periodic_filing.ticker_to_cik(root / "cache" / periodic_filing.DEFAULT_TICKERS.name).get(ticker))


def answer(root: Path, ticker: str) -> list[str]:
    """What is known about one company's results, for a question in the chat."""
    summary = latest(root)
    row = next((c for c in (summary or {}).get("companies", []) if c["ticker"] == ticker), None)
    shown: list[dict[str, Any]] = []
    if summary is None:
        lines = ["- Δεν υπάρχει ακόμα καμία ανάγνωση αποτελεσμάτων."]
    elif row is None:
        lines = [f"- Η {ticker} δεν ήταν στις εταιρείες της τελευταίας ανάγνωσης: ρωτάω μόνο θέσεις και υποψήφιους.",
                 *unread_lines(summary)]
    elif row["state"] == "no_news":
        lines = [f"- Η {ticker} δεν είχε νέο δελτίο αποτελεσμάτων (8-K 2.02 ή 6-K) στην ανάγνωση για τις {day_month(summary['session_date'])}."]
    else:
        shown = [r for r in summary["reports"] if r["ticker"] == ticker]
        lines = section_lines({**summary, "companies": [row], "reports": shown, "accuracy": None, "gaps": [],
                               "explanations_stopped": below_bar(accuracy(root)) or summary["explanations_stopped"]})
    old = about(root, ticker)
    if old and old["accession"] not in {r["accession"] for r in shown}:
        lines.append(f"- Το τελευταίο δελτίο που διάβασα: {report_text(old)}")
    return lines


def when_read(summary: dict[str, Any]) -> str:
    moment = _moment(summary["finished_at"])
    clock = moment.astimezone(ATHENS) if moment else None
    asked = len(summary["companies"]) - summary["counts"].get("not_asked", 0)
    return (f"Ανάγνωση {f'{clock.day}/{clock.month} στις {clock:%H:%M}' if clock else 'σε άγνωστη ώρα'} "
            f"({'πριν το άνοιγμα' if summary['label'] == 'preopen' else 'το πρωί, μετά το νυχτερινό'}): ρωτήθηκαν {asked} "
            f"από {len(summary['companies'])} εταιρείες, θέσεις και υποψήφιοι.")


def render(summary: dict[str, Any]) -> str:
    return "\n".join(["# Αποτελέσματα εταιρειών", "", when_read(summary), "", *section_lines(summary), "",
                      "Μόνο για ενημέρωση: δεν αλλάζουν βαθμό, όριο, υποψήφιο ή εντολή. Η σύγκριση είναι με πέρυσι, όχι με "
                      "τις εκτιμήσεις των αναλυτών: δεν τις έχουμε.", ""])


def told(fetch: Fetch, limiter: Any = None) -> Fetch:
    """When the SEC says "too many requests" this reading stops, and the shared limiter, when given, learns it: every
    other program waits 15 minutes too. A 403 may only mean that one page is not published yet (``sec_filing_index``):
    it is an ordinary failure, until ``FORBIDDEN`` companies answered so with no page between them."""
    forbidden: set[str] = set()

    def ask(url: str) -> str:
        try:
            page = fetch(url)
            forbidden.clear()
            return page
        except HTTPError as exc:
            if exc.code == 403:
                company = OF_COMPANY.search(url)
                forbidden.add(company.group(1) if company else url)
            if exc.code != 429 and len(forbidden) < FORBIDDEN:
                raise
            if limiter is not None:
                limiter.record_result("sec", "rate_limited")
            raise Refused(TOO_MANY) from exc
    return ask


def read_live(root: Path, label: str, *, until: datetime) -> dict[str, Any]:
    if not news_watch.watched_symbols(root):
        return run(root, label, fetch=None, until=until)
    from provider_rate_limiter import SharedProviderRateLimiter
    from research_workflow_orchestrator import load_env

    load_env(root / ".env")  # SEC_USER_AGENT, never printed
    agent = os.getenv("SEC_USER_AGENT", "").strip()
    if not agent:
        return run(root, label, fetch=None, until=until, why_not="λείπει η ταυτότητα για την SEC στις ρυθμίσεις")
    limiter = SharedProviderRateLimiter()
    # Before the open a refusal stops only this reading: a shared block would outlast 09:00, the pre-open check could
    # not read the day's filings, and a candidate it would have stopped would be kept (review 2026-12-23).
    fetch = told(prr.sec_fetcher(agent, limiter), limiter if label == "morning" else None)
    return run(root, label, fetch=fetch, until=until)


def morning(root: Path, *, clock: Clock = _now) -> str:
    """After the nightly, only when a session follows and the reading before its open has not started."""
    now = clock()
    day = session_day(now)
    if trading_clock.session(day) is None:
        return "no session today"
    start = datetime.combine(day, START, tzinfo=NEW_YORK)
    if now >= start:  # a nightly that ended late must not replace that reading
        return "too late for the morning reading"
    # over by 08:40, so that a refusal by the SEC (15 minutes for every program) is over before the pre-open check
    return json.dumps(read_live(root, "morning", until=min(start, now + timedelta(seconds=MORNING_SECONDS)))["counts"])


def preopen(root: Path, *, clock: Clock = _now, sleep: Callable[[float], None] = time.sleep) -> str:
    """Wait for 08:40 New York and read until 08:50. The task starts early enough for every week of the year."""
    now = clock().astimezone(NEW_YORK)
    if trading_clock.session(now.date()) is None:
        return "no session today"
    start, stop = (datetime.combine(now.date(), t, tzinfo=NEW_YORK) for t in (START, STOP))
    while (left := (start - clock()).total_seconds()) > 0:
        sleep(min(left, 30))  # short waits: after a hibernation one long sleep would end late
    if clock() >= stop:  # started late, or the computer slept through the wait
        return "too late: the reading before the open did not happen"
    return json.dumps(read_live(root, "preopen", until=stop)["counts"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("when", choices=("morning", "preopen"))
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    if args.when == "morning":
        print(morning(args.root))
        return 0
    import jarvis

    log = args.root / "logs" / "results_today.log"  # the task runs without a window
    log.parent.mkdir(parents=True, exist_ok=True)
    jarvis.keep_awake(True)
    try:
        with log.open("a", encoding="utf-8") as stream, redirect_stdout(stream):
            print(f"{datetime.now().isoformat(timespec='seconds')} start", flush=True)
            try:
                said, code = preopen(args.root), 0
            except Exception as exc:  # noqa: BLE001 - written in the log; the page shows the morning's reading
                said, code = f"failed: {type(exc).__name__}: {str(exc)[:300]}", 1
            print(f"{datetime.now().isoformat(timespec='seconds')} {said}", flush=True)
    finally:
        jarvis.keep_awake(False)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
