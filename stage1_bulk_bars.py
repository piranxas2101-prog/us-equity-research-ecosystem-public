"""Daily bars for Babis's stage-1 scan, many symbols per request (owner 2026-12-16).

Babis asked the price provider for ~5,650 symbols one by one, 70 minutes a night. The same endpoint answers for many
symbols at once. This step runs before the scan and asks with exactly the settings of the single request
(``us_equity_monitor.alpaca_bars_request``): same feed, adjustment and window. Market data only: no account, no order.

``pipeline.stage1_bulk_bars`` in scanner_config.json: ``off`` (default: nothing is asked), ``shadow`` (Babis works as
before and every symbol's two sets of bars are compared), ``on`` (Babis reads these bars; a symbol without them is
asked as before). ``on`` is the owner's decision after three shadow nights.

A symbol is stored only when all its pages arrived. The bars count for one night: same last closed session, same
settings, asked while the market was closed; otherwise they are ignored. A provider that does not answer, or refuses
everything, is left early: Babis waits for this step. After a 429 the step stops and ends only when the provider's block is over, so
that Babis never starts inside it and takes other providers' prices for its first symbols.
"""
from __future__ import annotations

import argparse
import http.client
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable
from urllib import error
import zlib

import pandas as pd

import trading_clock
import us_equity_monitor as monitor
from monitor_core import provider_symbol_candidates

ROOT = Path(__file__).resolve().parent
STORE = ROOT / "cache" / "stage1_bulk_bars.sqlite3"
ROUTES = ROOT / "output" / "all_listed_universe_routes_latest.json"
REPORT = ROOT / "output" / "stage1_bulk_bars_latest.json"
SHADOW_REPORT = ROOT / "output" / "stage1_bulk_bars_shadow_latest.json"
SHADOW_HISTORY = ROOT / "output" / "stage1_bulk_bars_shadow_history.jsonl"
PROVIDER = "alpaca"
BATCH = 100
MAX_PAGES = 200  # per batch: many times what a hundred symbols need
RETRY_AFTER_SECONDS = 2.0
REPLACE_TRIES = 3
FAILED_IN_A_ROW = 3  # batches, each asked twice with a limit of 60 seconds
REFUSED_AND_NOTHING_ELSE = 10  # symbols refused one by one before any answer: the request itself is wrong
COLUMNS = ("Open", "High", "Low", "Close", "Volume")
EXAMPLES = 50


class _Blocked(Exception):
    """The provider answered 429 or its budget is used: nothing more is asked tonight."""


class _Refused(Exception):
    """The provider answered 400: a symbol of the batch is not one of its own."""


def mode(config: dict[str, Any]) -> str:
    value = str((config.get("pipeline") or {}).get("stage1_bulk_bars") or "off").strip().lower()
    return value if value in ("shadow", "on") else "off"


def scanned_symbols(routes: dict[str, Any]) -> list[str]:
    """The symbols the central scan asks prices for (a deferred route is not scanned)."""
    return [str(r["ticker"]) for r in routes.get("routes") or [] if r.get("ticker") and not r.get("defer_market_scan")]


def _settings(market_cfg: dict[str, Any], lookback_days: int) -> dict[str, Any]:
    return {"feed": str(market_cfg.get("alpaca_feed", "iex")), "adjustment": str(market_cfg.get("adjustment", "raw")),
            "lookback_days": int(lookback_days)}


# ---------------------------------------------------------------- collecting


