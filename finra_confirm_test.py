"""Judge of the FINRA confirmatory test: do very heavily traded micro caps lose afterwards? Research only.

The rules were written and committed before any result (owner 2026-12-22):
``docs/superpowers/specs/2026-12-22-finra-confirmatory-test-design.md``. This file only carries them out; nothing here
reaches a score, a limit or an order. Every month: the tenth of the micro caps with the highest turnover against the
others, by the return over the next 60 sessions.

    finra_confirm_test.py freeze            # the companies and CIKs of every month that has started (Jarvis, every pass)
    finra_confirm_test.py status            # months matured and frozen; never a return
    finra_confirm_test.py calibrate         # the spent months must give the rules' table again (~5 min)
    finra_confirm_test.py judge             # once, after the last month has matured; written once, then only read

The same rules on 2018-2021 are ``finra_confirm_history.py``.

``freeze`` exists because the SEC's ticker file drops a company once it is delisted and the registry keeps no CIK: a
month that was not frozen in time loses exactly the companies the test is about.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
from typing import Any, Callable, Iterable

import finra_short_interest as fsi
import fundamental_lab as fl

ROOT = Path(__file__).resolve().parent
LEDGER_DB = "data/paper_learning.db"
RULES = "docs/superpowers/specs/2026-12-22-finra-confirmatory-test-design.md"
OUT = Path("output") / "strategy_lab" / "finra_confirm"
SCHEMA = "ecosystem.finra_confirm.v1"
# what decides the groups and the outcome: size, splits and the clipped excess live in the lab, the report choice in fsi
CODE = ("finra_confirm_test.py", "finra_short_interest.py", "fundamental_lab.py")
HORIZON, SIDE_HORIZON = 60, 20
BLOCK = 3  # months
TOP_SHARE = 10  # the top tenth
MAX_EFFECT_PCT = -3.0
MIN_TOP, MIN_KNOWN, MAX_NO_OUTCOME = 30, 0.80, 0.05
MAX_SNAPSHOT_AGE_DAYS = 10


def _months(first: str, count: int) -> tuple[str, ...]:
    start = int(first[:4]) * 12 + int(first[5:]) - 1
    return tuple(f"{m // 12}-{m % 12 + 1:02d}" for m in range(start, start + count))


@dataclass(frozen=True)
class Sample:
    name: str
    months: tuple[str, ...]
    critical: float  # one-sided 5% t for len(months) / BLOCK - 1 degrees of freedom


FORWARD = Sample("forward", _months("2026-12", 18), 2.015)
HISTORY = Sample("history", _months("2018-02", 42), 1.771)
SPENT = Sample("spent", _months("2021-11", 61), float("nan"))  # already looked at: calibration only, never judged
SPENT_LAST_CLOSE = date(2026, 12, 1)
# the rules' own table on the spent months: (value, tolerance)
EXPECTED = {"days_to_cover_all_ic": (0.047, 0.005), "days_to_cover_large_ic": (-0.034, 0.005),
            "turnover_micro_ic": (0.148, 0.005), "top_turnover_diff_pct": (-11.7, 0.6)}


# ---------------------------------------------------------------- one company


def month_starts(calendar: list[date], months: Iterable[str]) -> dict[str, date]:
    """The first session of each month; a month the calendar begins inside, or has not reached, has none."""
    out = {}
    for month in months:
        k = bisect_left(calendar, date(int(month[:4]), int(month[5:]), 1))
        if 0 < k < len(calendar) and calendar[k].isoformat()[:7] == month:
            out[month] = calendar[k]
    return out


def matured(calendar: list[date], start: date, horizon: int = HORIZON) -> bool:
    return bisect_left(calendar, start) + horizon < len(calendar)


def share_facts(path: Path) -> dict[str, Any]:
    """Only the ``dei`` part of a companyfacts file (the share counts), without parsing the rest."""
    text = gzip.decompress(Path(path).read_bytes()).decode("utf-8")
    at = text.find('"dei":')
    if at < 0:
        return {}
    at += len('"dei":')
    while text[at].isspace():
        at += 1
    return {"facts": {"dei": json.JSONDecoder().raw_decode(text, at)[0]}}


def dated_reports(rows: list[list[Any]]) -> list[tuple[date, date, list[Any]]]:
    """(settlement, first usable day, report), oldest first."""
    settled = sorted(((date.fromisoformat(str(r[fsi.SETTLEMENT])[:10]), r) for r in rows), key=lambda item: item[0])
    return [(day, fsi.available_on(day), row) for day, row in settled]


def newest_report(reports: list[tuple[date, date, list[Any]]], day: date) -> list[Any] | None:
    """The report ``finra_short_interest.factors`` reads on ``day``; None when it is stale or a split report."""
    known = [(settled, row) for settled, available, row in reports if available <= day]
    if not known:
        return None
    settled, row = known[-1]
    return None if (day - settled).days > fsi.STALE_DAYS or row[fsi.SPLIT] else row


def company_rows(company: dict[str, Any], starts: list[date], calendar: list[date],
                 horizons: tuple[int, ...] = (SIDE_HORIZON, HORIZON)) -> list[dict[str, Any]]:
    """One row per month start the company traded on. An outcome is None while its last session is not in ``calendar``
    or when no close follows the start; a stock that stopped trading takes its last stored close. With no
    ``horizons`` nothing after the start is looked at (counting before the verdict)."""
    raw, days, closes, splits = company["raw"], company["days"], company["closes"], company["splits"]
    reports, latest, out = dated_reports(company["finra"]), fl._shares_point(raw, None), []
    for start in starts:
        k = bisect_left(days, start)
        if k == len(days) or days[k] != start:
            continue
        point = fl._shares_point(raw, start)
        shares = point[2] if point else None
        price_split, count_split = fl.day_splits(raw, start, point, splits, latest)
        newest = newest_report(reports, start)
        volume = fsi._number(newest[fsi.ADV]) if newest else None
        cover = fsi._number(newest[fsi.DTC]) if newest and volume != 0 else None
        at, forward, stopped = bisect_left(calendar, start), {}, False
        for horizon in horizons:
            forward[horizon] = None
            if at + horizon < len(calendar):
                target = calendar[at + horizon]
                last = bisect_right(days, target) - 1
                if last > k:
                    forward[horizon] = closes[last] / closes[k] - 1.0
                stopped = days[-1] < target
        out.append({
            "ticker": company["ticker"], "date": start.isoformat(),
            "market_cap": fl.real_price(closes[k], count_split) * shares if shares and count_split else None,
            "turnover": volume / shares if volume and shares else None,
            "days_to_cover": None if (cover or 0) >= fsi.SENTINEL_DAYS else cover,
            "price": fl.real_price(closes[k], price_split) if price_split else None,
            "move20": closes[k] / closes[k - SIDE_HORIZON] - 1.0 if k >= SIDE_HORIZON else None,
            "forward": forward, "stopped": stopped})
    return out


# ---------------------------------------------------------------- the months and the verdict


def _groups(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per month the top tenth by turnover and the rest, chosen before any outcome is read."""
    by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_month[row["date"][:7]].append(row)
    out = {}
    for month, month_rows in sorted(by_month.items()):
        micro = [r for r in month_rows if r["market_cap"] is not None and r["market_cap"] < fl.LARGE_CAP]
        known = sorted((r for r in micro if r["turnover"] is not None), key=lambda r: (r["turnover"], r["ticker"]))
        cut = len(known) - len(known) // TOP_SHARE
        out[month] = {"top": known[cut:], "rest": known[:cut], "micro": len(micro), "known": len(known),
                      "size_unknown": sum(r["market_cap"] is None for r in month_rows)}
    return out


