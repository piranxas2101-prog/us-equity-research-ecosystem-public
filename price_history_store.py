"""Daily price history for every company Babis scans, kept on disk for backtests and research.

The nightly scan downloads ~420 days of prices per company and keeps none of it, so nothing could be backtested.
This store keeps five years of daily OHLCV per symbol (``data/price_history/<SYMBOL>.csv.gz``), downloaded once and
then extended by the new days only. Prices come from yfinance in batches (raw, unadjusted closes plus the adjusted
close, as yfinance reports them). A symbol yfinance does not answer for stays absent and is listed as such; nothing is
filled in. Research only: no agent reads the store during the nightly run.

Closed sessions only (bug fix, code review 2026-12-11): a run inside a session (the fallback runs until 14:00 New York)
got the running session's half bar from yfinance and stored it, and the skip rule then kept it there; with the NYSE
calendar (``trading_clock.last_closed_session``) nothing after the last closed session is stored, a symbol is read
again until it reaches that session, the ones still short of it get one second read, and ``_status.json`` says how
many stay behind (``behind_last_closed``; Jarvis reports it). Without the calendar the old rules stay.

A session missing in the middle is asked for until it comes (bug fix, code review 2026-12-24): Yahoo left 2026-12-22
without a close after 2026-12-23 had closed. The overlap forgot such a day after a week, and a symbol that reached the
last session was not read again the same night, so the daily strategies, which judge no history with one of its last
``COMPLETE_SESSIONS`` sessions missing, would have stayed silent for a month. ``with_missing_session`` counts them.

One price basis per history (bug fix, 2026-12-24): Yahoo carries a split back late, in part, twice or never, so one
answer can mix two price bases (NFE 0.33, 16.25, 0.33). Only the last week was ever compared, so a mixture in a first
or full read stayed for good, and a split carried back later than a week left a false step. Now every read is checked
(``basis_faults``): sessions on another basis are left out, the history before a step that is no return is left out,
and a step of the last sessions waits, unstored, until Yahoo settles. Nothing is corrected or filled in; what was left
out is listed in ``_basis_unknown.json``. Faults stored earlier are not touched by the update: ``price_history_repair.py``
lists them and, on the owner's yes, reads those symbols again.

The nightly update waits for Yahoo's last close (bug fix, 2026-12-30): Yahoo fills the last session's close hours after
the bell. The nightly became faster on 2026-12-28 and asked at 20:20 New York, so on 12-29 and 12-30 the whole shortlist
missed the last close and no daily strategy was judged. ``wait_for_last_close`` asks for a small sample every ten minutes,
until 23:00 New York at the latest; then the update runs as before.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache, partial
import json
import math
import os
from pathlib import Path
import shutil
import time
from typing import Any, Callable

import numpy as np
import pandas as pd

import trading_clock as tc

ROOT = Path(__file__).resolve().parent
DEFAULT_DIR = ROOT / "data" / "price_history"
DEFAULT_ROUTES = ROOT / "output" / "all_listed_universe_routes_latest.json"
BENCHMARKS = ("SPY", "QQQ", "IWM")
COLUMNS = ("Open", "High", "Low", "Close", "Adj Close", "Volume")
HISTORY_YEARS = 5
OVERLAP_DAYS = 7  # re-read the last week so late corrections replace earlier values
# The scored session and the 21 before it: what the previous close, the 20-day averages, highs and lows and the skipped
# month of ``momentum_12_1`` read. One session less hardly moves the longer averages; the 52-week high can come out
# lower. On 2026-12-21, 2 of the 1,233 shortlisted symbols missed a session in this window, 5 in the last 252.
COMPLETE_SESSIONS = 22
SPLITS = "Stock Splits"  # Yahoo's own split events: read with the prices, used by the check, never stored
UNKNOWN_FILE = "_basis_unknown.json"

# The rule of 2026-12-24, written before its effect on any lab was measured. Checked against the prices as traded
# (docs/RULES_REVIEW.md section 49).
BREAK = 3.0           # closes this far apart from one session to the next are looked at; smaller moves never are
CLEAR_GAP = 2.0       # ... when the two sessions' whole ranges are apart by this much as well
MIXED_SESSIONS = 10   # a jump undone within so many sessions is a stretch on another basis
SAME_LEVEL = 2.0      # ... when the price comes back to within this much of where it was
QUIET_VOLUME = 3.0    # a real jump trades many times the usual shares; a change of basis divides them by the split
SPLIT_DAYS = 5        # a split event so many calendar days from the jump can explain it
FAULTS = ("other_basis", "not_carried_back", "carried_back_twice")

WAIT_SAMPLE = 20      # symbols asked, spread over the list, to see whether Yahoo has the last close
WAIT_SHARE = 0.9      # ... and how many of them must have it (on 2026-12-18 a third of the list still had none)
WAIT_SECONDS = 600
WAIT_UNTIL_HOUR = 23  # New York, on the day of the session; seen filled between about 22:00 and 22:20


def company_symbols(routes_path: Path) -> list[str]:
    routes = json.loads(Path(routes_path).read_text(encoding="utf-8-sig")).get("routes") or []
    symbols = {str(r.get("ticker") or "").upper() for r in routes
               if r.get("company_fundamental_eligible") and not r.get("defer_market_scan")}
    return sorted(s for s in symbols if s) + list(BENCHMARKS)


def _path(directory: Path, symbol: str) -> Path:
    safe = "".join(ch if ch.isalnum() else "_" for ch in symbol.upper())
    return directory / f"{safe}.csv.gz"


def load(symbol: str, directory: Path = DEFAULT_DIR) -> pd.DataFrame | None:
    """The stored history of one symbol (index: session date), or None."""
    path = _path(directory, symbol)
    if not path.is_file():
        return None
    frame = pd.read_csv(path, index_col="Date", parse_dates=["Date"])
    return frame if not frame.empty else None


@lru_cache(maxsize=32)
def _sessions_to(last: date, count: int) -> tuple[date, ...]:
    """The ``count`` NYSE sessions ending with ``last``, oldest first."""
    found, day = [], last
    while len(found) < count:
        if tc.session(day) is not None:
            found.append(day)
        day -= timedelta(days=1)
    return tuple(reversed(found))


def missing_sessions(history: pd.DataFrame, expected: date) -> list[str]:
    """The sessions among the last ``COMPLETE_SESSIONS`` up to ``expected`` without a usable bar (Open, High, Low, Close
    and Volume). A listing younger than that misses nothing before its first bar. Needs the exchange calendar."""
    usable = history[[c for c in COLUMNS if c != "Adj Close" and c in history.columns]].dropna()
    stored = set(usable.index.date)
    first = min(stored, default=expected)
    return [str(day) for day in _sessions_to(expected, COMPLETE_SESSIONS) if day >= first and day not in stored]


def _last_and_missing(symbol: str, directory: Path, calendar: bool) -> tuple[date | None, list[str]]:
    """The last stored session, and the sessions missing before it (none asked without the exchange ``calendar``)."""
    frame = load(symbol, directory)
    if frame is None:
        return None, []
    last = frame.index.max().date()
    return last, missing_sessions(frame, last) if calendar else []


def _read_from(last: date, missing: list[str]) -> date:
    """The day a stored history is read again from: the overlap, or the first session it misses if that is older."""
    return min([last - timedelta(days=OVERLAP_DAYS), *(date.fromisoformat(day) for day in missing[:1])])


def _yahoo_symbol(symbol: str) -> str:
    return symbol.replace(".", "-").replace("/", "-")


def _download(symbols: list[str], start: date) -> dict[str, pd.DataFrame]:
    import yfinance as yf

    tickers = {_yahoo_symbol(s): s for s in symbols}
    raw = yf.download(list(tickers), start=start.isoformat(), interval="1d", auto_adjust=False, actions=True,
                      group_by="ticker", progress=False, threads=True, timeout=60)
    out: dict[str, pd.DataFrame] = {}
    if raw is None or raw.empty:
        return out
    for yahoo, symbol in tickers.items():
        try:
            frame = raw[yahoo] if isinstance(raw.columns, pd.MultiIndex) else raw
        except KeyError:
            continue
        frame = frame[[c for c in (*COLUMNS, SPLITS) if c in frame.columns]].dropna(how="all")
        if "Close" in frame.columns:
            # a session Yahoo answers without its close (2026-11-02: 1 in 5 symbols, SPY among them) is not stored:
            # unknown stays unknown, and the next night's overlap asks for it again
            priced = frame["Close"].notna()
            if SPLITS in frame.columns:  # a split on such a day (ENLV 2026-10-27) belongs to the next session kept
                for day, factor in frame.loc[~priced & (frame[SPLITS] > 0), SPLITS].items():
                    later = frame.index[priced & (frame.index > day)]
                    if len(later):
                        frame.loc[later[0], SPLITS] = factor
            frame = frame[priced]
        if not frame.empty:
            frame.index = pd.to_datetime(frame.index).tz_localize(None).normalize()
            frame.index.name = "Date"
            out[symbol] = frame
    return out


def _consistent(old: pd.DataFrame | None, new: pd.DataFrame) -> bool:
    """False when the overlapping days disagree by more than 2% (a split or a re-based series): refetch everything."""
    if old is None:
        return True
    shared = old.index.intersection(new.index)
    if len(shared) == 0:
        return True
    a, b = old.loc[shared, "Close"].astype(float), new.loc[shared, "Close"].astype(float)
    return bool(((a - b).abs() / b.abs()).max() <= 0.02)


def _breaks(frame: pd.DataFrame) -> list[tuple[int, float]]:
    """(position, close over the close before) of every session that starts with a clear jump."""
    close = frame["Close"].to_numpy(float)
    high = frame["High"].fillna(frame["Close"]).to_numpy(float)
    low = frame["Low"].fillna(frame["Close"]).to_numpy(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = close[1:] / close[:-1]
        up = (ratio >= BREAK) & (low[1:] >= CLEAR_GAP * high[:-1])
        down = (ratio <= 1 / BREAK) & (low[:-1] >= CLEAR_GAP * high[1:])
    priced = (close[1:] > 0) & (close[:-1] > 0)  # a close of zero is no price
    return [(int(i) + 1, float(ratio[i])) for i in np.flatnonzero((up | down) & priced)]


def _split_verdict(ratio: float, near: list[tuple[Any, float]]) -> tuple[str, Any] | None:
    """(kind, day of the split) when a split near the jump explains it: the jump is nearer to the whole split than to
    no split at all. None otherwise."""
    for day, factor in near:
        for kind, expected in (("not_carried_back", 1 / factor), ("carried_back_twice", factor)):
            if abs(math.log(ratio / expected)) < abs(math.log(expected)) / 2:
                return kind, day
    return None


def basis_faults(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """Every clear jump of the closes, oldest first, with what it is: ``other_basis`` (sessions ``start``..``end`` are
    priced on another split basis and the price then comes back), ``not_carried_back`` / ``carried_back_twice`` (a
    split: everything before ``start`` is on another basis), ``move`` (a real one) or ``unclear``. Only the first three
    (``FAULTS``) are faults. Split events are used when the frame has them (a fresh read); a stored file has none."""
    known = SPLITS in frame.columns
    events = [(day, float(v)) for day, v in frame[SPLITS].items() if v and v > 0 and v != 1] if known else []
    near = pd.Timedelta(days=SPLIT_DAYS)

    def split_says(kept: pd.DataFrame, i: int, ratio: float) -> tuple[str, Any] | None:
        return _split_verdict(ratio, [e for e in events if kept.index[i - 1] - near <= e[0] <= kept.index[i] + near])

    def split_then_fall(kept: pd.DataFrame, i: int, first: float, second: float) -> bool:
        """PARA 2026-10: a split on the day of the jump, then a real fall a week later. Only a fall, and only that day: a
        split days away does not explain the jump (code review 2026-12-24)."""
        return (second < 1 and any(kept.index[i - 1] < e[0] <= kept.index[i] for e in events)
                and split_says(kept, i, first) is not None)

    faults: list[dict[str, Any]] = []
    kept = frame
    while True:
        breaks = _breaks(kept)
        mixed: list[int] = []
        k = 0
        while k + 1 < len(breaks):
            (i, first), (j, second) = breaks[k], breaks[k + 1]
            if (j - i <= MIXED_SESSIONS and (first > 1) != (second > 1)
                    and 1 / SAME_LEVEL <= first * second <= SAME_LEVEL
                    and not split_then_fall(kept, i, first, second)):
                faults.append({"kind": "other_basis", "start": kept.index[i].date(), "end": kept.index[j - 1].date(),
                               "factor": first})
                mixed.extend(range(i, j))
                k += 2
            else:
                k += 1
        if not mixed:
            break
        kept = kept.drop(kept.index[mixed])
    volume = kept["Volume"].to_numpy(float) if "Volume" in kept.columns else np.full(len(kept), np.nan)
    for i, ratio in breaks:
        before = volume[max(0, i - 5):i]
        before = before[~np.isnan(before)]
        usual = float(np.median(before)) if len(before) else 0.0
        said = split_says(kept, i, ratio)
        kind = None if said is None else said[0]
        if said is not None:
            events = [e for e in events if e[0] != said[1]]  # one split explains one jump
        if kind is None and ratio > 1:
            kind = "unclear" if usual <= 0 or np.isnan(volume[i]) else "not_carried_back" if volume[i] <= QUIET_VOLUME * usual else "move"
        elif kind is None:
            kind = "move" if known else "unclear"  # a fall trades many shares either way: only the split tells
        faults.append({"kind": kind, "start": kept.index[i].date(), "end": kept.index[i].date(), "factor": ratio})
    return sorted(faults, key=lambda f: f["start"])


def one_basis(frame: pd.DataFrame, faults: list[dict[str, Any]]) -> pd.DataFrame:
    """The sessions known to share the newest price basis: the rest are left out, never converted."""
    days = frame.index.date
    keep = np.ones(len(frame), dtype=bool)
    for fault in faults:
        if fault["kind"] == "other_basis":
            keep &= (days < fault["start"]) | (days > fault["end"])
        elif fault["kind"] in FAULTS:
            keep &= days >= fault["start"]
    return frame[keep]


def _settle(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any] | None, bool]:
    """(what may be stored, what was left out or None, whether the newest sessions wait). A step younger than
    ``MIXED_SESSIONS`` may still be undone or carried back: the history stops before it until then."""
    waiting = False
    while True:
        faults = [f for f in basis_faults(frame) if f["kind"] in FAULTS]
        steps = [f["start"] for f in faults if f["kind"] != "other_basis"]
        if not steps or int((frame.index.date >= steps[-1]).sum()) > MIXED_SESSIONS:
            break
        waiting = True
        frame = frame[frame.index.date < steps[-1]]
    if not faults:
        return frame, None, waiting
    kept = one_basis(frame, faults)
    days = [str(d) for f in faults if f["kind"] == "other_basis"
            for d in frame.index.date[(frame.index.date >= f["start"]) & (frame.index.date <= f["end"])]]
    before = str(steps[-1]) if steps else None
    return kept, {"sessions": [d for d in days if before is None or d >= before], "before": before,
                  "left_out": len(frame) - len(kept), "kinds": sorted({f["kind"] for f in faults})}, waiting


def _put(partial: Path, path: Path) -> None:
    """``partial`` takes the place of ``path``, whole."""
    for _ in range(3):
        try:
            os.replace(partial, path)
            return
        except PermissionError:  # Windows replaces no file another program is reading
            time.sleep(0.2)
    shutil.copyfile(partial, path)  # writing into it is possible, as the store always did
    partial.unlink()


def _write(frame: pd.DataFrame, symbol: str, directory: Path) -> None:
    frame = frame[[c for c in COLUMNS if c in frame.columns]]
    frame.index.name = "Date"
    path = _path(directory, symbol)
    partial = path.with_suffix(".tmp")
    frame.to_csv(partial, compression="gzip")
    _put(partial, path)


def _record_unknown(directory: Path, changes: dict[str, dict[str, Any] | None]) -> None:
    """What the store left out, per file name (``BRK_B``); a history read again in full without a fault comes off."""
    path = directory / UNKNOWN_FILE
    record = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    stamp = datetime.now(timezone.utc).isoformat()
    for symbol, left_out in ((_path(directory, s).name[:-7], r) for s, r in changes.items()):
        record.pop(symbol, None)
        if left_out:
            record[symbol] = {**left_out, "recorded_at": stamp}
    partial = path.with_suffix(".tmp")  # half a file would stop every later update
    partial.write_text(json.dumps(dict(sorted(record.items())), indent=1), encoding="utf-8")
    _put(partial, path)


def _merge(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    if old is None:
        return new.sort_index()
    combined = pd.concat([old[~old.index.isin(new.index)], new])
    return combined.sort_index()


def update(symbols: list[str], directory: Path = DEFAULT_DIR, *, batch: int = 40, pause: float = 1.5,
           today: date | None = None, download: Callable[[list[str], date], dict[str, pd.DataFrame]] = _download,
           progress: Callable[[str], None] = print, now: datetime | None = None, retry: bool = True) -> dict[str, Any]:
    """Download what is missing: five years for new symbols, the last days for stored ones. ``now`` is the moment of
    the update (default: the clock; ``today`` alone means the end of that day in New York)."""
    if now is None:
        now = (datetime(today.year, today.month, today.day, 23, 59, tzinfo=tc.EASTERN) if today is not None
               else datetime.now(timezone.utc))
    today = today or date.today()
    closed = tc.last_closed_session(now)  # None without the exchange calendar: the old rules
    directory.mkdir(parents=True, exist_ok=True)
    last_seen: dict[str, date | None] = {}
    full_start = today - timedelta(days=365 * HISTORY_YEARS + 2)
    left_out: dict[str, dict[str, Any] | None] = {}
    waiting: set[str] = set()
    missing: dict[str, list[str]] = {}
    groups: dict[date, list[str]] = {}
    for symbol in symbols:
        last, missing[symbol] = _last_and_missing(symbol, directory, closed is not None)
        last_seen[symbol] = last
        start = full_start if last is None else _read_from(last, missing[symbol])
        if last is not None and not missing[symbol] and (last >= closed if closed is not None else last >= today - timedelta(days=1)):
            continue
        groups.setdefault(start, []).append(symbol)
    counts = {"symbols": len(symbols), "updated": 0, "no_answer": 0, "batches": 0}
    absent: list[str] = []
    started = time.perf_counter()

    def closed_only(frame: pd.DataFrame | None) -> pd.DataFrame | None:
        if frame is None or closed is None:
            return frame
        frame = frame[frame.index.date <= closed]  # a session still running is never stored
        return frame if not frame.empty else None

    def read(start: date, members: list[str]) -> None:
        for offset in range(0, len(members), batch):
            chunk = members[offset:offset + batch]
            try:
                frames = download(chunk, start)
            except Exception as exc:  # noqa: BLE001 - one failed batch must not stop the rest
                progress(f"[BATCH FAILED] {chunk[0]}..{chunk[-1]}: {type(exc).__name__}")
                frames = {}
            counts["batches"] += 1
            for symbol in chunk:
                frame = closed_only(frames.get(symbol))
                if frame is None:
                    counts["no_answer"] += 1
                    absent.append(symbol)
                    continue
                stored = load(symbol, directory)
                full = stored is None
                merged = _merge(stored, frame)
                rebased = not _consistent(stored, frame)
                if not full and (rebased or any(f["kind"] in FAULTS and f["end"] >= frame.index.min().date()
                                                for f in basis_faults(merged))):
                    try:
                        refetched = closed_only(download([symbol], full_start).get(symbol))
                    except Exception as exc:  # noqa: BLE001 - one failed read must not stop the rest
                        progress(f"[FULL READ FAILED] {symbol}: {type(exc).__name__}")
                        refetched = None
                    name = "refetched_after_split" if rebased else "refetched_mixed_basis"
                    counts[name] = counts.get(name, 0) + 1
                    if refetched is None:  # the stored history stays as it is and is asked for again the next night
                        counts["no_answer"] += 1
                        absent.append(symbol)
                        continue
                    merged, full = refetched.sort_index(), True
                if full:
                    merged, left_out[symbol], waits = _settle(merged)
                    (waiting.add if waits else waiting.discard)(symbol)
                    if merged.empty:
                        counts["no_answer"] += 1
                        absent.append(symbol)
                        continue
                _write(merged, symbol, directory)
                last_seen[symbol] = merged.index.max().date()
                missing[symbol] = [] if closed is None else missing_sessions(merged, last_seen[symbol])
                counts["updated"] += 1
            progress(f"[BATCH {counts['batches']}] {counts['updated']} updated, {counts['no_answer']} without answer")
            time.sleep(pause)

    for start, members in sorted(groups.items()):
        read(start, members)

    def behind() -> list[str]:
        return [] if closed is None else [s for s in symbols if (last_seen.get(s) or date.min) < closed]

    late = behind()
    again = [s for s in late if s not in waiting]  # a second read the same night does not settle a split
    if retry and again:  # one second read, for the symbols still short of the last closed session only
        counts["retried"] = len(again)
        absent.clear()
        counts["no_answer"] = 0
        retry_groups: dict[date, list[str]] = {}
        for symbol in again:
            last = last_seen.get(symbol)
            start = full_start if last is None else _read_from(last, missing[symbol])
            retry_groups.setdefault(start, []).append(symbol)
        for start, members in sorted(retry_groups.items()):
            read(start, members)
        late = behind()
    # up to the last closed session, but with a session missing before it: the strategies judge none of these either
    short = set(late)
    gaps = [missing[s] for s in symbols if missing.get(s) and s not in short]
    _record_unknown(directory, left_out)
    cut = [r for r in left_out.values() if r]
    basis = {"symbols": sorted(s for s, r in left_out.items() if r), "waiting": sorted(waiting),
             "sessions_unknown": sum(r["left_out"] for r in cut), "histories_cut": sum(r["before"] is not None for r in cut)}
    status = {"schema": "ecosystem.price_history_store.v1", "updated_at": datetime.now(timezone.utc).isoformat(),
              "counts": counts, "seconds": round(time.perf_counter() - started, 1), "no_answer": absent[:500],
              "last_closed_session": None if closed is None else str(closed),
              "behind_last_closed": None if closed is None else len(late), "behind": late[:500], "basis": basis,
              "with_missing_session": None if closed is None else len(gaps),
              "missing_sessions": dict(Counter(day for days in gaps for day in days).most_common(5))}
    (directory / "_status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
    return status


def wait_for_last_close(symbols: list[str], directory: Path = DEFAULT_DIR, *,
                        download: Callable[[list[str], date], dict[str, pd.DataFrame]] = _download,
                        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                        sleep: Callable[[float], None] = time.sleep,
                        progress: Callable[[str], None] = partial(print, flush=True)) -> dict[str, Any]:
    """Wait until Yahoo has the last session's close for a sample of ``symbols``; those that have it stored count as
    ready. Stores nothing: after ``not_ready`` (waited to the limit) or ``past_limit`` (too late to wait, not asked) the
    update runs and counts what is missing as it always did."""
    began = clock()
    closed = tc.last_closed_session(began)
    step = max(1, math.ceil(len(symbols) / WAIT_SAMPLE))
    sample = symbols[::step] if closed is not None else []
    asked = [s for s in sample if (stored := load(s, directory)) is None or stored.index.max().date() < closed]
    enough = WAIT_SHARE * len(sample)
    have = len(sample) - len(asked)
    if have >= enough:
        return {"result": "not_needed", "waited_minutes": 0}
    limit = datetime(closed.year, closed.month, closed.day, WAIT_UNTIL_HOUR, tzinfo=tc.EASTERN)
    result = "not_ready" if began < limit else "past_limit"
    while clock() < limit:
        try:
            frames = download(asked, closed - timedelta(days=OVERLAP_DAYS))
        except Exception as exc:  # noqa: BLE001 - a failed read is no answer: ask again
            progress(f"[WAIT] read failed: {type(exc).__name__}")
            frames = {}
        ready = have + sum(any(day == closed for day in frame.index.date) for frame in frames.values())
        progress(f"[WAIT] {ready} of {len(sample)} symbols have the close of {closed}")
        if ready >= enough:
            result = "ready"
            break
        sleep(max(0.0, min(WAIT_SECONDS, (limit - clock()).total_seconds())))
    return {"result": result, "waited_minutes": round((clock() - began).total_seconds() / 60)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--routes", type=Path, default=DEFAULT_ROUTES)
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--limit", type=int, default=0, help="only the first N symbols (testing)")
    parser.add_argument("--batch", type=int, default=40)
    parser.add_argument("--shortlist", type=Path, help="only the symbols of this Babis shortlist (nightly update)")
    args = parser.parse_args(argv)
    if args.shortlist:
        rows = json.loads(args.shortlist.read_text(encoding="utf-8-sig")).get("shortlist") or []
        symbols = sorted({str(r.get("ticker") or "").upper() for r in rows} - {""}) + list(BENCHMARKS)
    else:
        symbols = company_symbols(args.routes)
    if args.limit > 0:
        symbols = symbols[:args.limit] + [s for s in BENCHMARKS if s not in symbols[:args.limit]]
    waited = wait_for_last_close(symbols, args.dir) if args.shortlist else None  # the nightly, before the traders
    status = update(symbols, args.dir, batch=args.batch)
    print(json.dumps({"counts": status["counts"], "seconds": status["seconds"],
                      **({"waited_for_close": waited} if waited else {})}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
