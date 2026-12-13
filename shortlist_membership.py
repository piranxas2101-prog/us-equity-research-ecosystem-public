"""Shortlist membership: names enter and leave by rules over time, not by re-applying one cut-off every night.

Babis used to keep a company only if its stage-1 score reached one absolute threshold, re-tested every night, so a
name sitting near it flipped in and out (109 Giannis tier changes in five days, many of them such flips). Membership
works like an index: a company ENTERS at the entry threshold and, once a member, STAYS until it falls below a lower
exit threshold or stops being eligible (route, price, coverage, history). The gap between the two is the buffer that
stops daily flipping. Every addition and removal is recorded with its date and reason.

The state file only records membership. It never changes a score; a missing or unreadable file means everyone is a
new name (entry threshold for all), which is the behaviour before this module existed.
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any

SCHEMA = "ecosystem.shortlist_membership.v1"
# Babis review 2026-12-12 (E6): 1000 events no longer held the seed (1064) and the first night after the a213ea4 fix
# (308 additions); a year of ordinary nights is a few hundred events
KEEP_EVENTS = 5000
# Babis review 2026-12-12 (E4): six seed members were never scanned again after 2026-10-01 (gone from the universe)
# and stayed "active" for ever. A member without a result (not scanned, or held through a data gap) for this many days
# in a row leaves with an explicit reason: two weeks of unknown is no longer a one-night failure.
STALE_DAYS = 14
STALE_REASON = f"no_result_{STALE_DAYS}_days"


def load(path: Path) -> dict[str, Any]:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    if not isinstance(state, dict) or state.get("schema") != SCHEMA or not isinstance(state.get("members"), dict):
        return {"schema": SCHEMA, "updated_at": None, "members": {}, "events": []}
    state.setdefault("events", [])
    return state


def save(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def active_tickers(state: dict[str, Any]) -> set[str]:
    return {ticker for ticker, member in state["members"].items() if member.get("status") == "active"}


def threshold_for(was_member: bool, entry: float | None, exit_: float | None) -> float | None:
    """The score a company must reach tonight: the entry threshold, or the lower exit threshold for a member."""
    if entry is None:
        return None
    if was_member and exit_ is not None:
        return min(entry, exit_)
    return entry


def undetermined(score: float, upper_bound: float, required: float | None) -> bool:
    """A member below ``required`` only because rules had no data: the missing rules passing could still reach it.

    Babis review 2026-12-12 (E2): a missing value counts as a failed rule against the full weight, so a one-night data
    gap scored a member 0 or 10 (BAP 78.9 -> 0 -> 78.9, BKNG 63.2 -> 10.5 -> 63.2) and removed it; the next night it
    was a newcomer facing the entry threshold. Such a night is a data failure, which never removes a name.
    """
    return required is not None and score < required <= upper_bound


def _days_between(earlier: str, later: str) -> float | None:
    try:
        return (datetime.fromisoformat(later) - datetime.fromisoformat(earlier)).total_seconds() / 86400.0
    except (TypeError, ValueError):
        return None


def update(state: dict[str, Any], shortlist: list[str], excluded: dict[str, str], run_ts: str,
           held: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Record tonight's shortlist. Returns the events (additions and removals) of this run.

    ``excluded`` maps a ticker to the reason it was scanned and dropped. A previous member that is neither in the
    shortlist nor excluded was not scanned tonight (provider error, deferred) or ``held`` (scanned, but its data had
    gaps that leave the result unknown): it stays a member. One not scanned for ``STALE_DAYS`` days in a row leaves.
    """
    members = state["members"]
    events: list[dict[str, Any]] = []
    held = held or {}
    tonight = set(shortlist)
    for ticker in sorted(tonight):
        member = members.get(ticker)
        if member is None or member.get("status") != "active":
            members[ticker] = {"status": "active", "since": run_ts, "last_seen": run_ts}
            events.append({"at": run_ts, "ticker": ticker, "event": "added"})
        else:
            member["last_seen"] = run_ts
            for stale in ("not_scanned_at", "not_scanned_since", "data_gap_at"):  # E5: seen again, not stale
                member.pop(stale, None)
    for ticker in sorted(active_tickers(state) - tonight):
        reason = excluded.get(ticker)
        if reason is None:
            member = members[ticker]
            member["not_scanned_at"] = run_ts
            member.setdefault("not_scanned_since", run_ts)
            if ticker in held:
                member["data_gap_at"] = run_ts
            days = _days_between(member["not_scanned_since"], run_ts)
            if days is None or days < STALE_DAYS:
                continue
            reason = STALE_REASON
        members[ticker].update({"status": "removed", "removed_at": run_ts, "reason": reason})
        events.append({"at": run_ts, "ticker": ticker, "event": "removed", "reason": reason})
    state["updated_at"] = run_ts
    state["events"] = (list(state.get("events") or []) + events)[-KEEP_EVENTS:]
    return events
