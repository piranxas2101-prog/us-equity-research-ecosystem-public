"""The FINRA confirmatory test on 2018-2021, from a Sharadar "Prices" download. Research only.

The rules, the groups and the verdict are ``finra_confirm_test.py`` unchanged; this file only turns the download into
the rows they read (``docs/superpowers/specs/2026-12-22-finra-confirmatory-test-design.md``, "The same question 1 on
2018-2021"). DIR holds ``tickers``, ``actions`` and ``stocks`` (.csv or .csv.zip) as downloaded, and next to them what
``fetch`` adds: FINRA's history (finra.json.gz) and the SEC facts the ecosystem does not hold (companyfacts/).

    finra_confirm_history.py check --source DIR    # companies, and what is still missing; reads no price
    finra_confirm_history.py fetch --source DIR    # FINRA history and SEC facts for the missing ones (network, hours)
    finra_confirm_history.py judge --source DIR    # once; written once, then only read

What the vendor's pages do not say and the first real download must show: the layout of the SEC link that holds the
CIK (``check`` lists companies without one) and how a reused ticker is numbered (taken here as digits at the end).
"""
from __future__ import annotations

import argparse
from array import array
from collections import Counter, defaultdict
import csv
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Callable, Iterator
import zipfile

import finra_confirm_test as fct
import finra_short_interest as fsi

FIRST_START = date(2018, 2, 1)
LAST_CLOSE = date(2021, 10, 8)  # the ecosystem's own price store, already looked at, starts on 2021-10-11
SAME_FACTOR = 0.02  # closer than this is rounding, not another split
Period = tuple[str, date, date]


# ---------------------------------------------------------------- the download


