"""Three portfolio limits Koulis does not have, replayed on his own approvals. No approval, limit or order changes.

Owner 2026-12-14 («Ναι σε όλες», on the 2026-12-12 review of Koulis; RULES_REVIEW section 41). Since 2026-10-24 no
portfolio limit applies («χωρίς όρια», the owner's choice), and on 2026-12-11 106 of the 107 held positions were long.
Each limit is replayed alone, in Koulis's own order, on the session's approvals:

* ``exposure``: held plus new notional at most ``MAX_EXPOSURE`` of the portfolio value;
* ``direction``: an approval that leaves the book with more than ``MAX_NET`` of its gross value on its own side is cut
  (only once the book is at least ``MIN_GROSS`` of the portfolio: the first position is always 100% one way);
* ``sector``: at most ``MAX_SECTOR`` of the day's approved notional in one sector. An unknown sector is never cut.

The levels are starting values from the review, not derived from data. A cut approval does not use up room.

What was held and the portfolio value come from the session's saved preflight file (``alpaca_preflight_latest.json``;
nothing here contacts Alpaca). Each session is stored once, the first time it is seen; a preflight of another day leaves
the account unknown, and exposure and direction are then not judged that day.

**The test (pre-registered 2026-12-14, before any counted session).** Sessions from ``SINCE``. Per session and limit: the
mean excess over SPY of a fixed 5-session hold (``paper_holding_shadows`` week/fixed, entered or not) of the approvals
the limit keeps minus those it cuts, with at least ``MIN_GROUP`` names in each. A limit is judged once, on its first
``JUDGE_AT`` sessions: at least ``MARGIN`` points and the interval above 0 (blocks of 5 sessions, 98.3%: 95% over three
limits). By ``DEADLINE`` without the sample its verdict says so. The common verdict waits for all three. A limit also
lowers risk, which this test does not measure: the daily exposure and net share are reported beside it. Adopting a limit
is the owner's decision, with tests.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime
import json
import os
from pathlib import Path
import random
import sqlite3
import statistics
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
NEW_YORK = ZoneInfo("America/New_York")
STORE = Path("data") / "koulis_limits_sessions.json"
SINCE = date(2026, 12, 15)
LIMITS = ("exposure", "direction", "sector")
TITLES = {"exposure": "συνολική έκθεση", "direction": "μία κατεύθυνση", "sector": "ένας κλάδος"}
MAX_EXPOSURE = 0.80
MAX_NET = 0.85
MIN_GROSS = 0.10
MAX_SECTOR = 0.30
MIN_GROUP = 5
JUDGE_AT = 40
MARGIN = 0.5
BLOCK = 5
BOOTSTRAP = 2000
DEADLINE = date(2027, 4, 30)
PASSED = "a limit did better"
NO_GAIN = "no clear gain"
INSUFFICIENT = "deadline_insufficient"
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση μία φορά ανά όριο, στις {JUDGE_AT} συνεδρίες, ή στις "
                            f"{DEADLINE.isoformat()})",
              PASSED: "όσα θα έκοβε πήγαν σαφώς χειρότερα", NO_GAIN: "καμία σαφής διαφορά",
              INSUFFICIENT: "έφτασε η προθεσμία χωρίς αρκετό δείγμα"}
Key = tuple[str, str, str, str, str]


def _number(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _account(preflight: dict[str, Any], session: str) -> dict[str, float | None]:
    unknown: dict[str, float | None] = {"held_long": None, "held_short": None, "portfolio_value": None}
    try:
        seen = datetime.fromisoformat(str(preflight.get("run_timestamp"))).astimezone(NEW_YORK).date().isoformat()
    except ValueError:
        return unknown
    snapshot = preflight.get("snapshot_before") or {}
    positions = snapshot.get("positions")
    if seen != session or not isinstance(positions, list):
        return unknown
    held: dict[str, float | None] = {"long": 0.0, "short": 0.0}
    for position in positions:
        side, value = str(position.get("side") or "").lower(), _number(position.get("market_value"))
        if side not in held or value is None:
            return {**unknown, "portfolio_value": _number((snapshot.get("account") or {}).get("portfolio_value"))}
        held[side] += abs(value)
    return {"held_long": held["long"], "held_short": held["short"],
            "portfolio_value": _number((snapshot.get("account") or {}).get("portfolio_value"))}


def capture(root: Path, *, write: bool = True) -> dict[str, dict[str, Any]]:
    """Session -> its approvals and account, adding the latest session once; a stored one is never rewritten."""
    store = _read(root / STORE)
    koulis = _read(root / "output" / "koulis_order_intents_latest.json")
    session = str(koulis.get("session_date") or "")[:10]
    if not session or session in store or not koulis.get("approved_intents"):
        return store
    intents = [{"agent": str(i.get("agent") or ""), "ticker": str(i.get("ticker") or "").upper(),
                "playbook": str(i.get("playbook_name") or ""), "direction": str(i.get("trade_direction") or "").lower(),
                "notional": _number(i.get("notional_usd"))} for i in koulis["approved_intents"]]
    store[session] = {"session": session, "intents": intents,
                      **_account(_read(root / "output" / "alpaca_preflight_latest.json"), session)}
    if write:
        path = root / STORE
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(store, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    return store


def would_cut(book: dict[str, Any]) -> dict[str, list[bool] | None]:
    """Per limit, whether each approval would be cut; None when the account numbers it needs are unknown."""
    intents = book["intents"]
    if any(i.get("notional") is None for i in intents):  # one unknown size leaves the day's totals unknown
        return dict.fromkeys(LIMITS)
    portfolio = book.get("portfolio_value")
    known = None not in (portfolio, book.get("held_long"), book.get("held_short")) and portfolio > 0
    exposure: list[bool] = []
    direction: list[bool] = []
    if known:
        used = book["held_long"] + book["held_short"]
        sides = {"long": book["held_long"], "short": book["held_short"]}
        for i in intents:
            size = i["notional"]
            exposure.append(used + size > MAX_EXPOSURE * portfolio)
            used += 0.0 if exposure[-1] else size
            own, other = sides[i["direction"]] + size, sides["short" if i["direction"] == "long" else "long"]
            gross = own + other
            direction.append(gross >= MIN_GROSS * portfolio and (own - other) / gross > MAX_NET)
            sides[i["direction"]] += 0.0 if direction[-1] else size
    room = MAX_SECTOR * sum(i["notional"] for i in intents)
    taken: dict[str, float] = {}
    sector = []
    for i in intents:
        name, size = i.get("sector"), i["notional"]
        # the first name of a sector always fits: with few approvals 30% can be less than one position
        out = bool(name) and taken.get(name, 0.0) > 0 and taken[name] + size > room + 1e-9
        sector.append(out)
        if name and not out:
            taken[name] = taken.get(name, 0.0) + size
    return {"exposure": exposure if known else None, "direction": direction if known else None, "sector": sector}


def ledger(db: Path) -> tuple[dict[Key, float], dict[Key, str]]:
    """Per approval: its fixed 5-session excess (matured only) and its sector, from the ledger (read-only)."""
    returns: dict[Key, float] = {}
    sectors: dict[Key, str] = {}
    if not db.exists():
        return returns, sectors
    with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as conn:
        try:
            rows = conn.execute("SELECT l.session_date, l.record_json, h.excess_pct FROM paper_trade_ledger l LEFT JOIN"
                                " paper_holding_shadows h ON h.record_id = l.record_id AND h.holding_class = 'week' AND"
                                " h.rule = 'fixed' WHERE l.kind IN ('trade', 'approved_not_entered')").fetchall()
        except sqlite3.OperationalError:  # tables not created yet
            return returns, sectors
    for session, record_json, excess in rows:
        record = json.loads(record_json)
        key = (str(session), str(record.get("agent")), str(record.get("ticker")).upper(), str(record.get("playbook")),
               str(record.get("direction")))
        sector = (record.get("categories") or {}).get("sector")
        if sector not in (None, "", "unknown"):
            sectors[key] = str(sector)
        if excess is not None:
            returns[key] = float(excess)
    return returns, sectors


def _key(session: str, i: dict[str, Any]) -> Key:
    return session, i["agent"], i["ticker"], i["playbook"], i["direction"]


def session_stats(books: list[dict[str, Any]], returns: dict[Key, float]) -> list[dict[str, Any]]:
    out = []
    for book in sorted(books, key=lambda b: b["session"]):
        portfolio, long, short = (book.get(k) for k in ("portfolio_value", "held_long", "held_short"))
        known = None not in (portfolio, long, short)
        row: dict[str, Any] = {"session": book["session"], "approved": len(book["intents"]),
                               "held_exposure_pct": round(100 * (long + short) / portfolio, 1) if known and portfolio else None,
                               "held_net_pct": round(100 * (long - short) / (long + short), 1)
                               if known and long + short else None}
        for limit, cuts in would_cut(book).items():
            row[f"{limit}_cut"] = None if cuts is None else sum(cuts)
            found = [(out_, returns.get(_key(book["session"], i))) for i, out_ in zip(book["intents"], cuts or [])]
            kept, cut = ([r for o, r in found if o is side and r is not None] for side in (False, True))
            row[limit] = (round(statistics.fmean(kept) - statistics.fmean(cut), 3)
                          if len(kept) >= MIN_GROUP and len(cut) >= MIN_GROUP else None)
        out.append(row)
    return out


def interval(values: list[float], seed: int = 5) -> list[float]:
    """Mean's 95% interval over three limits (Bonferroni: 98.3%), circular blocks of ``BLOCK`` sessions."""
    rng, boots, tail = random.Random(seed), [], 0.025 / len(LIMITS)
    for _ in range(BOOTSTRAP):
        sample: list[float] = []
        while len(sample) < len(values):
            start = rng.randrange(len(values))
            sample += (values + values)[start:start + BLOCK]
        boots.append(statistics.fmean(sample[:len(values)]))
    boots.sort()
    return [round(boots[int(tail * BOOTSTRAP)], 3), round(boots[int((1 - tail) * BOOTSTRAP)], 3)]


