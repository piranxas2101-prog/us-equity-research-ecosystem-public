"""Bridge from the daily-bar strategies to the traders' signal format.

A trader playbook whose name is a ``daily_strategies`` strategy is scored from the stored daily prices of the symbol
(``price_history_store``, updated for the shortlist before the traders run). The trader then builds its usual signal
from the long and short scores with its own finalize step: same verdict thresholds, same instrument and risk rules,
same catalyst lens and the same fundamental gate afterwards. Without a current price history both scores are 0 with
the reason stated: no signal is made up.

Current means the stored history reaches the latest New York session already closed at the moment of scoring (the
NYSE calendar of ``trading_clock``: weekends, holidays and early closes included). Bug fix 2026-12-10, owner's yes: the
check used to accept a history up to five calendar days old, and on the nights Yahoo answered without the last
session's close (2026-11-03, 11-17, 11-25, 12-02) every daily strategy scored the previous session's bar as if it were
the new one; a gap_fade short then entered on a gap two sessions old. A history one session behind is now stale.
Without the exchange calendar the old five-day rule stays (a holiday must not make a whole night stale).

Complete means no session is missing just before the scored one either. Bug fix 2026-12-24, owner's yes: Yahoo can
leave a session's close empty for more than a day (2026-12-22 was still empty after 2026-12-23 had closed). The last
date is then right, and the strategy reads the bar of two sessions ago as the previous one: a gap that never happened.
A history without one of its last ``price_history_store.COMPLETE_SESSIONS`` sessions is unknown; nothing is filled in.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

import daily_strategies as ds
import price_history_store as phs
import trading_clock as tc

MAX_STALE_DAYS = 5  # only without the exchange calendar


last_closed_session = tc.last_closed_session  # moved to trading_clock (code review 2026-12-11)


@dataclass
class StrategyScore:
    long_score: float
    short_score: float
    long_rationale: list[str]
    short_rationale: list[str]
    meta: dict[str, Any] = field(default_factory=dict)


def is_daily_strategy(playbook: dict[str, Any]) -> bool:
    return str(playbook.get("name") or "") in ds.STRATEGIES


def score(playbook: dict[str, Any], row: dict[str, Any], *, directory: Path = phs.DEFAULT_DIR,
          today: date | None = None, now: datetime | None = None) -> StrategyScore:
    """``now`` is the moment of scoring (default: the clock); ``today`` alone means the end of that day in New York."""
    name = str(playbook["name"])
    strategy = ds.STRATEGIES[name]
    ticker = str(row.get("ticker") or "").upper().strip()
    if now is None:
        now = (datetime.combine(today, time(23, 59), tzinfo=tc.EASTERN) if today is not None
               else datetime.now(timezone.utc))
    history = phs.load(ticker, directory) if ticker else None
    stored_last = None if history is None else history.index.max().date()
    expected = last_closed_session(now)
    if expected is None:
        reference = pd.Timestamp(now).date() if today is None else today
        current = stored_last is not None and stored_last >= reference - timedelta(days=MAX_STALE_DAYS)
    else:
        current = stored_last is not None and stored_last >= expected
    stale = stored_last is not None and not current
    if current and expected is not None:
        # a bar of a session not yet closed (a run inside the session: yfinance hands over its half bar) is never
        # scored as if it were closed (bug fix, code review 2026-12-11)
        history = history[history.index.date <= expected]
    usable = history[["Open", "High", "Low", "Close", "Volume"]].dropna() if current else None
    missing = phs.missing_sessions(usable, expected) if current and expected is not None else []
    result = ds.score_latest(name, usable) if current and not missing else None
    meta = {"strategy_engine": "daily_strategies", "strategy_horizon_days": strategy.horizon_days,
            "strategy_session": None if result is None else result["session"], "strategy_source": strategy.library_doc,
            "strategy_expected_session": None if expected is None else str(expected),
            "strategy_stale_prices": stale, "strategy_missing_sessions": missing}
    if result is None:
        if stale:
            reason = (f"The stored daily prices end on {stored_last}, but the latest closed session is "
                      f"{expected if expected is not None else 'more recent'}; the strategy cannot be judged on stale "
                      "prices.")
        elif missing:
            reason = (f"The stored daily prices have no complete bar for {', '.join(missing)}; the strategy cannot be "
                      "judged with a session missing.")
        elif not current:
            reason = "No current daily price history is stored for this symbol; the strategy cannot be judged."
        else:
            reason = f"Fewer than {strategy.min_history} sessions of history; the strategy cannot be judged."
        return StrategyScore(0.0, 0.0, [reason], [reason], meta)
    base = f"{strategy.description} ({strategy.library_doc}); scored on the session {result['session']}."
    long_score, short_score = float(result["long_score"]), float(result["short_score"])
    return StrategyScore(long_score, short_score, [base, f"Long rule score {long_score:.2f}."],
                         [base, f"Short rule score {short_score:.2f}."], meta)


def playbooks_for(trader: str) -> list[dict[str, Any]]:
    """Playbook entries for the daily strategies a trader runs (appended to the trader's playbook file at load)."""
    return [{"name": s.name, "style": "daily_bar_strategy", "library_doc": s.library_doc, "description": s.description,
             "engine": "daily_strategies", "horizon_days": s.horizon_days, "sides": list(s.sides),
             "approved_sources": [], "rules": {}}
            for s in ds.STRATEGIES.values() if s.trader == trader]
