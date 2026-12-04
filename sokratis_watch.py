"""The traders' "watch" ideas, kept apart so Sokratis can learn from them (owner 2026-12-01: "Sokratis also looks at
the watch ideas").

About 1,700 watch ideas a day against about 250 candidates; the paper-learning ledger keeps only the candidates,
trades and blocked decisions. The watch ideas are stored here instead, in their own database, so the ledger, learning
(every reader of the ledger) and the period P1 experiments stay exactly as they are.

Each watch idea is measured on the candidates' yardstick, with the same code (``holding_shadow.hold`` and its SPY
window): entry at the open of its session, out at the close of the 5th session (``week`` / ``fixed``), and the
same-day close (``day`` / ``fixed``) for the hold comparison; the excess over SPY. A window not stored yet stays
pending (unknown) and is filled on a later pass. Only trading days are recorded (the nightly also runs on Saturday).

Research only: no trader, gate or order reads this, and the traders' own test (``trader_advice``) keeps using the
candidates only (owner 2026-12-01).
"""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

DB = Path("data") / "sokratis_watch.db"
PRICES = Path("data") / "price_history"
CELLS = (("week", "fixed"), ("day", "fixed"))
# a window can only be complete this many calendar days after its session (5 sessions need at least 7 days)
DUE_AFTER_DAYS = {"week": 7, "day": 1}
# a window still not measurable this long after its session (no bars: delisted, renamed) stays unknown for good,
# instead of being tried again on every pass
GIVE_UP_AFTER_DAYS = 45


def record_id(session: date, idea: dict[str, Any]) -> str:
    key = "|".join(str(idea.get(k) or "") for k in ("agent", "ticker", "playbook", "direction"))
    return "watch_" + hashlib.sha256(f"{session.isoformat()}|{key}".encode()).hexdigest()[:24]


def _connect(root: Path) -> sqlite3.Connection:
    path = root / DB
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS watch_idea (record_id TEXT PRIMARY KEY, session_date TEXT NOT NULL,"
                 " record_json TEXT NOT NULL, recorded_at TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS watch_hold (record_id TEXT NOT NULL, holding_class TEXT NOT NULL,"
                 " rule TEXT NOT NULL, exit_date TEXT NOT NULL, result_pct REAL NOT NULL, spy_pct REAL NOT NULL,"
                 " excess_pct REAL NOT NULL, computed_at TEXT NOT NULL, PRIMARY KEY (record_id, holding_class, rule))")
    return conn


def is_session(day: date) -> bool:
    import trading_clock

    try:
        return trading_clock.session(day) is not None
    except Exception:  # noqa: BLE001 - calendar unreadable: not known to be a session, so nothing is recorded
        return False


def record(root: Path, session: date, ideas: list[dict[str, Any]]) -> int:
    """Store the morning's watch ideas (once per idea and session). Returns how many were new."""
    if not ideas or not is_session(session):
        return 0
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    keep = ("agent", "ticker", "playbook", "direction", "categories", "signal_score")
    with closing(_connect(root)) as conn:
        before = conn.total_changes
        conn.executemany("INSERT OR IGNORE INTO watch_idea VALUES (?,?,?,?)", [
            (record_id(session, idea), session.isoformat(),
             json.dumps({k: idea.get(k) for k in keep} | {"verdict": "watch"}, ensure_ascii=False), stamp)
            for idea in ideas])
        conn.commit()
        return conn.total_changes - before


def fill(root: Path, today: date | None = None, frames: Any = None) -> int:
    """Measure every stored watch idea whose window is complete in the price store, once."""
    import holding_shadow as hs

    if not (root / DB).exists():
        return 0
    today = today or datetime.now(timezone.utc).date()
    frames = frames or hs.store_frames(root / PRICES)
    stamp, added = datetime.now(timezone.utc).isoformat(timespec="seconds"), 0
    with closing(_connect(root)) as conn:
        done = {(r[0], r[1], r[2]) for r in conn.execute("SELECT record_id, holding_class, rule FROM watch_hold")}
        oldest_due = (today - timedelta(days=min(DUE_AFTER_DAYS.values()))).isoformat()
        given_up = (today - timedelta(days=GIVE_UP_AFTER_DAYS)).isoformat()
        rows = conn.execute("SELECT record_id, session_date, record_json FROM watch_idea"
                            " WHERE session_date <= ? AND session_date >= ?", (oldest_due, given_up)).fetchall()
        spy = frames("SPY")
        for rid, session_text, payload in rows:
            session = date.fromisoformat(session_text)
            due = [(c, r) for c, r in CELLS if (rid, c, r) not in done
                   and session + timedelta(days=DUE_AFTER_DAYS[c]) <= today]
            if not due:
                continue
            idea = json.loads(payload)
            if idea.get("direction") not in ("long", "short"):
                continue
            frame = frames(str(idea.get("ticker") or ""))
            if frame is None:
                continue
            for cls, rule in due:
                out = hs.hold(frame, session, hs.CLASSES[cls], idea["direction"], rule, hs.DEFAULT_STOP,
                              hs.DEFAULT_TAKE)
                if out is None:
                    continue  # not stored yet: unknown, filled on a later pass
                bench = hs._spy(spy, session_text, out["exit_date"])
                if bench is None:
                    continue
                excess = out["result_pct"] - bench if idea["direction"] == "long" else out["result_pct"] + bench
                conn.execute("INSERT INTO watch_hold VALUES (?,?,?,?,?,?,?,?)",
                             (rid, cls, rule, out["exit_date"], out["result_pct"], bench, round(excess, 3), stamp))
                added += 1
        conn.commit()
    return added


def load_ideas(root: Path) -> list[dict[str, Any]]:
    """The measured watch ideas, shaped like ``sokratis_suggestions.load_ideas`` (excess_pct of the 5-session hold,
    same_day_pct when known). An idea without its 5-session hold is left out, as there."""
    if not (root / DB).exists():
        return []
    try:
        with closing(sqlite3.connect(f"file:{(root / DB).as_posix()}?mode=ro", uri=True)) as conn:
            rows = conn.execute(
                "SELECT i.record_id, i.session_date, i.record_json, w.excess_pct, d.excess_pct FROM watch_idea i "
                "JOIN watch_hold w ON w.record_id=i.record_id AND w.holding_class='week' AND w.rule='fixed' "
                "LEFT JOIN watch_hold d ON d.record_id=i.record_id AND d.holding_class='day' AND d.rule='fixed'"
            ).fetchall()
    except sqlite3.Error:
        return []
    return [{**json.loads(payload), "record_id": rid, "session_date": session, "excess_pct": float(week),
             "same_day_pct": None if day is None else float(day)} for rid, session, payload, week, day in rows]


def status(root: Path) -> dict[str, Any]:
    if not (root / DB).exists():
        return {"recorded": 0, "measured": 0, "sessions": 0}
    with closing(sqlite3.connect(f"file:{(root / DB).as_posix()}?mode=ro", uri=True)) as conn:
        recorded, sessions = conn.execute("SELECT count(*), count(DISTINCT session_date) FROM watch_idea").fetchone()
        measured = conn.execute("SELECT count(*) FROM watch_hold WHERE holding_class='week'").fetchone()[0]
    return {"recorded": recorded, "measured": measured, "sessions": sessions}