def judge(stats: list[dict[str, Any]], today: date | None = None) -> dict[str, Any]:
    limits: dict[str, dict[str, Any]] = {}
    late = today is not None and today >= DEADLINE
    for limit in LIMITS:
        counted = [s for s in stats if s["session"] >= SINCE.isoformat() and s.get(limit) is not None]
        values = [s[limit] for s in counted]
        cell: dict[str, Any] = {"sessions": len(values), "mean": round(statistics.fmean(values), 3) if values else None,
                                "judged": None, "verdict": INSUFFICIENT if late else "collecting"}
        if len(values) >= JUDGE_AT:
            first = values[:JUDGE_AT]
            judged = {"mean": round(statistics.fmean(first), 3), "interval": interval(first),
                      "through": counted[JUDGE_AT - 1]["session"]}
            passed = judged["mean"] >= MARGIN and judged["interval"][0] > 0
            cell.update(judged=judged, verdict=PASSED if passed else NO_GAIN)
        limits[limit] = cell
    verdicts = [c["verdict"] for c in limits.values()]
    passed = [name for name in LIMITS if limits[name]["verdict"] == PASSED]
    verdict = ("collecting" if "collecting" in verdicts else PASSED if passed
               else NO_GAIN if NO_GAIN in verdicts else INSUFFICIENT)
    return {"limits": limits, "judged": {"passed": passed, "limits": limits}, "verdict": verdict}