def _table(source: Path, name: str, columns: tuple[str, ...]) -> Iterator[list[str]]:
    """The wanted columns of every row of ``name``.csv, zipped or not."""
    def read(handle: Any) -> Iterator[list[str]]:
        reader = csv.reader(handle)
        header = [h.strip().lower() for h in next(reader, [])]
        absent = [c for c in columns if c not in header]
        if absent:
            raise ValueError(f"{name}: no column {', '.join(absent)}")
        at = [header.index(c) for c in columns]
        for row in reader:
            if len(row) > max(at):
                yield [row[i].strip() for i in at]

    zipped = Path(source) / f"{name}.csv.zip"
    if zipped.exists():
        with zipfile.ZipFile(zipped) as archive:
            inside = [n for n in archive.namelist() if n.lower().endswith(".csv")]
            if len(inside) != 1:
                raise ValueError(f"{zipped.name}: expected one CSV, found {len(inside)}")
            with archive.open(inside[0]) as raw:
                yield from read(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
    else:
        with open(Path(source) / f"{name}.csv", encoding="utf-8", newline="") as handle:
            yield from read(handle)


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _cik(link: str) -> int | None:
    found = re.search(r"CIK=?0*(\d+)", link, re.IGNORECASE) or re.search(r"(?<!\d)0*(\d{1,10})(?!\d)", link)
    return int(found.group(1)) if found else None


def symbols_used(ticker: str, changes: list[tuple[date, str]]) -> list[Period]:
    """(symbol, first day, last day) from the changes (effective day, the symbol until then)."""
    def plain(symbol: str) -> str:  # the vendor numbers a delisted company whose ticker is used again
        return re.sub(r"\d+$", "", symbol) or symbol

    out, since = [], date.min
    for day, old in sorted(changes):
        out.append((plain(old), since, day - timedelta(days=1)))
        since = day
    return [*out, (plain(ticker), since, date.max)]


def companies(source: Path) -> list[dict[str, Any]]:
    """The exchange-listed common stocks with a price between the first month and the last outcome."""
    changes: dict[str, list[tuple[date, str]]] = defaultdict(list)
    for day, action, ticker, old in _table(source, "actions", ("date", "action", "ticker", "contraticker")):
        if action == "tickerchangefrom" and old and _day(day):
            changes[ticker].append((_day(day), old))
    out: dict[str, dict[str, Any]] = {}
    fields = ("table", "ticker", "exchange", "isdelisted", "category", "firstpricedate", "lastpricedate", "secfilings")
    for table, ticker, exchange, delisted, category, first, last, link in _table(source, "tickers", fields):
        begin, end = _day(first), _day(last)
        if (table.lower() not in ("stocks", "sep") or "common stock" not in category.lower()
                or "warrant" in category.lower() or exchange.upper() == "OTC" or not begin or not end
                or begin > LAST_CLOSE or end < FIRST_START):
            continue
        out[ticker] = {"ticker": ticker, "cik": _cik(link), "delisted": delisted.upper() == "Y", "first": begin,
                       "last": end, "symbols": symbols_used(ticker, changes[ticker])}
    return [out[t] for t in sorted(out)]


def _splits(days: list[date], factors: list[float]) -> list[tuple[str, str, float]]:
    """(start, end, traded close over adjusted close) per stretch without a split, in ``fundamental_lab``'s layout."""
    runs: list[tuple[date, float]] = []
    for day, factor in zip(days, factors):
        if not runs or abs(factor / runs[-1][1] - 1) > SAME_FACTOR:
            runs.append((day, factor))
    starts = [date.min] + [day - timedelta(days=1) for day, _ in runs[1:]]
    return [(start.isoformat(), end.isoformat(), factor)
            for start, end, (_, factor) in zip(starts, [*starts[1:], date.max], runs)]


def read_prices(source: Path, wanted: set[str]) -> dict[str, dict[str, Any]]:
    """Per ticker its days and split-adjusted closes up to LAST_CLOSE, and its splits up to today."""
    stored: dict[str, tuple[array, array, array]] = {}
    for ticker, text, close, traded in _table(source, "stocks", ("ticker", "date", "close", "closeunadj")):
        day = _day(text)
        if ticker not in wanted or day is None:
            continue
        try:
            price, real = float(close), float(traded)
        except ValueError:
            continue
        if price > 0 and real > 0:
            series = stored.setdefault(ticker, (array("l"), array("d"), array("d")))
            for column, value in zip(series, (day.toordinal(), price, real / price)):
                column.append(value)
    out = {}
    for ticker, (ordinals, closes, factors) in stored.items():
        order = sorted(range(len(ordinals)), key=ordinals.__getitem__)
        days = [date.fromordinal(ordinals[i]) for i in order]
        kept = [i for i, day in zip(order, days) if day <= LAST_CLOSE]
        out[ticker] = {"days": days[:len(kept)], "closes": [closes[i] for i in kept],
                       "splits": _splits(days, [factors[i] for i in order])}
    return out


def calendar_of(prices: dict[str, dict[str, Any]]) -> list[date]:
    """The days on which at least half as many companies traded as on the busiest day."""
    counts = Counter(day for series in prices.values() for day in series["days"])
    busiest = max(counts.values(), default=0)
    return sorted(day for day, count in counts.items() if count * 2 >= busiest)


# ---------------------------------------------------------------- FINRA and SEC next to it


def finra_store(source: Path) -> Path:
    return Path(source) / "finra.json.gz"


def facts_file(root: Path, source: Path, cik: int) -> Path | None:
    name = f"CIK{cik:010d}.json.gz"
    return next((p for p in (Path(source) / "companyfacts" / name, root / "cache/sec_companyfacts" / name) if p.exists()), None)


def reports_of(company: dict[str, Any], store: fsi.ShortStore) -> list[list[Any]]:
    """One report per settlement of the company's life: the symbol in use that day, else its last symbol."""
    chosen: dict[date, list[Any]] = {}
    last = company["symbols"][-1][0]
    for symbol, start, end in [(last, date.min, date.max), *company["symbols"]]:
        for row in store.rows(symbol):
            settled = date.fromisoformat(str(row[fsi.SETTLEMENT])[:10])
            if start <= settled <= end and company["first"] <= settled <= company["last"]:
                chosen[settled] = row
    return [chosen[day] for day in sorted(chosen)]


def missing_inputs(root: Path, source: Path) -> dict[str, Any]:
    """What ``fetch`` still has to bring; no price is read."""
    found, store = companies(source), fsi.load(finra_store(source))
    known = [c for c in found if c["cik"] is not None]
    symbols = {s for c in known for s, _, _ in c["symbols"]}
    return {"companies": len(found), "delisted": sum(c["delisted"] for c in found),
            "without_cik": [c["ticker"] for c in found if c["cik"] is None],
            "symbols": sorted(s for s in symbols if not store.rows(s) and store.fetched_at(s) is None),
            "ciks": sorted({c["cik"] for c in known if facts_file(root, source, c["cik"]) is None})}


def fetch_facts(ciks: list[int], directory: Path, fetch: Callable[[int], dict[str, Any]], limiter: Any,
                wait: Callable[[float], None] = time.sleep) -> dict[str, int]:
    """SEC company facts into ``directory``; a refusal (429) stops the pass, a CIK without facts is only counted."""
    from companyfacts_cache import CompanyFactsCache

    cache, counts = CompanyFactsCache(directory, mode="reuse"), Counter(downloaded=0, absent=0, failed=0, left=0)
    for done, cik in enumerate(ciks):
        while not (decision := limiter.permit("sec", max_interval_wait_seconds=2.0)).permitted:
            if decision.reason_code not in ("minute_budget_exhausted", "minimum_interval"):
                return {**counts, "left": len(ciks) - done}
            wait(5.0)
        try:
            raw = fetch(cik)
        except (RuntimeError, OSError) as exc:
            refused, absent = "429" in str(exc), "HTTP 404" in str(exc)
            limiter.record_result("sec", "rate_limited" if refused else "ok" if absent else "failed")
            if refused:
                return {**counts, "left": len(ciks) - done}
            counts["absent" if absent else "failed"] += 1
            continue
        limiter.record_result("sec", "ok")
        cache.store(cik, raw)
        counts["downloaded"] += 1
    return dict(counts)


# ---------------------------------------------------------------- the rows and the verdict


def _history_company(task: tuple[str, str, dict[str, Any], list[list[Any]], list[date], list[date]]) -> list[dict[str, Any]]:
    ticker, facts_path, prices, finra, starts, calendar = task
    try:
        raw = fct.share_facts(Path(facts_path))
    except (OSError, EOFError, ValueError):
        return []
    return fct.company_rows({"ticker": ticker, "raw": raw, "finra": fsi.same_issuer(finra), **prices}, starts, calendar)


def history_rows(root: Path, source: Path, workers: int
                 ) -> tuple[list[dict[str, Any]], list[date], bool, dict[str, Any]]:
    """(rows, calendar, whether delisted companies are among the rows, what was left out)."""
    found, store = companies(source), fsi.load(finra_store(source))
    prices = read_prices(source, {c["ticker"] for c in found})
    calendar = calendar_of(prices)
    starts = sorted(fct.month_starts(calendar, fct.HISTORY.months).values())
    tasks, left_out = [], Counter()
    for c in found:
        facts = facts_file(root, source, c["cik"]) if c["cik"] is not None else None
        why = "without_prices" if c["ticker"] not in prices else "without_cik" if c["cik"] is None else \
            "without_facts" if facts is None else None
        if why:
            left_out[f"{why}_{'delisted' if c['delisted'] else 'listed'}"] += 1
        else:
            tasks.append((c["ticker"], str(facts), prices[c["ticker"]], reports_of(c, store), starts, calendar))
    rows = fct.run_tasks(_history_company, tasks, workers)
    seen = {r["ticker"] for r in rows}
    return rows, calendar, any(c["delisted"] and c["ticker"] in seen for c in found), {
        "companies": len(found), "delisted": sum(c["delisted"] for c in found), "read": len(seen), **left_out}


def judge_history(root: Path, source: Path, workers: int) -> dict[str, Any]:
    if (root / fct.OUT / f"{fct.HISTORY.name}_verdict.json").exists():
        return fct.judge(root, fct.HISTORY, [], dict)
    if not fct.calibrated(root):
        raise fct.NotCalibrated
    rows, calendar, has_delisted, coverage = history_rows(root, source, workers)
    return fct.judge(root, fct.HISTORY, calendar, lambda: (rows, has_delisted, coverage))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("check", "fetch", "judge"))
    parser.add_argument("--source", type=Path, required=True, help="the folder with the Sharadar files")
    parser.add_argument("--root", type=Path, default=fct.ROOT, help="the folder that holds data/, cache/ and output/")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    code = 0
    if args.command == "check":
        need = missing_inputs(args.root, args.source)
        result = {**need, "symbols": len(need["symbols"]), "ciks": len(need["ciks"]),
                  "without_cik": len(need["without_cik"]), "without_cik_examples": need["without_cik"][:20]}
    elif args.command == "fetch":
        from provider_rate_limiter import SharedProviderRateLimiter
        from research_workflow_orchestrator import load_env
        from sec_xbrl_pilot import fetch_companyfacts

        load_env(fct.ROOT / ".env")  # SEC_USER_AGENT, never printed
        agent = os.getenv("SEC_USER_AGENT", "").strip()
        if not agent:
            raise SystemExit("SEC_USER_AGENT is not configured")
        need = missing_inputs(args.root, args.source)
        finra = fsi.sync(fsi.default_fetch(), need["symbols"], finra_store(args.source))
        result = {"finra": {**finra, "failed": len(finra["failed"])},
                  "sec": fetch_facts(need["ciks"], args.source / "companyfacts",
                                     lambda cik: fetch_companyfacts(cik, agent), SharedProviderRateLimiter())}
    else:
        try:
            result = judge_history(args.root, args.source, args.workers)
        except fct.NotCalibrated:
            result, code = fct.not_calibrated(args.root), 2
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
