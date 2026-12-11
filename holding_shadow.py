"""Shadow multi-day holds: what each ledger record would have done held for a week, a month or a quarter.

Owner's decision 2026-10-16 (ADR-001, evidence for step 3). The exit lab found the edge in the holding period,
not in the exit rule, while every paper position is closed the same day. This keeps the live evidence for longer
holds without any order: for every record of the paper-learning ledger (trades, the decisions that did not trade
and the shadow candidates), each holding class is replayed on the daily bars of the price store:

* entry at the open of the record's session (orders go in at 09:35 New York), in the record's direction;
* ``fixed``: out at the close of the class's last session (day 1, week 5, month 20, quarter 60 sessions,
  the entry session included) - the exit lab's best rule;
* ``atr_bracket``: the record's own stop / take-profit (its trade plan, or the launcher's 3% / 6%), checked on
  each session's range; a session opening beyond the stop exits at the open; stop and target touched in the same
  session count as the stop; otherwise out at the class's last close - today's rule, held longer.
* ``thesis`` (week, month, quarter): held while the reason it was opened holds, judged on its own clock against the
  traders' nightly boards of the archived runs, with a stop that widens with time (``thesis_exit.py``).
* ``sma5`` (week; owner 2026-12-10, docs/RSI2_MEAN_REVERSION_REVIEW_2026-12.md): the Connors exit - out at the first
  close beyond the 5-day average in the position's favour, at most ``SMA5_MAX_SESSIONS`` sessions, no stop. The exit
  that gave the mean-reversion strategies their edge over five years; measured for every record.

A class whose last session is not stored yet stays pending (unknown) and is filled on a later run. SPY over the
same window gives the excess. Research only: nothing reads this to decide; it is shown in the learning reports.

Beta-adjusted excess (owner 2026-12-10, docs/HIGH_52W_BREAKOUT_REVIEW_2026-12.md section 5B): the excess over SPY
alone lets a calm stock "beat" a falling SPY with no edge (high_52w_breakout candidates: +3.0 a month against SPY,
+1.0 beta-adjusted, mean beta 0.45, SPY -3.8 over the windows). Every hold also stores the stock's beta to SPY over
the ``BETA_SESSIONS`` sessions before the entry (at least ``BETA_MIN`` daily returns, else unknown) and
``beta_excess_pct`` = result minus beta x SPY's move (a short: result plus beta x SPY's move). Unknown beta, unknown
beta-adjusted excess - never a beta of 1 or 0. Rows stored before this existed are completed on the next run; their
excess is never rewritten.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
import pandas as pd

CLASSES = {"day": 1, "week": 5, "month": 20, "quarter": 60}
RULES = ("fixed", "atr_bracket")
THESIS_CLASSES = ("week", "month", "quarter")
DEFAULT_STOP, DEFAULT_TAKE = 0.03, 0.06
SMA5_MAX_SESSIONS = 10  # the Connors exit's cap (owner 2026-12-10, rsi2 review)
BETA_SESSIONS, BETA_MIN = 252, 120

Frames = Callable[[str], "pd.DataFrame | None"]


def store_frames(directory: Path) -> Frames:
    import price_history_store as phs

    cache: dict[str, Any] = {}

    def frames(ticker: str) -> pd.DataFrame | None:
        if ticker not in cache:
            frame = phs.load(ticker, directory)
            cache[ticker] = None if frame is None else frame[["Open", "High", "Low", "Close"]].dropna()
        return cache[ticker]
    return frames


def hold(frame: pd.DataFrame, session: date, sessions: int, direction: str, rule: str,
         stop: float, take: float) -> dict[str, Any] | None:
    """One hold entered at the open of ``session``; None while its last session is not stored (or no entry bar)."""
    dates = frame.index.date
    start = int((dates < session).sum())
    if start >= len(frame) or dates[start] != session:
        return None
    end = start + sessions - 1
    if end >= len(frame):
        return None
    o, h, low, c = (frame[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    entry, long = o[start], direction == "long"
    if not entry > 0:
        return None
    exit_index, exit_price = end, c[end]
    if rule == "atr_bracket":
        stop_level = entry * (1 - stop) if long else entry * (1 + stop)
        target = entry * (1 + take) if long else entry * (1 - take)
        for j in range(start, end + 1):
            if j > start and ((o[j] <= stop_level) if long else (o[j] >= stop_level)):
                exit_index, exit_price = j, o[j]
                break
            if (low[j] <= stop_level) if long else (h[j] >= stop_level):
                exit_index, exit_price = j, stop_level
                break
            if (h[j] >= target) if long else (low[j] <= target):
                exit_index, exit_price = j, target
                break
    result = (1.0 if long else -1.0) * (exit_price / entry - 1) * 100
    return {"entry_price": round(float(entry), 4), "exit_date": str(dates[exit_index]),
            "exit_price": round(float(exit_price), 4), "sessions_held": exit_index - start + 1,
            "result_pct": round(float(result), 3)}


def hold_sma5(frame: pd.DataFrame, session: date, direction: str) -> dict[str, Any] | None:
    """The Connors exit: entered at the open of ``session``, out at the first close (the entry session's included)
    beyond the 5-day average of the closes up to that day in the position's favour, else at the close of the
    ``SMA5_MAX_SESSIONS``-th session. A day with fewer than 5 stored closes has no known average: no exit that day.
    None while neither the exit nor the cap is stored (or without the entry bar)."""
    dates = frame.index.date
    start = int((dates < session).sum())
    if start >= len(frame) or dates[start] != session:
        return None
    o, c = frame["Open"].to_numpy(float), frame["Close"].to_numpy(float)
    entry, long = o[start], direction == "long"
    if not entry > 0:
        return None
    cap = start + SMA5_MAX_SESSIONS - 1
    exit_index = None
    for j in range(start, min(cap, len(frame) - 1) + 1):
        if j >= 4:
            average = c[j - 4:j + 1].mean()
            if (c[j] > average) if long else (c[j] < average):
                exit_index = j
                break
    if exit_index is None:
        if cap >= len(frame):
            return None  # neither the exit nor the cap is stored yet: pending
        exit_index = cap
    exit_price = c[exit_index]
    result = (1.0 if long else -1.0) * (exit_price / entry - 1) * 100
    return {"entry_price": round(float(entry), 4), "exit_date": str(dates[exit_index]),
            "exit_price": round(float(exit_price), 4), "sessions_held": exit_index - start + 1,
            "result_pct": round(float(result), 3)}


def _returns(frame: pd.DataFrame, cache: dict[int, tuple[np.ndarray, np.ndarray]] | None
             ) -> tuple[np.ndarray, np.ndarray]:
    """(session days as datetime64[D], daily close-to-close returns) of one frame, computed once per frame."""
    key = id(frame)
    if cache is not None and key in cache:
        return cache[key]
    close = frame["Close"].astype(float)
    days = np.array(frame.index.date, dtype="datetime64[D]")
    out = (days, close.pct_change(fill_method=None).to_numpy(dtype=float))
    if cache is not None:
        cache[key] = out
    return out


def beta(frame: pd.DataFrame | None, spy: pd.DataFrame | None, session: date,
         cache: dict[int, tuple[np.ndarray, np.ndarray]] | None = None) -> float | None:
    """The stock's beta to SPY from the daily close-to-close returns of the ``BETA_SESSIONS`` sessions before
    ``session`` (the entry session itself excluded); None with fewer than ``BETA_MIN`` common returns. ``cache``:
    the returns of each frame kept between calls (``fill`` computes many betas on the same frames)."""
    if frame is None or spy is None:
        return None
    stock_days, stock = _returns(frame, cache)
    spy_days, market = _returns(spy, cache)
    end = int(np.searchsorted(stock_days, np.datetime64(session, "D")))
    start = max(0, end - 2 * BETA_SESSIONS)  # room for days SPY lacks; trimmed to BETA_SESSIONS below
    _, a, b = np.intersect1d(stock_days[start:end], spy_days, assume_unique=True, return_indices=True)
    x, y = stock[start:end][a], market[b]
    keep = np.isfinite(x) & np.isfinite(y)
    x, y = x[keep][-BETA_SESSIONS:], y[keep][-BETA_SESSIONS:]
    if len(x) < BETA_MIN:
        return None
    variance = float(np.var(y, ddof=1))
    if not variance > 0:
        return None
    return round(float(np.cov(x, y, ddof=1)[0, 1]) / variance, 4)


def beta_excess(result: float, bench: float, direction: str, b: float | None) -> float | None:
    if b is None:
        return None
    return round(result - b * bench if direction == "long" else result + b * bench, 3)


def _spy(frame: pd.DataFrame | None, entry_date: str, exit_date: str) -> float | None:
    if frame is None:
        return None
    dates = frame.index.date
    first = frame[dates == date.fromisoformat(entry_date)]
    last = frame[dates == date.fromisoformat(exit_date)]
    if first.empty or last.empty:
        return None
    return round(float((last["Close"].iloc[0] / first["Open"].iloc[0] - 1) * 100), 3)


def ensure_table(conn: Any) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS paper_holding_shadows (record_id TEXT NOT NULL, holding_class TEXT NOT NULL,"
                 " rule TEXT NOT NULL, entry_date TEXT NOT NULL, exit_date TEXT NOT NULL, sessions_held INTEGER NOT NULL,"
                 " result_pct REAL NOT NULL, spy_pct REAL NOT NULL, excess_pct REAL NOT NULL, computed_at TEXT NOT NULL,"
                 " beta REAL, beta_excess_pct REAL, PRIMARY KEY (record_id, holding_class, rule))")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(paper_holding_shadows)").fetchall()}
    for column in ("beta", "beta_excess_pct"):  # a table stored before the beta measure (owner 2026-12-10)
        if column not in columns:
            conn.execute(f"ALTER TABLE paper_holding_shadows ADD COLUMN {column} REAL")


def _cells() -> list[tuple[str, str]]:
    return ([(c, r) for c in CLASSES for r in RULES] + [(c, r) for c in THESIS_CLASSES for r in ("thesis", "thesis_shock")]
            + [("week", "sma5")])


def _thesis(frame: pd.DataFrame, session: date, cls: str, record: dict[str, Any],
            boards: list[tuple[date, Any]], rule: str = "thesis", shocks: dict[date, str] | None = None
            ) -> dict[str, Any] | None:
    import thesis_exit as te

    dates = frame.index.date
    start = int((dates < session).sum())
    if start >= len(frame) or dates[start] != session:
        return None
    nights = te.nightly_sessions(boards, dates)
    rows = ((nights.get(start) or {}).get(record.get("agent")) or {}).get(record["ticker"]) or []
    own = next((r for r in rows if r.get("playbook_name") == record.get("playbook")), {})
    opening = {"agent": record.get("agent"), "ticker": record["ticker"], "playbook": record.get("playbook"),
               "direction": record["direction"], "giannis_score": own.get("giannis_score"),
               "atr_14_pct": own.get("atr_14_pct")}
    out = te.replay(frame, start, cls, rule, opening, nights, shocks)
    if out is None:
        return None
    return {"exit_date": str(dates[out["exit_index"]]), "sessions_held": out["sessions_held"],
            "result_pct": out["result_pct"]}


def fill(conn: Any, records: list[dict[str, Any]], frames: Frames, runs_dir: Path | None = None) -> int:
    """Every (record, class, rule) whose window is complete in the price store, once. ``runs_dir``: the archived
    runs whose nightly trader boards judge the thesis rule (loaded only when a thesis cell is due; none: no
    thesis exit, only its widening stop)."""
    boards: list[tuple[date, Any]] | None = None
    shocks: dict[date, str] | None = None
    ensure_table(conn)
    known = {(r[0], r[1], r[2]) for r in
             conn.execute("SELECT record_id, holding_class, rule FROM paper_holding_shadows").fetchall()}
    spy = frames("SPY")
    no_beta = {r[0] for r in conn.execute("SELECT DISTINCT record_id FROM paper_holding_shadows WHERE beta IS NULL")}
    stamp, added, returns = datetime.now(timezone.utc).isoformat(), 0, {}
    for record in records:
        if record.get("direction") not in ("long", "short"):
            continue
        missing = [(c, r) for c, r in _cells() if (record["record_id"], c, r) not in known]
        if not missing and record["record_id"] not in no_beta:
            continue
        frame = frames(record["ticker"])
        if frame is None:
            continue
        session = date.fromisoformat(record["session_date"])
        b = beta(frame, spy, session, returns)
        if record["record_id"] in no_beta and b is not None:
            # rows stored before the beta measure: completed, their excess never rewritten
            conn.execute("UPDATE paper_holding_shadows SET beta = ?, beta_excess_pct = ROUND(CASE WHEN ? = 'long'"
                         " THEN result_pct - ? * spy_pct ELSE result_pct + ? * spy_pct END, 3)"
                         " WHERE record_id = ? AND beta IS NULL", (b, record["direction"], b, b, record["record_id"]))
        stop = record.get("stop_loss_pct") or DEFAULT_STOP
        take = record.get("take_profit_pct") or DEFAULT_TAKE
        for cls, rule in missing:
            if rule in ("thesis", "thesis_shock"):
                if boards is None:
                    import thesis_exit as te

                    first = min(date.fromisoformat(r["session_date"]) for r in records)
                    boards = te.load_boards(runs_dir, since=first - timedelta(days=7)) if runs_dir else []
                if shocks is None:
                    import thesis_exit as te

                    shocks = te.market_shocks(frames("SPY"))
                out = _thesis(frame, session, cls, record, boards, rule, shocks)
            elif rule == "sma5":
                out = hold_sma5(frame, session, record["direction"])
            else:
                out = hold(frame, session, CLASSES[cls], record["direction"], rule, stop, take)
            if out is None:
                continue  # not stored yet: unknown, filled on a later run
            bench = _spy(spy, record["session_date"], out["exit_date"])
            if bench is None:
                continue
            excess = out["result_pct"] - bench if record["direction"] == "long" else out["result_pct"] + bench
            conn.execute("INSERT INTO paper_holding_shadows (record_id, holding_class, rule, entry_date, exit_date,"
                         " sessions_held, result_pct, spy_pct, excess_pct, computed_at, beta, beta_excess_pct)"
                         " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (record["record_id"], cls, rule, record["session_date"], out["exit_date"], out["sessions_held"],
                          out["result_pct"], bench, round(excess, 3), stamp, b,
                          beta_excess(out["result_pct"], bench, record["direction"], b)))
            added += 1
    conn.commit()
    return added


def attach(conn: Any, records: list[dict[str, Any]]) -> None:
    """``record['holds'][class][rule]`` = {result_pct, excess_pct, beta, beta_excess_pct, sessions_held}; absent while
    pending (beta and beta_excess_pct None while unknown)."""
    ensure_table(conn)
    table: dict[str, dict[str, dict[str, Any]]] = {}
    for rid, cls, rule, result, excess, held, b, b_excess in conn.execute(
            "SELECT record_id, holding_class, rule, result_pct, excess_pct, sessions_held, beta, beta_excess_pct"
            " FROM paper_holding_shadows"):
        table.setdefault(rid, {}).setdefault(cls, {})[rule] = {"result_pct": result, "excess_pct": excess,
                                                               "sessions_held": held, "beta": b,
                                                               "beta_excess_pct": b_excess}
    for record in records:
        record["holds"] = table.get(record["record_id"], {})


class Cell:
    """Counts of one group: records, wins, sessions, and [wins, records] per ISO week."""
    __slots__ = ("n", "wins", "days", "by_week")

    def __init__(self) -> None:
        self.n, self.wins, self.days, self.by_week = 0, 0, set(), {}

    def add(self, won: bool, day: str, week: tuple[int, int]) -> None:
        self.n += 1
        self.wins += won
        self.days.add(day)
        counts = self.by_week.setdefault(week, [0, 0])
        counts[0] += won
        counts[1] += 1


class CategoryTally:
    """Every tag value against the rest, counted in one pass over (record, won): the category tests used to scan all
    records again for every value, and ``paper_learning.shadow_follow`` repeats them for every day lessons entered
    shadow (code review 2026-12-07). ``text``: values compared as text; ``only``: count just this (tag, value)."""
    MIN_WEEK = 5  # records on each side for a week to be compared

    def __init__(self, items: Iterable[tuple[dict[str, Any], bool]], *, text: bool = False,
                 only: tuple[str, str] | None = None) -> None:
        self.total, self.values = Cell(), {}
        if only:
            self.values[only[0]] = {only[1]: Cell()}
        weeks: dict[str, tuple[int, int]] = {}
        for record, won in items:
            day = record["session_date"]
            if day not in weeks:
                weeks[day] = tuple(date.fromisoformat(day).isocalendar()[:2])
            self.total.add(won, day, weeks[day])
            categories = record.get("categories") or {}
            if only:
                if str(categories.get(only[0])) == only[1]:
                    self.values[only[0]][only[1]].add(won, day, weeks[day])
                continue
            for tag, value in categories.items():
                cells = self.values.setdefault(tag, {})
                value = str(value) if text else value
                if value not in cells:
                    cells[value] = Cell()
                cells[value].add(won, day, weeks[day])

    def weeks(self, cell: Cell) -> list[tuple[int, int, int, int]]:
        """(wins, records, rest wins, rest records) of the weeks with at least ``MIN_WEEK`` records on both sides."""
        out = []
        for week, (wins, n) in cell.by_week.items():
            all_wins, all_n = self.total.by_week[week]
            if n >= self.MIN_WEEK and all_n - n >= self.MIN_WEEK:
                out.append((wins, n, all_wins - wins, all_n - n))
        return out


def category_findings(records: list[dict[str, Any]], *, min_records: int, min_days: int, fdr_q: float = 0.10,
                      min_weeks: int = 2) -> dict[str, Any]:
    """Where a longer hold beats closing the same day (owner 2026-10-17: the holding class by fundamentals, macro
    and micro environment). For every category tag and value (Giannis tier, Piotroski, results trend, market state,
    sector, volatility ...) and every longer class (fixed hold): how often the longer hold beat the same-day hold
    on the same records, against the rest. Two-proportion test, Benjamini-Hochberg q <= ``fdr_q`` over all tests,
    the same direction in at least ``min_weeks`` weeks; "unknown" is never a category to act on."""
    import math

    def longer_won(record: dict[str, Any], cls: str, field: str = "excess_pct") -> bool | None:
        holds = record.get("holds") or {}
        day, longer = (holds.get("day") or {}).get("fixed"), (holds.get(cls) or {}).get("fixed")
        if not day or not longer or day.get(field) is None or longer.get(field) is None:
            return None
        return longer[field] > day[field]

    def beta_effect(tally: CategoryTally, tag: str, value: str) -> float | None:
        """The same comparison beta-adjusted (owner 2026-12-10); None when either side is too small to tell."""
        cell = (tally.values.get(tag) or {}).get(value)
        if cell is None:
            return None
        n1, n2 = cell.n, tally.total.n - cell.n
        if n1 < min_records or n2 < min_records:
            return None
        return round((cell.wins / n1 - (tally.total.wins - cell.wins) / n2) * 100, 1)

    tests = []
    for cls in ("week", "month", "quarter"):
        tally = CategoryTally(((r, w) for r in records if (w := longer_won(r, cls)) is not None), text=True)
        beta_tally = CategoryTally(((r, w) for r in records if (w := longer_won(r, cls, "beta_excess_pct")) is not None),
                                   text=True)
        for tag in sorted(tally.values):
            for value in sorted(set(tally.values[tag]) - {"unknown", "None"}):
                cell = tally.values[tag][value]
                n1, n2 = cell.n, tally.total.n - cell.n
                if n1 < min_records or n2 < min_records or len(cell.days) < min_days:
                    continue
                w1, w2 = cell.wins, tally.total.wins - cell.wins
                p1, p2 = w1 / n1, w2 / n2
                pooled = (w1 + w2) / (n1 + n2)
                se = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2)) or 1e-9
                same = sum(1 for wa, na, wb, nb in tally.weeks(cell) if (wa / na - wb / nb) * (p1 - p2) > 0)
                tests.append({"class": cls, "tag": tag, "value": value, "records": n1,
                              "longer_won_pct": round(p1 * 100, 1), "rest_longer_won_pct": round(p2 * 100, 1),
                              "effect_pct_points": round((p1 - p2) * 100, 1), "weeks_same_direction": same,
                              "beta_effect_pct_points": beta_effect(beta_tally, tag, value),
                              "p_value": math.erfc(abs(p1 - p2) / se / math.sqrt(2))})
    tests.sort(key=lambda t: t["p_value"])
    running = 1.0
    for i in range(len(tests) - 1, -1, -1):
        running = min(running, tests[i]["p_value"] * len(tests) / (i + 1))
        tests[i]["q_value"] = round(running, 4)
        tests[i]["p_value"] = round(tests[i]["p_value"], 5)
    # second condition (owner 2026-12-10): beta-adjusted, the difference points the same way; unknown finds nothing
    found = [t for t in tests if t["q_value"] <= fdr_q and t["weeks_same_direction"] >= min_weeks
             and t["beta_effect_pct_points"] is not None and t["beta_effect_pct_points"] * t["effect_pct_points"] > 0]
    return {"tests": len(tests), "findings": found, "fdr_q": fdr_q}


def summarize(records: list[dict[str, Any]], metrics: Callable[[list[dict[str, Any]]], dict[str, Any]]
              ) -> dict[str, Any]:
    """Per class and rule, overall and per strategy (agent, playbook, direction), with the learning metrics."""
    def rows(cls: str, rule: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for r in items:
            cell = (r.get("holds") or {}).get(cls, {}).get(rule)
            out.append({"session_date": r["session_date"],
                        "outcome_pct": None if cell is None else cell["result_pct"],
                        "excess_pct": None if cell is None else cell["excess_pct"],
                        "beta_excess_pct": None if cell is None else cell.get("beta_excess_pct")})
        return out

    def measured(cls: str, rule: str, items: list[dict[str, Any]]) -> dict[str, Any]:
        """The learning metrics plus the beta-adjusted mean (owner 2026-12-10) and how many records it rests on."""
        found = rows(cls, rule, items)
        values = [r["beta_excess_pct"] for r in found if r["outcome_pct"] is not None and r["beta_excess_pct"] is not None]
        return {**metrics(found), "beta_known": len(values),
                "mean_beta_excess_pct": round(sum(values) / len(values), 3) if values else None}

    strategies: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        strategies.setdefault(f"{r.get('agent')} · {r.get('playbook')} · {r.get('direction')}", []).append(r)
    cells = sorted(_cells(), key=lambda cell: list(CLASSES).index(cell[0]))
    overall = {f"{cls} · {rule}": measured(cls, rule, records) for cls, rule in cells}
    per_strategy = {name: {f"{cls} · {rule}": measured(cls, rule, items) for cls, rule in cells
                           if rule in ("fixed", "thesis", "thesis_shock", "sma5")}
                    for name, items in sorted(strategies.items())}
    return {"classes": CLASSES, "rules": list(RULES) + ["thesis"], "overall": overall, "strategies": per_strategy,
            "pending_note": "a class is filled once its last session is in the price store"}
