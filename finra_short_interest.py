"""FINRA short interest, point in time, as learning evidence in shadow (owner 2026-12-01, step A).

FINRA publishes every listed stock's short position twice a month (settlement on the 15th and at month end), about
seven business days after the settlement date, with the average daily volume, the days to cover and the change from
the previous report. It is read through OpenBB 5 (``openbb-finra``: ``obb.equity.shorts.short_interest``), kept in
``cache/finra_short/short_interest.json.gz`` with the whole history since 2017-12-29, and turned into three factors on
any day using only the reports already published on it:

* ``short_interest_pct_shares``: short position / shares outstanding that day (more shorting, lower returns:
  Asquith-Pathak-Ritter 2005, Boehmer-Huszar-Jordan 2010);
* ``days_to_cover``: short position / average daily volume, as FINRA reports it (Hong-Li-Ni-Scheinkman-Yan 2016);
* ``short_interest_change_pct``: the change from the previous report, as a fraction (shorts rising).

A report counts from ``available_on(settlement)`` = settlement + 8 business days (FINRA's ~7 and one of margin).
Unknown stays unknown: no report yet, a newest available report older than ``STALE_DAYS``, a stock-split report, a
symbol never fetched or a failed request are ``None``, never zero. FINRA files by ticker, not issuer: rows whose issue
name starts with a different word than the newest row's belong to another issuer under the same ticker and are
dropped. A report FINRA revised later carries its revised value (a small look-ahead the store cannot avoid).

The OpenBB call only filters by symbol and always returns the full history, so a new report costs a full pass over
the symbols; the nightly step refreshes them in priority order within a time budget (shortlist and held names
first, then the ones fetched longest ago). Research and shadow only: nothing here changes a score, a limit or an
order (step B, a second source for the short squeeze gate, comes after period P1 with its own design).

    python finra_short_interest.py sync --all-prices [--budget SECONDS]   # first full load (~30 minutes)
    python finra_short_interest.py sync --symbols-file output/babis_shortlist_latest.json
    python finra_short_interest.py status
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import gzip
import json
from pathlib import Path
import re
import time
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
STORE = ROOT / "cache" / "finra_short" / "short_interest.json.gz"
PRICES = ROOT / "data" / "price_history"
SHORTLIST = ROOT / "output" / "babis_shortlist_latest.json"
SCHEMA = "ecosystem.finra_short.v1"
PUBLICATION_BUSINESS_DAYS = 8  # FINRA publishes ~7 business days after settlement; one of margin
STALE_DAYS = 35  # the newest available report older than this (from its settlement) is unknown
CHUNK = 100  # symbols per request (measured 2026-12-01: 100 symbols with full history in ~33 s)
NIGHTLY_BUDGET_SECONDS = 600
SAVE_EVERY_CHUNKS = 10
PROBE_SYMBOL = "SPY"  # always reported; asked alone to tell an outage from two refused symbols
SENTINEL_DAYS = 999.0  # FINRA writes 999.99 days to cover when the average daily volume is zero
FAILED_RETRY_DAYS = 7  # a symbol whose request failed waits this long before the nightly tries it alone again
FACTOR_NAMES = ("short_interest_pct_shares", "days_to_cover", "short_interest_change_pct")
# Row layout in the store
SETTLEMENT, SHORT, PREVIOUS, ADV, DTC, CHANGE_PCT, REVISED, SPLIT, NAME = range(9)

Fetch = Callable[[list[str]], list[dict[str, Any]]]


def available_on(settlement: date) -> date:
    """The first day a report may be used: ``PUBLICATION_BUSINESS_DAYS`` business days (Mon-Fri) after settlement."""
    day, counted = settlement, 0
    while counted < PUBLICATION_BUSINESS_DAYS:
        day += timedelta(days=1)
        counted += day.weekday() < 5
    return day


def _first_word(name: Any) -> str:
    """The issuer's first word, ignoring apostrophes and a leading "The" (Dillard's = Dillards, The AES = AES)."""
    words = re.findall(r"[A-Z0-9]+", str(name or "").upper().replace("'", "").replace("\u2019", ""))
    if words and words[0] == "THE":
        words = words[1:]
    return words[0] if words else ""


def _same_name(a: str, b: str) -> bool:
    """Two first words name the same issuer: equal, one a 4+ letter prefix of the other (Exxon / ExxonMobil), or
    the same first four letters (Nextra / NextEra)."""
    if not a or not b or a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return (len(short) >= 4 and long_.startswith(short)) or (len(a) >= 4 and len(b) >= 4 and a[:4] == b[:4])


def _words(name: Any, n: int) -> tuple[str, ...]:
    words = re.findall(r"[A-Z0-9]+", str(name or "").upper().replace("'", "").replace("\u2019", ""))
    if words and words[0] == "THE":
        words = words[1:]
    return tuple(words[:n])


def _close(a: Any, b: Any) -> bool:
    a, b = _number(a), _number(b)
    return a is not None and b is not None and abs(a - b) <= max(1.0, 0.01 * max(abs(a), abs(b)))


CHAIN_DAYS = 20  # consecutive reports are about 15 days apart
SAME_NAME_GAP_DAYS = 60  # a same-name gap this short is a quiet stretch, not another issuer


def _linked(older: list[Any], newer: list[Any]) -> bool:
    """Two reports belong to the same security. FINRA chains them (the newer's previous position is the older's
    position, within a report or two) whatever the name says (MicroStrategy -> Strategy); otherwise the names
    must agree and either the gap is short, the first two words match or a name is missing."""
    gap = (date.fromisoformat(str(newer[SETTLEMENT])[:10]) - date.fromisoformat(str(older[SETTLEMENT])[:10])).days
    if gap <= CHAIN_DAYS and _close(newer[PREVIOUS], older[SHORT]):
        return True
    if not _same_name(_first_word(older[NAME]), _first_word(newer[NAME])):
        return False
    return (gap <= SAME_NAME_GAP_DAYS or not older[NAME] or not newer[NAME]
            or _words(older[NAME], 2) == _words(newer[NAME], 2))


def same_issuer(rows: list[list[Any]]) -> list[list[Any]]:
    """The newest report and every older one linked to it without a break (code review 2026-12-01, measured on
    the first load: renames FINRA chains are kept, a reused ticker stops the history at the first break, so an
    older issuer with a similar name behind a rename - SunPower / Complete Solaria / SunPower - is dropped)."""
    ordered = sorted(rows or [], key=lambda r: str(r[SETTLEMENT]))
    if not ordered:
        return []
    keep = [ordered[-1]]
    for older in reversed(ordered[:-1]):
        if not _linked(older, keep[-1]):
            break
        keep.append(older)
    return list(reversed(keep))


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def factors(rows: list[list[Any]] | None, as_of: date, shares: float | None) -> dict[str, Any]:
    """The three factors on ``as_of`` from the newest report published by then (unknown when there is none)."""
    out: dict[str, Any] = {name: None for name in FACTOR_NAMES}
    out["settlement_date"] = None
    available = [r for r in same_issuer(rows or [])
                 if available_on(date.fromisoformat(str(r[SETTLEMENT])[:10])) <= as_of]
    if not available:
        return out
    row = max(available, key=lambda r: str(r[SETTLEMENT]))
    settled = date.fromisoformat(str(row[SETTLEMENT])[:10])
    if (as_of - settled).days > STALE_DAYS or row[SPLIT]:
        return out
    short = _number(row[SHORT])
    # FINRA's sentinels: no average volume -> days to cover 999.99; no previous position -> change 100%
    change = None if _number(row[PREVIOUS]) == 0 else _number(row[CHANGE_PCT])
    cover = None if _number(row[ADV]) == 0 or (_number(row[DTC]) or 0) >= SENTINEL_DAYS else _number(row[DTC])
    out["settlement_date"] = settled.isoformat()
    out["days_to_cover"] = cover
    out["short_interest_change_pct"] = None if change is None else change / 100.0
    out["short_interest_pct_shares"] = (None if short is None or not shares or shares <= 0
                                        else short / float(shares))
    return out


class ShortStore:
    """The stored history, read once: ``rows(symbol)``, ``fetched_at(symbol)``, ``newest_settlement``."""

    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        payload = payload or {}
        self.symbols: dict[str, dict[str, Any]] = {}
        for symbol, item in (payload.get("symbols") or {}).items():  # one key per ticker (BRK_B = BRK.B = BRK-B)
            self.symbols.setdefault(key(symbol), item)
        self.built_at = payload.get("built_at")
        settlements = [str(r[SETTLEMENT]) for item in self.symbols.values() for r in item.get("rows") or []]
        self.newest_settlement = max(settlements) if settlements else None

    def rows(self, symbol: str) -> list[list[Any]]:
        return list((self.symbols.get(key(symbol)) or {}).get("rows") or [])

    def fetched_at(self, symbol: str) -> str | None:
        return (self.symbols.get(key(symbol)) or {}).get("fetched_at")

    def failed_at(self, symbol: str) -> str | None:
        return (self.symbols.get(key(symbol)) or {}).get("failed_at")

    def pending(self, symbol: str) -> bool:
        """Not fetched since the newest report in the store became available (its values may be a report behind)."""
        fetched = self.fetched_at(symbol)
        if fetched is None:
            return True
        if not self.newest_settlement:
            return False
        return date.fromisoformat(fetched[:10]) < available_on(date.fromisoformat(self.newest_settlement))


def load(store_path: Path = STORE) -> ShortStore:
    try:
        return ShortStore(json.loads(gzip.decompress(Path(store_path).read_bytes())))
    except (OSError, EOFError, ValueError):
        return ShortStore()


def _save(store: ShortStore, store_path: Path, now: datetime) -> None:
    payload = {"schema": SCHEMA, "built_at": now.isoformat(timespec="seconds"), "symbols": store.symbols}
    store_path = Path(store_path)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = store_path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(json.dumps(payload, separators=(",", ":")).encode("utf-8")))
    tmp.replace(store_path)


def key(symbol: str) -> str:
    """Our ticker in one spelling: price files write BRK_B, the shortlist BRK.B, the SEC map BRK-B."""
    return re.sub(r"[-_/]", ".", str(symbol).strip().upper())


def _alnum(symbol: str) -> str:
    return "".join(ch for ch in str(symbol).upper() if ch.isalnum())


def _store_row(item: dict[str, Any]) -> list[Any]:
    previous, volume = _number(item.get("previous_short_position")), _number(item.get("avg_daily_volume"))
    cover = _number(item.get("days_to_cover"))
    return [str(item.get("settlement_date"))[:10], _number(item.get("current_short_position")), previous, volume,
            None if volume == 0 or (cover or 0) >= SENTINEL_DAYS else cover,  # FINRA's 999.99: no volume
            None if previous == 0 else _number(item.get("change_pct")),  # FINRA's 100%: no previous position
            bool(item.get("revised")), bool(item.get("stock_split")), str(item.get("issue_name") or "")]


def default_fetch() -> Fetch:
    """OpenBB 5 (openbb-finra): full history of the given symbols; FINRA's "no data" is an empty list."""
    def fetch(symbols: list[str]) -> list[dict[str, Any]]:
        from openbb import obb

        try:
            frame = obb.equity.shorts.short_interest(symbol=",".join(symbols), provider="finra").to_dataframe()
        except Exception as exc:  # noqa: BLE001 - only FINRA's "nothing for these symbols" is an answer
            if "EmptyData" in type(exc).__name__ or "no short interest" in str(exc).lower():
                return []
            raise
        records = frame.reset_index().to_dict(orient="records")
        for record in records:
            record["settlement_date"] = str(record.get("settlement_date"))[:10]
        return records
    return fetch