class _Reader:
    """Asks the endpoint through the shared limiter and follows the pages of one batch."""

    def __init__(self, market_cfg: dict[str, Any], lookback_days: int, end: datetime, fetch: Callable[..., dict[str, Any]],
                 limiter: Any, now: Callable[[], datetime], sleeper: Callable[[float], None]) -> None:
        self.market_cfg, self.lookback_days, self.end = market_cfg, lookback_days, end
        self.fetch, self.limiter, self.now, self.sleeper = fetch, limiter, now, sleeper
        self.requests = 0

    def wait_until(self, moment: str | None) -> None:
        seconds = (datetime.fromisoformat(moment) - self.now()).total_seconds() if moment else 60.0
        self.sleeper(max(1.0, seconds))

    def _page(self, group: list[str], token: str | None) -> dict[str, Any]:
        while not (decision := self.limiter.permit(PROVIDER, max_interval_wait_seconds=5.0)).permitted:
            if decision.reason_code not in ("minute_budget_exhausted", "minimum_interval"):
                raise _Blocked(decision.reason_code)
            self.wait_until(decision.next_eligible_at)
        self.requests += 1
        url, headers = monitor.alpaca_bars_request(",".join(group), self.lookback_days, self.market_cfg, self.end, token)
        try:
            page = self.fetch(url, headers=headers)
        except error.HTTPError as exc:
            self.limiter.record_result(PROVIDER, "rate_limited" if exc.code == 429 else "failed")
            if exc.code == 429:
                raise _Blocked("http_429") from exc
            if exc.code == 400:
                raise _Refused from exc
            raise
        except (OSError, ValueError, http.client.HTTPException) as exc:  # a connection cut while reading is no OSError
            self.limiter.record_result(PROVIDER, "failed")
            raise ValueError(f"no answer: {type(exc).__name__}") from exc
        self.limiter.record_result(PROVIDER, "success")
        if not isinstance(page, dict) or not isinstance(page.get("bars") or {}, dict):
            raise ValueError("an answer of another shape")
        return page

    def _asked_twice(self, group: list[str], token: str | None) -> dict[str, Any]:
        try:
            return self._page(group, token)
        except (OSError, ValueError):  # an HTTPError is an OSError; 400 and 429 have their own exceptions
            self.sleeper(RETRY_AFTER_SECONDS)
            return self._page(group, token)

    def read(self, group: list[str]) -> dict[str, list[dict[str, Any]]]:
        """All pages of the group; an error anywhere loses the group, never half a symbol."""
        bars: dict[str, list[dict[str, Any]]] = {}
        token: str | None = None
        seen: set[str] = set()
        for _ in range(MAX_PAGES):
            page = self._asked_twice(group, token)
            for symbol, rows in (page.get("bars") or {}).items():
                if symbol in group:  # a symbol nobody asked for in this batch is not this batch's to store
                    if not isinstance(rows or [], list):
                        raise ValueError("bars of another shape")
                    bars.setdefault(symbol, []).extend(rows or [])
            token = page.get("next_page_token")
            if not token:
                return bars
            if token in seen:
                break
            seen.add(token)
        raise ValueError("the pages do not end")


