"""How the session goes right now, for the Control Center page Ζωντανά (owner 2027-01-01).

Pure and read-only: it reads the exchange's calendar and the files the session keeps writing; no price, broker or order.
Design: ``docs/superpowers/specs/2027-01-01-control-center-live-page-design.md``.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

SETTLING = timedelta(minutes=15)  # after the open the session is still starting its checks
SILENT = {"multi_day": timedelta(minutes=10), "miltos": timedelta(minutes=15)}  # they write every 1 and every 5 minutes


def hours(day: date) -> tuple[datetime, datetime] | None | str:
    """(open, close) of the exchange's session, None on a closed day, "unknown" without its calendar."""
    try:
        import market_day
        import trading_clock

        state = market_day.read(day)["session"]
        if state != "open":
            return None if state == "closed" else "unknown"
        found = trading_clock.session(day)
        return "unknown" if found is None else (found[0].to_pydatetime(), found[1].to_pydatetime())
    except Exception:  # noqa: BLE001 - a calendar that cannot be read is unknown, never "closed"
        return "unknown"


def next_session(now: datetime, read=hours) -> dict[str, str] | None:
    """The session that runs or comes next; None when it is unknown."""
    import trading_clock

    day = now.astimezone(trading_clock.EASTERN).date()
    for _ in range(12):
        found = read(day)
        if found == "unknown":
            return None
        if found and found[1] > now:
            return {"date": day.isoformat(), "open": found[0].isoformat(), "close": found[1].isoformat()}
        day += timedelta(days=1)
    return None


def phase(day: date, now: datetime, read=hours) -> str:
    found = read(day)
    if found == "unknown":
        return "unknown"
    if found is None:
        return "no_session"
    return "before" if now < found[0] else "open" if now < found[1] else "after"


def held(positions: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    if positions is None:
        return None
    known = [p["result_pct"] for p in positions if p.get("result_pct") is not None]
    return {"count": len(positions), "known": len(known), "winners": sum(r > 0 for r in known), "losers": sum(r < 0 for r in known),
            "mean_pct": round(sum(known) / len(known), 2) if known else None}


def alarms(day: date, now: datetime, sources: list[dict[str, Any]], miltos: dict[str, Any] | None, read=hours) -> list[str]:
    """What stopped while the market is open; nothing before, after or when the calendar is unknown."""
    found = read(day)
    if found in (None, "unknown") or not found[0] + SETTLING <= now < found[1]:
        return []
    if not any(s["today"] for s in sources):
        return ["Η συνεδρία δεν ξεκίνησε"]
    by_key = {s["key"]: s for s in sources}

    def silent(key: str) -> timedelta | None:
        source = by_key.get(key) or {}
        return now - datetime.fromisoformat(source["updated_at"]) if source.get("updated_at") and source.get("today") else None

    said = []
    quiet = silent("multi_day")
    if quiet is None:
        said.append("Ο έλεγχος των θέσεων δεν ξεκίνησε σήμερα")
    elif quiet > SILENT["multi_day"]:
        said.append(f"Ο έλεγχος των θέσεων έχει να γράψει {int(quiet.total_seconds() // 60)} λεπτά")
    quiet = silent("miltos")
    if miltos and miltos.get("entry_window_open") and not miltos.get("entry_window_finished") and quiet and quiet > SILENT["miltos"]:
        said.append(f"Ο Miltos έχει να γράψει {int(quiet.total_seconds() // 60)} λεπτά")
    return said