def sync(fetch: Fetch, symbols: list[str], store_path: Path = STORE, *, now: datetime | None = None,
         budget_seconds: float | None = None, pause: float = 2.0, chunk: int = CHUNK,
         timer: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """Fetch ``symbols`` in chunks and merge their history by settlement date (a newer answer wins).

    Never "no short interest" by accident: a failed request is split until the failing symbol is alone (it gets
    ``failed_at`` and keeps its rows), and a symbol that had rows but comes back empty keeps them and counts as
    failed. A symbol FINRA never reported is fetched with no rows. The budget is a deadline, checked before
    every request; when a chunk and both its halves fail and a known good symbol gets no answer either, FINRA or
    the network is out: the pass stops (``provider_down``) and no symbol is marked failed."""
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    store = load(store_path)
    wanted = list(dict.fromkeys(key(s) for s in symbols if str(s).strip()))
    fetched: list[str] = []
    failed: list[str] = []

    def record(part: list[str], records: list[dict[str, Any]]) -> None:
        by_query: dict[str, list[str]] = {}
        for symbol in part:
            by_query.setdefault(_alnum(symbol), []).append(symbol)
        grouped: dict[str, list[list[Any]]] = {symbol: [] for symbol in part}
        for item in records:
            for symbol in by_query.get(_alnum(item.get("symbol", "")), []):
                grouped[symbol].append(_store_row(item))
        for symbol, rows in grouped.items():
            old = store.symbols.get(symbol) or {}
            if not rows and old.get("rows"):
                failed.append(symbol)  # an empty answer for a symbol with history: kept, tried again later
                store.symbols[symbol] = {**old, "failed_at": stamp}
                continue
            merged = {r[SETTLEMENT]: r for r in old.get("rows") or []}
            merged.update({r[SETTLEMENT]: r for r in rows})
            store.symbols[symbol] = {"fetched_at": stamp, "rows": [merged[d] for d in sorted(merged)]}
            fetched.append(symbol)

    last_good: list[str] = []

    def try_fetch(part: list[str]) -> bool:
        try:
            records = fetch([_alnum(symbol) for symbol in dict.fromkeys(part)])
        except Exception:  # noqa: BLE001 - the caller decides: split, stop or record the failure
            return False
        record(part, records)
        last_good[:] = [part[-1]]
        return True

    def provider_answers() -> bool:
        """One request for a symbol known to work (the last good one in this pass, else SPY): two bad symbols
        in different halves look like an outage until FINRA answers it (code review 2026-12-01)."""
        try:
            fetch([_alnum((last_good or [PROBE_SYMBOL])[0])])
        except Exception:  # noqa: BLE001 - no answer for a good symbol: FINRA or the network is out
            return False
        return True

    def mark_failed(symbol: str) -> None:
        failed.append(symbol)
        store.symbols[symbol] = {**(store.symbols.get(symbol) or {}), "failed_at": stamp}

    deadline = None if budget_seconds is None else timer() + budget_seconds

    def over() -> bool:
        return deadline is not None and timer() >= deadline

    def after_fail(part: list[str]) -> str | None:
        """Split a failed part until the failing symbol is alone; stop at the deadline."""
        if len(part) == 1:
            mark_failed(part[0])
            return None
        middle = len(part) // 2
        for half in (part[:middle], part[middle:]):
            if over():
                return "deadline"
            if not try_fetch(half):
                outcome = after_fail(half)
                if outcome:
                    return outcome
        return None

    def run_chunk(part: list[str]) -> str | None:
        """None, "deadline" or "down" (the chunk and both its halves failed: FINRA or the network is out)."""
        if try_fetch(part):
            return None
        if len(part) == 1:
            mark_failed(part[0])
            return None
        middle = len(part) // 2
        halves = (part[:middle], part[middle:])
        results = []
        for half in halves:
            if over():
                return "deadline"
            results.append(try_fetch(half))
        if not any(results):
            if over():
                return "deadline"
            if not provider_answers():
                return "down"
        for half, ok in zip(halves, results):
            if not ok:
                outcome = after_fail(half)
                if outcome:
                    return outcome
        return None

    stopped, down, chunks_done = False, False, 0
    for begin in range(0, len(wanted), chunk):
        if over():
            stopped = True
            break
        outcome = run_chunk(wanted[begin:begin + chunk])
        chunks_done += 1
        if outcome == "deadline":
            stopped = True
            break
        if outcome == "down":
            down = True
            break
        if chunks_done % SAVE_EVERY_CHUNKS == 0:
            _save(store, store_path, now)
        if pause and begin + chunk < len(wanted):
            time.sleep(pause)
    _save(store, store_path, now)
    return {"fetched": len(fetched), "failed": failed, "stopped_by_budget": stopped, "provider_down": down,
            "requested": len(wanted)}

# ---------------------------------------------------------------- settlement calendar and the nightly step
def _business_day_on_or_before(day: date) -> date:
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def next_settlement(after: date) -> date:
    """The next settlement date after ``after``: the 15th and the month's last day, moved back to a weekday
    (US holidays are not modelled; the availability margin covers a day)."""
    day = date(after.year, after.month, 1)
    for _ in range(3):
        mid = _business_day_on_or_before(date(day.year, day.month, 15))
        first_next = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
        end = _business_day_on_or_before(first_next - timedelta(days=1))
        for candidate in (mid, end):
            if candidate > after:
                return candidate
        day = first_next
    raise ValueError(f"no settlement after {after}")


def report_due(store: ShortStore, today: date) -> bool:
    """A refresh is worth a pass: the next report may be out, or some stored symbol still waits for the newest."""
    if not store.newest_settlement:
        return True
    if today >= available_on(next_settlement(date.fromisoformat(store.newest_settlement))):
        return True
    # a symbol whose last request failed is retried in the next due pass, not a reason for a pass every night
    return any(store.fetched_at(symbol) is not None and store.pending(symbol)
               and (store.failed_at(symbol) or "") <= (store.fetched_at(symbol) or "")
               for symbol in store.symbols)


def priority_symbols(root: Path = ROOT, store: ShortStore | None = None) -> list[str]:
    """Held positions and tonight's trader candidates, then yesterday's shortlist, then every stored or priced
    symbol: the ones never fetched first, then the ones fetched longest ago."""
    import news_watch

    store = store if store is not None else load()
    first: list[str] = [key(s) for s in news_watch.watched_symbols(Path(root))]
    try:
        first += _symbols_from_file(Path(root) / "output" / SHORTLIST.name)
    except (OSError, ValueError):
        pass
    rest = set(store.symbols) | {key(s) for s in price_symbols(Path(root) / "data" / "price_history")}
    ordered = sorted(rest, key=lambda s: (store.fetched_at(s) or "", s))
    return list(dict.fromkeys([key(s) for s in first] + ordered))


def sync_nightly(today: date, fetch: Fetch | None = None, root: Path = ROOT, store: ShortStore | None = None,
                 store_path: Path = STORE) -> dict[str, Any]:
    """The nightly step: nothing when no report is due and nothing waits; else a budgeted pass in priority order."""
    store = store if store is not None else load(store_path)
    retry_before = (today - timedelta(days=FAILED_RETRY_DAYS)).isoformat()
    unfetched = [s for s in price_symbols(Path(root) / "data" / "price_history")
                 if store.fetched_at(s) is None and (store.failed_at(s) or "")[:10] < retry_before]
    if report_due(store, today):
        symbols = priority_symbols(root, store)
    elif unfetched:
        symbols = unfetched  # nothing new from FINRA: only the symbols never stored (new listings, old failures)
    else:
        return {"status": "nothing_due", "newest_settlement": store.newest_settlement}
    result = sync(fetch or default_fetch(), symbols, store_path, budget_seconds=NIGHTLY_BUDGET_SECONDS)
    return {"status": "provider_down" if result["provider_down"] else "ok", **result,
            "failed": len(result["failed"]),
            "newest_settlement": load(store_path).newest_settlement}


def annotate(rows: list[dict[str, Any]], store: ShortStore | None = None, today: date | None = None) -> int:
    """Shadow: add ``finra_short`` to each Giannis row (unknown when the symbol waits for a refresh or has no
    report). Never part of the score. Returns how many rows have a known days to cover."""
    store = store if store is not None else load()
    today = today or date.today()
    known = 0
    for row in rows:
        symbol = key(row.get("ticker") or "")
        pending = store.pending(symbol)
        values = factors(None if pending else store.rows(symbol), today, _number(row.get("shares_outstanding")))
        row["finra_short"] = {"as_of": today.isoformat(), "pending": pending, **values}
        known += values["days_to_cover"] is not None
    return known


def price_symbols(directory: Path = PRICES) -> list[str]:
    return sorted(p.name[:-len(".csv.gz")] for p in Path(directory).glob("*.csv.gz"))


def status(store_path: Path = STORE) -> dict[str, Any]:
    store = load(store_path)
    return {"symbols": len(store.symbols), "with_rows": sum(1 for v in store.symbols.values() if v.get("rows")),
            "newest_settlement": store.newest_settlement, "built_at": store.built_at,
            "pending": sum(1 for s in store.symbols if store.pending(s))}


def _symbols_from_file(path: Path) -> list[str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = data.get("shortlist", []) if isinstance(data, dict) else data
    out = []
    for row in rows:
        value = (row.get("ticker") or row.get("symbol")) if isinstance(row, dict) else row
        if value:
            out.append(str(value).upper())
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("sync")
    which = run.add_mutually_exclusive_group(required=True)
    which.add_argument("--symbols-file", type=Path)
    which.add_argument("--all-prices", action="store_true")
    run.add_argument("--budget", type=float, default=None, help="seconds; default: no limit")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    if args.command == "status":
        print(json.dumps(status(), indent=2))
        return 0
    symbols = price_symbols() if args.all_prices else _symbols_from_file(args.symbols_file)
    result = sync(default_fetch(), symbols, budget_seconds=args.budget)
    print(json.dumps({**result, "failed": len(result["failed"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