def _outcomes(rows: list[dict[str, Any]], horizon: int) -> list[float]:
    return [r["excess"][horizon] * 100 for r in rows if r["excess"].get(horizon) is not None]


def _gap(top: list[dict[str, Any]], rest: list[dict[str, Any]], horizon: int = HORIZON,
         middle: Callable[[list[float]], float] = statistics.fmean) -> float | None:
    a, b = _outcomes(top, horizon), _outcomes(rest, horizon)
    return middle(a) - middle(b) if a and b else None


def monthly(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One line per month: the counts the data limits need, and the top group's gap to the rest in points."""
    return [{"month": month, "top": len(g["top"]), "rest": len(g["rest"]), "micro": g["micro"], "known": g["known"],
             "size_unknown": g["size_unknown"],
             "no_outcome_top": sum(r["excess"].get(HORIZON) is None for r in g["top"]),
             "diff_pct": _gap(g["top"], g["rest"]),
             "median_diff_pct": _gap(g["top"], g["rest"], middle=statistics.median)}
            for month, g in _groups(rows).items()]


def shortfalls(months: list[dict[str, Any]], sample: Sample, has_delisted: bool) -> list[str]:
    """Why the data cannot carry a verdict (rules: decided before the result is looked at)."""
    reasons = []
    if len(months) != len(sample.months):
        reasons.append(f"{len(months)} of {len(sample.months)} months have data")
    for m in months:
        if m["top"] < MIN_TOP:
            reasons.append(f"{m['month']}: {m['top']} companies in the top group, fewer than {MIN_TOP}")
        if not m["micro"] or m["known"] / m["micro"] < MIN_KNOWN:
            reasons.append(f"{m['month']}: turnover known for {m['known']} of {m['micro']} micro caps")
    top, missing = sum(m["top"] for m in months), sum(m["no_outcome_top"] for m in months)
    if top and missing / top > MAX_NO_OUTCOME:
        reasons.append(f"{missing} of {top} top-group observations have no outcome")
    if not has_delisted:
        reasons.append("the source holds no company that was delisted later")
    return reasons


def verdict(months: list[dict[str, Any]], sample: Sample, *, has_delisted: bool = True) -> dict[str, Any]:
    reasons = shortfalls(months, sample, has_delisted)
    if reasons:
        return {"verdict": "insufficient", "reasons": reasons}
    diffs = [m["diff_pct"] for m in months]
    blocks = [statistics.fmean(diffs[i:i + BLOCK]) for i in range(0, len(diffs), BLOCK)]
    mean, error = statistics.fmean(diffs), statistics.stdev(blocks) / len(blocks) ** 0.5
    t = mean / error if error else float("-inf") if mean < 0 else 0.0
    half = len(diffs) // 2
    halves = [statistics.fmean(diffs[:half]), statistics.fmean(diffs[half:])]
    median = statistics.fmean(m["median_diff_pct"] for m in months)
    conditions = {"effect": mean <= MAX_EFFECT_PCT, "t": t <= -sample.critical, "median": median < 0,
                  "halves": max(halves) < 0}
    return {"verdict": "passed" if all(conditions.values()) else "failed", "conditions": conditions,
            "mean_diff_pct": round(mean, 3), "t": round(t, 3) if error else None, "critical_t": -sample.critical,
            "blocks": len(blocks), "median_diff_pct": round(median, 3), "halves_pct": [round(h, 3) for h in halves]}


def side_reports(rows: list[dict[str, Any]], candidates: dict[str, set[str]]) -> dict[str, Any]:
    """Written next to the verdict; none of it decides anything."""
    groups = _groups(rows)

    def average(gaps: Iterable[float | None]) -> float | None:
        known = [g for g in gaps if g is not None]
        return round(statistics.fmean(known), 3) if known else None

    def part(field: str, test: Callable[[float], bool]) -> dict[str, Any]:
        chosen = {m: [r for r in g["top"] if r[field] is not None and test(r[field])] for m, g in groups.items()}
        return {"stocks": sum(map(len, chosen.values())),
                "diff_pct": average(_gap(chosen[m], g["rest"]) for m, g in groups.items())}

    def trading(group: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [r for r in group if not r["stopped"]]

    return {
        "diff_20_sessions_pct": average(_gap(g["top"], g["rest"], SIDE_HORIZON) for g in groups.values()),
        "top_group": {"price_below_1": part("price", lambda v: v < 1), "price_1_or_more": part("price", lambda v: v >= 1),
                      "rose_last_20_sessions": part("move20", lambda v: v > 0),
                      "did_not_rise_last_20_sessions": part("move20", lambda v: v <= 0)},
        "stopped_in_top_group": sum(r["stopped"] for g in groups.values() for r in g["top"]),
        "without_stopped_diff_pct": average(_gap(trading(g["top"]), trading(g["rest"])) for g in groups.values()),
        "trader_candidates": {
            "candidates": sum(map(len, candidates.values())),
            "in_top_group": sum(len({fsi.key(r["ticker"]) for r in groups[m]["top"]} & {fsi.key(t) for t in names})
                                for m, names in candidates.items() if m in groups)}}


# ---------------------------------------------------------------- the companies of each month


def _write_once(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    if path.exists():
        temporary.unlink()
        raise FileExistsError(path)
    temporary.replace(path)


def _cik_map(root: Path) -> dict[str, str]:
    import periodic_filing

    return {fsi.key(t): cik for t, cik in periodic_filing.ticker_to_cik(root / "cache/sec_company_tickers_exchange.json").items()}


def _older_ciks(root: Path, db: sqlite3.Connection, start: date) -> dict[str, tuple[str, str]]:
    """Symbol -> (CIK, where from) for names the SEC's exchange file has dropped: the SEC's other ticker file, then the
    newest identity the registry saw before ``start``."""
    out: dict[str, tuple[str, str]] = {}
    for ticker, company, seen in db.execute("SELECT ticker, company_id, observed_at FROM identity_observation "
                                            "WHERE observed_at<? ORDER BY observed_at", (start.isoformat(),)):
        if str(company).startswith("sec:"):
            out[fsi.key(ticker)] = str(int(company[4:])), f"registry {seen[:10]}"
    name = "sec_company_tickers.json"
    try:
        second = json.loads((root / "cache" / name).read_text(encoding="utf-8")).values()
    except (OSError, ValueError):
        second = ()
    out.update({fsi.key(item["ticker"]): (str(int(item["cik_str"])), name) for item in second})
    return out


def freeze_members(root: Path, month: str, start: date) -> dict[str, Any]:
    """The symbols listed when ``month`` began, with the CIK each has now (or had last); an existing month is only
    read."""
    path = root / OUT / f"members_{month}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    db = sqlite3.connect(f"file:{(root / 'data/research_registry.db').resolve().as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        found = db.execute("SELECT snapshot_id, retrieved_at FROM universe_snapshot WHERE retrieved_at<? "
                           "ORDER BY retrieved_at DESC LIMIT 1", (start.isoformat(),)).fetchone()
        if not found or (start - date.fromisoformat(found[1][:10])).days > MAX_SNAPSHOT_AGE_DAYS:
            raise ValueError(f"no registry snapshot in the {MAX_SNAPSHOT_AGE_DAYS} days before {start}")
        listed = sorted({r[0] for r in db.execute("SELECT ticker FROM listed_symbol WHERE snapshot_id=?", (found[0],))})
        older = _older_ciks(root, db, start)
    finally:
        db.close()
    ciks = _cik_map(root)
    if not ciks:  # missing or half written: the next pass tries again, a list without it would stay for good
        raise ValueError("the SEC ticker file could not be read")
    dropped = {t: older[fsi.key(t)] for t in listed if fsi.key(t) not in ciks and fsi.key(t) in older}
    members = {t: ciks[fsi.key(t)] if fsi.key(t) in ciks else dropped[t][0]
               for t in listed if fsi.key(t) in ciks or t in dropped}
    payload = {"schema": SCHEMA, "month": month, "start": start.isoformat(), "snapshot_id": found[0],
               "snapshot_at": found[1], "frozen_at": datetime.now(timezone.utc).isoformat(),
               "members": members, "from_older_sources": {t: where for t, (_, where) in dropped.items()},
               "without_cik": [t for t in listed if t not in members]}
    _write_once(path, payload)
    return payload


def freeze_all(root: Path, calendar: list[date]) -> dict[str, Any]:
    """Freeze every month that has started. One that cannot be frozen is named and does not stop the others."""
    companies, failed = {}, {}
    for month, start in month_starts(calendar, FORWARD.months).items():
        try:
            companies[month] = len(freeze_members(root, month, start)["members"])
        except (OSError, ValueError, sqlite3.Error) as exc:
            failed[month] = str(exc)
    result = {"schema": SCHEMA, "at": datetime.now(timezone.utc).isoformat(), "companies": companies, "not_frozen": failed}
    path = root / OUT / "freeze_latest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def load_members(root: Path) -> dict[str, dict[str, Any]]:
    files = sorted((root / OUT).glob("members_*.json"))
    return {p.stem.removeprefix("members_"): json.loads(p.read_text(encoding="utf-8")) for p in files}


# ---------------------------------------------------------------- the stored data


def store_calendar(root: Path) -> list[date]:
    """The sessions of the price store (SPY's days)."""
    return fl.load_prices(root / "data/price_history/SPY.csv.gz")[0]


def _store_company(task: tuple[str, str, str, list[list[Any]], list[date], list[date], tuple[int, ...]]
                   ) -> list[dict[str, Any]]:
    ticker, facts_path, price_path, finra, starts, calendar, horizons = task
    try:
        raw = share_facts(Path(facts_path))
        days, closes = fl.load_prices(Path(price_path))
        volumes = fl.load_volumes(Path(price_path))
    except (OSError, EOFError, ValueError):
        return []
    n = bisect_right(days, calendar[-1])  # nothing after the calendar is read
    splits = fl.volume_splits(finra, volumes) if finra else None
    return company_rows({"ticker": ticker, "raw": raw, "days": days[:n], "closes": closes[:n],
                         "finra": fsi.same_issuer(finra), "splits": splits}, starts, calendar, horizons)


def run_tasks(function: Callable[[Any], list[dict[str, Any]]], tasks: list[Any], workers: int) -> list[dict[str, Any]]:
    """All rows with their excess over the day's median of all companies (the lab's own yardstick)."""
    with ProcessPoolExecutor(max_workers=workers) as pool:
        rows = [row for part in pool.map(function, tasks, chunksize=16) for row in part]
    fl.add_excess(rows)
    return rows


def store_rows(root: Path, months: dict[str, date], members: dict[str, dict[str, str]], calendar: list[date],
               workers: int, horizons: tuple[int, ...] = (SIDE_HORIZON, HORIZON)) -> list[dict[str, Any]]:
    """The rows of ``months`` from the ecosystem's own stores; ``members`` gives each month's ticker -> CIK."""
    prices = {fsi.key(p.name[:-len(".csv.gz")]): p for p in (root / "data/price_history").glob("*.csv.gz")}
    starts: dict[tuple[str, str], list[date]] = defaultdict(list)
    for month, start in sorted(months.items()):
        for ticker, cik in members[month].items():
            starts[(fsi.key(ticker), cik)].append(start)
    finra, tasks = fsi.load(root / "cache/finra_short/short_interest.json.gz"), []
    for (ticker, cik), days in sorted(starts.items()):
        facts = root / f"cache/sec_companyfacts/CIK{int(cik):010d}.json.gz"
        if ticker in prices and facts.exists():
            tasks.append((ticker, str(facts), str(prices[ticker]), finra.rows(ticker), days, calendar, horizons))
    return run_tasks(_store_company, tasks, workers)


def coverage_of(frozen: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Per month: symbols listed (funds, warrants and units included), those without a CIK, and those with data."""
    read = Counter(r["date"][:7] for r in rows)
    return {m: {"listed": len(f["members"]) + len(f["without_cik"]), "without_cik": len(f["without_cik"]), "read": read[m]}
            for m, f in frozen.items()}


def forward_rows(root: Path, calendar: list[date], workers: int) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
    frozen, months = load_members(root), month_starts(calendar, FORWARD.months)
    missing = [m for m in FORWARD.months if m not in frozen]
    if missing:
        raise NotFrozen(*missing)
    rows = store_rows(root, months, {m: frozen[m]["members"] for m in months}, calendar, workers)
    return rows, any(r["stopped"] for r in rows), coverage_of(frozen, rows)


def ledger_candidates(root: Path, months: Iterable[str]) -> dict[str, set[str]]:
    """The symbols the traders proposed in each month, from the paper ledger (a side report only)."""
    out: dict[str, set[str]] = {m: set() for m in months}
    db = sqlite3.connect(f"file:{(root / LEDGER_DB).resolve().as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        for session, symbol in db.execute("SELECT DISTINCT session_date, json_extract(record_json, '$.ticker') "
                                          "FROM paper_trade_ledger"):
            if symbol and str(session)[:7] in out:
                out[str(session)[:7]].add(symbol)
    finally:
        db.close()
    return out


# ---------------------------------------------------------------- calibration, status, judging


def _text_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def code_sha() -> str:
    """One stamp over ``CODE``: a change in the shared lab files ends the calibration too."""
    return hashlib.sha256("".join(_text_sha(ROOT / name) for name in CODE).encode()).hexdigest()


def _commit() -> str | None:
    try:
        done = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None


def _ic(rows: list[dict[str, Any]], field: str, sign: int, keep: Callable[[dict[str, Any]], bool]) -> float | None:
    chosen = [{"date": r["date"], "factors": {field: r[field]}, "excess": r["excess"]} for r in rows if keep(r)]
    return fl.rank_ic(chosen, field, HORIZON, {field: sign})["ic"]


def calibration(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The rules' table on the spent months, measured again by this code."""
    gaps = [m["diff_pct"] for m in monthly(rows) if m["diff_pct"] is not None]
    measured = {
        "days_to_cover_all_ic": _ic(rows, "days_to_cover", 1, lambda r: True),
        "days_to_cover_large_ic": _ic(rows, "days_to_cover", 1, lambda r: (r["market_cap"] or 0) >= fl.LARGE_CAP),
        "turnover_micro_ic": _ic(rows, "turnover", -1,
                                 lambda r: r["market_cap"] is not None and r["market_cap"] < fl.LARGE_CAP),
        "top_turnover_diff_pct": round(statistics.fmean(gaps), 2) if gaps else None}
    lines = {name: {"measured": value, "expected": EXPECTED[name][0], "tolerance": EXPECTED[name][1],
                    "ok": value is not None and abs(value - EXPECTED[name][0]) <= EXPECTED[name][1]}
             for name, value in measured.items()}
    return {"ok": all(line["ok"] for line in lines.values()), "observations": len(rows), "lines": lines}


def calibrate(root: Path, workers: int) -> dict[str, Any]:
    calendar = [d for d in store_calendar(root) if d <= SPENT_LAST_CLOSE]
    months, ciks = month_starts(calendar, SPENT.months), _cik_map(root)
    result = {"schema": SCHEMA, "at": datetime.now(timezone.utc).isoformat(), "code_sha256": code_sha(),
              "commit": _commit(), **calibration(store_rows(root, months, {m: ciks for m in months}, calendar, workers))}
    path = root / OUT / "calibration.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if result["ok"] or _calibration_file(root).get("ok") is not True:  # a failed one never replaces a passed one
        path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


class NotCalibrated(Exception):
    """The code has not reproduced the rules' table on the spent months."""


class NotFrozen(Exception):
    """Months (the arguments) without a frozen company list."""


def _calibration_file(root: Path) -> dict[str, Any]:
    try:
        return json.loads((root / OUT / "calibration.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def calibrated(root: Path) -> bool:
    """This very code has reproduced the rules' table."""
    done = _calibration_file(root)
    return done.get("ok") is True and done.get("code_sha256") == code_sha()


def not_calibrated(root: Path) -> dict[str, Any]:
    """What ``judge`` answers then. The lab files change often and the spent months fade from the stores with the years,
    so the way out is the calibrated commit (its own folder, ``--root`` the live one), not a new calibration."""
    done = _calibration_file(root)
    commit = done.get("commit") if done.get("ok") is True else None
    return {"status": "not_calibrated", "calibrated_commit": commit,
            "do_first": f"judge from a copy of commit {commit}, with --root on the live folder" if commit
            else "finra_confirm_test.py calibrate"}


def status(root: Path, calendar: list[date]) -> dict[str, Any]:
    starts, frozen = month_starts(calendar, FORWARD.months), load_members(root)
    return {"months": len(FORWARD.months), "months_started": len(starts),
            "months_matured": sum(matured(calendar, s) for s in starts.values()),
            "frozen": {m: {"companies": len(f["members"]), "without_cik": len(f["without_cik"]), "frozen_at": f["frozen_at"]}
                       for m, f in frozen.items()},
            "not_frozen": [m for m in starts if m not in frozen], "calibrated": calibrated(root)}


def group_counts(root: Path, calendar: list[date], workers: int) -> list[dict[str, Any]]:
    """Companies per group and coverage of the months frozen so far; no outcome is computed."""
    frozen = load_members(root)
    months = {m: s for m, s in month_starts(calendar, FORWARD.months).items() if m in frozen}
    rows = store_rows(root, months, {m: frozen[m]["members"] for m in months}, calendar, workers, horizons=())
    return [{k: m[k] for k in ("month", "top", "rest", "micro", "known", "size_unknown")} for m in monthly(rows)]


def judge(root: Path, sample: Sample, calendar: list[date], load: Callable[[], tuple[list[dict[str, Any]], bool, dict[str, Any]]],
          candidates: Callable[[], dict[str, set[str]]] = dict) -> dict[str, Any]:
    """The one verdict of ``sample``: an existing one is only read, and nothing is loaded before every month matures."""
    path = root / OUT / f"{sample.name}_verdict.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    starts = month_starts(calendar, sample.months)
    ready = sum(matured(calendar, s) for s in starts.values())
    if ready < len(sample.months):
        return {"status": "waiting", "sample": sample.name, "months_matured": ready, "months": len(sample.months)}
    rows, has_delisted, coverage = load()
    months = monthly(rows)
    result = verdict(months, sample, has_delisted=has_delisted)
    payload: dict[str, Any] = {
        "schema": SCHEMA, "status": "judged", "sample": sample.name, "judged_at": datetime.now(timezone.utc).isoformat(),
        "rules": RULES, "rules_sha256": _text_sha(ROOT / RULES),
        "code_sha256": {name: _text_sha(ROOT / name) for name in (*CODE, "finra_confirm_history.py")}, "commit": _commit(),
        "result": result, "coverage": coverage}
    if result["verdict"] == "insufficient":
        months = [{k: v for k, v in m.items() if not k.endswith("diff_pct")} for m in months]
    else:
        payload["side_reports"] = side_reports(rows, candidates())
    payload["by_month"] = months
    payload = json.loads(json.dumps(payload))
    _write_once(path, payload)
    return payload


# ---------------------------------------------------------------- command line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("freeze", "status", "calibrate", "judge"))
    parser.add_argument("--root", type=Path, default=ROOT, help="the folder that holds data/, cache/ and output/")
    parser.add_argument("--groups", action="store_true", help="status: also count the companies per group (~5 min)")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    root, code = args.root, 0
    if args.command == "calibrate":
        result = calibrate(root, args.workers)
        code = 0 if result["ok"] else 1
    else:
        calendar = store_calendar(root)
        if args.command == "freeze":
            result = freeze_all(root, calendar)
            if result["not_frozen"]:
                code = 1
                print("not frozen: " + "; ".join(f"{m}: {why}" for m, why in result["not_frozen"].items()), file=sys.stderr)
        elif args.command == "status":
            result = status(root, calendar)
            if args.groups:
                result["groups"] = group_counts(root, calendar, args.workers)
        else:
            def load() -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
                if not calibrated(root):
                    raise NotCalibrated
                return forward_rows(root, calendar, args.workers)
            try:
                result = judge(root, FORWARD, calendar, load, lambda: ledger_candidates(root, FORWARD.months))
            except NotCalibrated:
                result, code = not_calibrated(root), 2
            except NotFrozen as exc:
                result, code = {"status": "months_not_frozen", "months": list(exc.args)}, 2
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