def render(result: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    lines = ["# Όρια χαρτοφυλακίου στις εγκρίσεις του Koulis (shadow)", "",
             "Τίποτα δεν αλλάζει στις εγκρίσεις ή στις εντολές. Κάθε όριο ξαναπαίζεται μόνο του.", "",
             f"Τεστ ορισμένο από πριν: όσα κρατά το όριο μείον όσα κόβει, υπέρβαση SPY σε 5 συνεδρίες, ≥ {MARGIN} μονάδες με "
             f"διάστημα πάνω από 0· μετρούν συνεδρίες από {SINCE.isoformat()}.", "",
             "| όριο | συνεδρίες που μετρούν | κρατά μείον κόβει | ετυμηγορία |", "|---|---:|---:|---|"]
    lines += [f"| {TITLES[name]} | {c['sessions']} | {v(c['mean'])} | {VERDICT_GR.get(c['verdict'], c['verdict'])} |"
              for name, c in result["limits"].items()]
    lines += ["", "## Οι τελευταίες συνεδρίες", "",
              "| συνεδρία | εγκρίσεις | έκθεση % | καθαρά long % | θα έκοβαν: έκθεση / κατεύθυνση / κλάδος |",
              "|---|---:|---:|---:|---|"]
    lines += [f"| {s['session']} | {s['approved']} | {v(s['held_exposure_pct'])} | {v(s['held_net_pct'])} | "
              + " / ".join(v(s[f"{limit}_cut"]) for limit in LIMITS) + " |" for s in result["sessions_detail"][-10:]]
    lines += ["", "Ένα όριο μειώνει και τον κίνδυνο. Αυτό το τεστ δεν τον μετρά."]
    return "\n".join(lines) + "\n"


def run(root: Path, *, write: bool = True, today: date | None = None) -> dict[str, Any]:
    import shadow_verdict_lock

    returns, sectors = ledger(root / "data" / "paper_learning.db")
    books = [{**book, "intents": [{**i, "sector": sectors.get(_key(session, i))} for i in book["intents"]]}
             for session, book in capture(root, write=write).items()]
    stats = session_stats(books, returns)
    judged = judge(stats, today=today or datetime.now(NEW_YORK).date())
    held = shadow_verdict_lock.apply(root, "koulis_limits", judged["verdict"], judged["judged"],
                                     final={PASSED, NO_GAIN, INSUFFICIENT}, deadline=DEADLINE.isoformat(), write=write)
    result = {"schema": "ecosystem.koulis_limits_shadow.v1", "since": SINCE.isoformat(), "deadline": DEADLINE.isoformat(),
              "judge_at": JUDGE_AT, "levels": {"exposure": MAX_EXPOSURE, "direction": MAX_NET, "sector": MAX_SECTOR},
              "sessions_detail": stats, **judged, "verdict": held["verdict"], "judged": held["judged"],
              "verdict_today": held["today"], "lock": held["lock"], "active_decisions_changed": False}
    if write:
        out = root / "output" / "strategy_lab"
        out.mkdir(parents=True, exist_ok=True)
        (out / "koulis_limits_shadow_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                              encoding="utf-8")
        (out / "koulis_limits_shadow_latest.md").write_text(render(result), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    result = run(args.root)
    print(json.dumps({"sessions": len(result["sessions_detail"]), "verdict": result["verdict"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
