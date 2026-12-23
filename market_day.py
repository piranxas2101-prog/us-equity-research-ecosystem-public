"""Is there a New York session today, and when does the afternoon run write its report?

Read by start_trader_afternoon_session.ps1 before anything else (owner 2026-12-16: a holiday must not run for nothing).
Prints one JSON line. ``session`` is "open", "closed" or "unknown"; ``close`` is the
market's close and ``report_at`` ten minutes after the close in New
York time, so an early close (13:00) is reported at 13:10. Unknown stays unknown: without the exchange calendar the
launcher runs as on any weekday, and the broker's own clock still refuses orders on a closed market.

    python market_day.py
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from typing import Any

import trading_clock

REPORT_AFTER_CLOSE = timedelta(minutes=10)


def read(day: date) -> dict[str, Any]:
    result: dict[str, Any] = {"date": day.isoformat(), "session": "unknown", "close": None, "report_at": None}
    try:
        if trading_clock._calendar() is None:  # weekdays only: it cannot know a holiday
            return result
        hours = trading_clock.session(day)
    except Exception:  # noqa: BLE001 - e.g. outside the calendar's range: unknown, never "closed"
        return result
    if hours is None:
        return {**result, "session": "closed"}
    return {**result, "session": "open", "close": f"{hours[1]:%H:%M}",
            "report_at": f"{hours[1] + REPORT_AFTER_CLOSE:%H:%M}"}


if __name__ == "__main__":
    print(json.dumps(read(datetime.now(trading_clock.EASTERN).date())))