def collect(symbols: list[str], market_cfg: dict[str, Any], lookback_days: int, store: Path = STORE, *,
            fetch: Callable[..., dict[str, Any]], limiter: Any, batch: int = BATCH,
            now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
            sleeper: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Asks for every symbol (canonical tickers) and replaces the store when done."""
    started, end = time.perf_counter(), now()
    wanted = sorted({provider_symbol_candidates(s, PROVIDER)[0] for s in symbols})
    queue = [wanted[i:i + batch] for i in range(0, len(wanted), batch)]
    reader = _Reader(market_cfg, lookback_days, end, fetch, limiter, now, sleeper)
    refused: list[str] = []
    failed: list[str] = []
    with_bars = bar_count = answered = failed_in_a_row = 0
    blocked = False
    stopped: str | None = None
    session = trading_clock.last_closed_session(end)
    meta = {"settings": _settings(market_cfg, lookback_days), "collected_at": end.isoformat(),
            "last_closed_session": session.isoformat() if session else None}
    store.parent.mkdir(parents=True, exist_ok=True)
    fresh = store.with_name(store.name + ".new")
    fresh.unlink(missing_ok=True)
    with closing(sqlite3.connect(fresh)) as db:
        db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("CREATE TABLE bars(symbol TEXT PRIMARY KEY, rows BLOB NOT NULL)")
        db.executemany("INSERT INTO meta VALUES(?,?)", [(key, json.dumps(value)) for key, value in meta.items()])
        while queue:
            if failed_in_a_row >= FAILED_IN_A_ROW:
                stopped = "provider_not_answering"
                break
            if not answered and len(refused) >= REFUSED_AND_NOTHING_ELSE:
                stopped = "every_request_refused"
                break
            group = queue.pop(0)
            try:
                found = {symbol: rows for symbol, rows in reader.read(group).items() if rows}
            except _Blocked:
                blocked = True
                queue.insert(0, group)
                break
            except _Refused:
                if len(group) == 1:
                    refused += group
                else:  # halves, until the refused symbol stands alone
                    middle = len(group) // 2
                    queue[:0] = [group[:middle], group[middle:]]
                continue
            except (OSError, ValueError):
                failed += group
                failed_in_a_row += 1
                continue
            answered += 1
            failed_in_a_row = 0
            db.executemany("INSERT INTO bars VALUES(?,?)",
                           [(symbol, zlib.compress(json.dumps(rows).encode("utf-8"), 3)) for symbol, rows in found.items()])
            with_bars += len(found)
            bar_count += sum(map(len, found.values()))
        db.commit()
    for attempt in range(REPLACE_TRIES):  # another program may read the old store at this moment
        try:
            os.replace(fresh, store)
            break
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                raise
            sleeper(2.0)
    if blocked:
        while not (decision := limiter.permit(PROVIDER)).permitted and decision.reason_code == "rate_limited":
            reader.wait_until(decision.next_eligible_at)
    return {"schema": "ecosystem.stage1_bulk_bars.v1", **meta,
            "status": ("rate_limited" if blocked else "empty" if not with_bars else "partial" if failed or stopped
                       else "complete"), "stopped": stopped,
            "symbols": len(wanted), "with_bars": with_bars, "bars": bar_count, "requests": reader.requests,
            "refused": refused, "failed": failed, "not_asked": [symbol for group in queue for symbol in group],
            "seconds": round(time.perf_counter() - started, 1)}


# ---------------------------------------------------------------- use by Babis


def _asked_in_session(collected_at: str) -> bool:
    """Whether the market was open at that moment. A moment that cannot be judged counts as open."""
    try:
        moment = datetime.fromisoformat(collected_at).astimezone(trading_clock.EASTERN)
        hours = trading_clock.session(moment.date())
    except Exception:  # noqa: BLE001 - unreadable time, or a day outside the calendar
        return True
    return hours is not None and hours[0] <= moment < hours[1]


class BulkBars:
    """Tonight's bars, by the provider's own symbol."""

    def __init__(self, path: Path, collected_at: str) -> None:
        self.path, self.collected_at = path, collected_at
        self.unreadable = False  # after one failed read the night goes on without the store: each try costs a wait

    @classmethod
    def open(cls, path: Path, market_cfg: dict[str, Any], lookback_days: int, *, now: datetime) -> BulkBars | None:
        """None unless the bars are of the last closed session, were asked with today's settings and while the market
        was closed: a run by day, or a resumed one, would use a last bar that was still moving."""
        try:
            with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as db:
                meta = {key: json.loads(value) for key, value in db.execute("SELECT key,value FROM meta")}
        except (sqlite3.Error, ValueError):
            return None
        session = trading_clock.last_closed_session(now)
        if (session is None or meta.get("last_closed_session") != session.isoformat()
                or meta.get("settings") != _settings(market_cfg, lookback_days)
                or _asked_in_session(str(meta.get("collected_at")))):
            return None
        return cls(path, str(meta.get("collected_at")))

    def rows(self, provider_symbol: str) -> list[dict[str, Any]] | None:
        with closing(sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)) as db:
            row = db.execute("SELECT rows FROM bars WHERE symbol=?", (provider_symbol,)).fetchone()
        return None if row is None else json.loads(zlib.decompress(row[0]))

    def history(self, provider_symbol: str) -> pd.DataFrame | None:
        """The frame the single request would have given; None sends the symbol to the single request."""
        if self.unreadable:
            return None
        try:
            rows = self.rows(provider_symbol)
            return None if not rows else monitor.history_from_ohlc_rows(rows, "t", "o", "h", "l", "c", "v")
        except sqlite3.OperationalError:  # locked or gone: the rest of the scan asks as before
            self.unreadable = True
            return None
        except Exception:  # noqa: BLE001 - called outside the provider's try: whatever is wrong, ask as before
            return None

    def compare(self, symbol: str, provider_symbol: str, single: pd.DataFrame) -> None:
        """Nothing to compare: these bars are the ones in use."""


class Shadow:
    """Babis works with the single requests; each answer is compared with the bulk bars."""

    def __init__(self, bulk: BulkBars) -> None:
        self.bulk = bulk
        self.counts = dict.fromkeys(("compared", "identical", "window_start_only", "last_bar_only", "different",
                                     "not_in_bulk", "not_compared"), 0)
        self.examples: list[dict[str, Any]] = []

    def history(self, provider_symbol: str) -> None:
        return None

    def compare(self, symbol: str, provider_symbol: str, single: pd.DataFrame) -> None:
        """Never raises: it is called where an error means that the provider failed and the next one is asked."""
        try:
            self._compare(symbol, provider_symbol, single)
        except Exception:  # noqa: BLE001
            self.counts["not_compared"] += 1

    def _compare(self, symbol: str, provider_symbol: str, single: pd.DataFrame) -> None:
        bulk = self.bulk.history(provider_symbol)
        if bulk is None:
            self.counts["not_in_bulk"] += 1
            return
        self.counts["compared"] += 1
        kind, example = _difference(single, bulk)
        self.counts[kind] += 1
        if example and len(self.examples) < EXAMPLES:
            self.examples.append({"symbol": symbol, "kind": kind, **example})

    def report(self) -> dict[str, Any]:
        return {"schema": "ecosystem.stage1_bulk_bars_shadow.v1", "generated_at": datetime.now(timezone.utc).isoformat(),
                "collected_at": self.bulk.collected_at, "counts": dict(self.counts), "examples": self.examples}

    def write(self, path: Path = SHADOW_REPORT, history: Path = SHADOW_HISTORY) -> str:
        """The report, after hours of scanning: a disk error is said, never raised."""
        report = self.report()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            with history.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({key: report[key] for key in ("generated_at", "collected_at", "counts")}) + "\n")
        except OSError as exc:
            return f"{report['counts']} (report not written: {type(exc).__name__})"
        return str(report["counts"])


def _difference(single: pd.DataFrame, bulk: pd.DataFrame) -> tuple[str, dict[str, Any] | None]:
    """How two sets of bars differ: the window's first days (the scan passes midnight UTC), the last bar (the provider
    completed it between the two requests), or anything else."""
    start = max(single.index[0], bulk.index[0])
    a, b = single[single.index >= start], bulk[bulk.index >= start]
    if not a.index.equals(b.index):
        days = a.index.symmetric_difference(b.index)
        return "different", {"day": str(days[0].date()), "field": "missing day", "single": len(a), "bulk": len(b)}
    for days, kind in ((a.index[:-1], "different"), (a.index[-1:], "last_bar_only")):
        for field in COLUMNS:
            x, y = a.loc[days, field], b.loc[days, field]
            unequal = (~((x == y) | (x.isna() & y.isna()))).to_numpy()
            if unequal.any():
                day = days[unequal][0]
                return kind, {"day": str(day.date()), "field": field, "single": float(x[day]), "bulk": float(y[day])}
    return ("identical" if len(single) == len(bulk) else "window_start_only"), None


def for_babis(config: dict[str, Any], data_sources_cfg: dict[str, Any], lookback_days: int, *, path: Path = STORE,
              now: datetime | None = None) -> BulkBars | Shadow | None:
    wanted = mode(config)
    if wanted == "off":
        return None
    bulk = BulkBars.open(path, data_sources_cfg.get("market_data") or {}, lookback_days,
                         now=now or datetime.now(timezone.utc))
    return bulk if bulk is None or wanted == "on" else Shadow(bulk)


# ---------------------------------------------------------------- the nightly step


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=ROOT / "scanner_config.json")
    args = parser.parse_args(argv)
    config = json.loads(args.config.read_text(encoding="utf-8-sig"))
    if mode(config) == "off":
        print(json.dumps({"skipped": "pipeline.stage1_bulk_bars is off"}))
        return 0
    from provider_rate_limiter import SharedProviderRateLimiter
    from research_workflow_orchestrator import load_env

    load_env(ROOT / ".env")  # the credentials Babis already uses for market data, never printed
    data_sources, _ = monitor.build_stage1_data_sources_cfg(config)
    try:
        report = collect(scanned_symbols(json.loads(ROUTES.read_text(encoding="utf-8-sig"))), data_sources["market_data"],
                         int(config["scan"]["lookback_days"]), fetch=monitor.fetch_json_url,
                         limiter=SharedProviderRateLimiter())
    except Exception as exc:  # noqa: BLE001 - the report must say tonight's outcome, not yesterday's; Babis asks as before
        report = {"schema": "ecosystem.stage1_bulk_bars.v1", "status": "failed", "error": type(exc).__name__,
                  "symbols": None, "with_bars": None, "requests": None, "seconds": None}
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("status", "symbols", "with_bars", "requests", "seconds")}))
    return 0 if report["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
