"""The direction change as a second mechanism that protects a held position's profit, in shadow. No order.

Owner's question 2026-12-04 (MU +22% on a month hold: the stop only cuts losses and a held position has no
take-profit): do the exits on a change of direction lock in more than holding to the horizon when the position is
already in profit? Two live exits fit his words, and they are not the same thing:

* ``thesis_direction_flip`` - the stock's own direction: tonight's board has a candidate in the opposite direction
  (``thesis_exit.thesis_break``); live for week and month holds only, exit at the next session's first cycle;
* ``market_shock`` - the market's mood: SPY beyond 2 x ATR against the position, or calm turning volatile
  (``thesis_exit.market_shocks``), checked in the last 15 minutes; live for every hold.

The analysis of 2026-12-04 (RULES_REVIEW section 17) found no evidence that either locks in more than holding, on the
real positions, on 46 archived nightly boards and on four years of lab signals; the sample of real positions in profit
is a handful. So this only measures, on three arms, each event against the same position held on to the end of its
window under the live stop alone (``stop_shadow.replay`` rule ``live``), in excess over SPY:

* ``flip_in_profit`` - the real ``thesis_direction_flip`` exits taken at least ``PROFIT_ATR`` daily ATR in profit at
  the decision (``exit_plpc``); result at the closing fill when read;
* ``shock_in_profit`` - the same for ``market_shock``;
* ``quarter_flip`` - **the candidate new mechanism**: a quarter hold has no flip exit; on the first night it is at
  least ``PROFIT_ATR`` in profit at the last close and the trader's board has an opposite candidate on the stock, it
  would leave at the next open. No board that night, or the stock not on it, is unknown: no exit (as live). A
  position the live rules closed first (a thesis exit, a shock) has no flip after that close (review 2026-12-04).

``exit_minus_held_pct`` = exit result minus held-on result plus the SPY move between the exit point and the held-on
end (signed with the position), all from SPY at the entry session's open: positive means the exit locked in more.
SPY is read at the open for a flip and at the close for a shock; the held-on end at its exit session's close.

**The test (pre-registered 2026-12-04, before the quarter arm was ever run).** Each arm is judged once, on its first
``JUDGE_AT`` mature events (whole window stored) from at least ``MIN_DAYS`` exit sessions, counting only exits from
``SINCE`` on (the earlier ones raised the question: described, never judged), and only when no earlier event is still
running: mean exit-minus-held >= the control margin (0.5 points), the Wilson lower bound of "the exit did better"
above 50%, and the interval of the mean (resampling whole exit sessions; three arms, so ``1 - 0.05 / 3``) above 0.
By ``DEADLINE`` without the sample the verdict says so. The verdict Jarvis reads is the ``quarter_flip`` one, and he
raises every final verdict to the owner (owner 2026-12-04); a pass proposes it as a lesson candidate and switching anything on stays the owner's decision. The live arms are already live:
their verdict is information only. Sokratis teaches the traders the record as a measurement that changes nothing.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime
import json
import math
from pathlib import Path
import sqlite3
import statistics
from typing import Any, Callable
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import flip_shadow as fs
import holding_shadow as hs
import reentry_shadow as rs
import shadow_verdict_lock as vl
import stop_shadow as ss
import thesis_exit as te

NEW_YORK = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent
LIVE_EXITS = {"thesis_direction_flip": "flip_in_profit", "market_shock": "shock_in_profit"}
ARMS = ("flip_in_profit", "shock_in_profit", "quarter_flip")
REGISTERED = "quarter_flip"
PROFIT_ATR = 1.0      # at least one daily ATR(14) in profit at the decision
JUDGE_AT = 30
MIN_DAYS = 10
PASSES_WILSON_PCT = 50.0
CI_LEVEL = 1 - 0.05 / len(ARMS)
SINCE = date(2026, 12, 4)
DEADLINE = date(2027, 4, 30)
BUCKETS = (("<0", -math.inf, 0.0), ("0-1", 0.0, 1.0), ("1-2", 1.0, 2.0), (">=2", 2.0, math.inf))
PASSED = "the exit locked in more"
FINAL = (PASSED, "no clear gain", "deadline_insufficient")  # locked once reached (owner 2026-12-04)
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση μία φορά, στα πρώτα {JUDGE_AT} ώριμα γεγονότα από "
                            f"{SINCE.isoformat()} ή στις {DEADLINE.isoformat()})",
              "deadline_insufficient": "έφτασε η προθεσμία χωρίς αρκετό δείγμα (απόφαση του ιδιοκτήτη)",
              PASSED: "η έξοδος κλείδωσε περισσότερο από το κράτημα",
              "no clear gain": "κανένα σαφές κέρδος από την έξοδο"}
ARM_GR = {"flip_in_profit": "αλλαγή κατεύθυνσης της μετοχής, ζωντανή έξοδος (εβδομάδα/μήνας)",
          "shock_in_profit": "σοκ αγοράς, ζωντανή έξοδος (όλες οι διάρκειες)",
          "quarter_flip": "αλλαγή κατεύθυνσης σε θέση τριμήνου (νέος μηχανισμός, μόνο μέτρηση)"}
RULE_GR = (f"Θέση σε κέρδος τουλάχιστον {PROFIT_ATR:g} ATR ημέρας: έξοδος με την πρώτη αλλαγή κατεύθυνσης, απέναντι "
           "στην ίδια θέση κρατημένη ως το τέλος του παραθύρου της μόνο με το σημερινό stop (υπέρβαση SPY).")

Frames = Callable[[str], "pd.DataFrame | None"]
BoardFor = Callable[[date, date], "te.Board | None"]


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _spy(spy: pd.DataFrame | None, day: Any, field: str) -> float | None:
    if spy is None or day is None:
        return None
    stamp = pd.Timestamp(str(day))
    if stamp not in spy.index:
        return None
    return _float(spy.loc[stamp, field])


def _compare(event: dict[str, Any], spy: pd.DataFrame | None, exit_field: str) -> None:
    """Fill ``exit_minus_held_pct`` (excess over SPY), or leave it unknown."""
    held, exit_pct = event.get("held_pct"), event.get("exit_pct")
    base = _spy(spy, event.get("opened_session"), "Open")
    # a close that filled a later session filled at its open: SPY from there, the session the position really left in
    # (``exit_session``, the registered day the arms count by, stays the decision's)
    late = event.get("fill_session")
    at_exit = _spy(spy, late, "Open") if late else _spy(spy, event.get("exit_session"), exit_field)
    at_end = _spy(spy, event.get("held_exit_date"), "Close")
    sign = 1.0 if event.get("direction") == "long" else -1.0
    if None in (held, exit_pct, base, at_exit, at_end) or not base:
        event.update(exit_minus_held_pct=None, status="unknown")
        return
    event["exit_minus_held_pct"] = round(exit_pct - held + sign * (at_end - at_exit) / base * 100, 3)


def _held_on(p: dict[str, Any], frame: pd.DataFrame | None, entry: float | None,
             atr: float | None) -> tuple[dict[str, Any] | None, bool]:
    if not (entry and atr and atr > 0) or frame is None or not len(frame):
        return None, False
    session = date.fromisoformat(str(p["opened_session"]))
    held = ss.replay(frame, session, entry, atr, p["horizon_sessions"], p.get("direction") or "long", "live")
    mature = held is not None and bool(held["final"]) and int((frame.index.date >= session).sum()) >= p["horizon_sessions"]
    return held, mature


def _base(p: dict[str, Any], entry: float | None, atr: float | None) -> dict[str, Any]:
    out = {k: p.get(k) for k in ("agent", "symbol", "playbook", "direction", "holding_class", "opened_session",
                                 "horizon_sessions")}
    out.update(entry_price=entry, atr_14_pct=atr)
    return out


def live_events(cases: list[dict[str, Any]], frames: Frames, fills: dict[str, float | None],
                spy: pd.DataFrame | None) -> list[dict[str, Any]]:
    """Every real flip or shock exit, with its profit at the decision; only those in profit join an arm."""
    out = []
    for p in cases:
        reason = p.get("close_reason")
        if p.get("state") != "closed" or reason not in LIVE_EXITS:
            continue
        entry, atr = _float(p.get("entry_price")), _float(p.get("atr_14_pct"))
        exit_pct, basis = ss.real_result(p, fills)
        plpc = _float(p.get("exit_plpc"))
        decided = plpc * 100 if plpc is not None else exit_pct
        profit_atr = round(decided / atr, 3) if decided is not None and atr and atr > 0 else None
        event = {**_base(p, entry, atr), "exit_reason": reason, "exit_session": rs._session(p.get("closed_at")),
                 "exit_pct": exit_pct, "exit_basis": basis, "profit_atr": profit_atr, "status": "known",
                 "fill_session": p.get("filled_session"),
                 "arm": LIVE_EXITS[reason] if profit_atr is not None and profit_atr >= PROFIT_ATR else None}
        held, mature = _held_on(p, frames(str(p.get("symbol") or "")), entry, atr)
        event.update(held_pct=held["result_pct"] if held else None, held_exit=held["exit"] if held else None,
                     held_exit_date=held["exit_date"] if held else None, mature=mature)
        _compare(event, spy, "Open" if reason == "thesis_direction_flip" else "Close")
        if profit_atr is None or exit_pct is None:
            event["status"] = "unknown"
        out.append(event)
    return out


def quarter_events(cases: list[dict[str, Any]], frames: Frames, spy: pd.DataFrame | None,
                   board_for: BoardFor) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """The first night a quarter hold is ``PROFIT_ATR`` in profit with an opposite candidate on its trader's board."""
    out: list[dict[str, Any]] = []
    counts = {"positions": 0, "unknown_positions": 0, "unknown_nights": 0, "closed_first": 0}
    for p in cases:
        if p.get("holding_class") != "quarter":
            continue
        entry, atr = _float(p.get("entry_price")), _float(p.get("atr_14_pct"))
        frame = frames(str(p.get("symbol") or ""))
        held, mature = _held_on(p, frame, entry, atr)
        # review 2026-12-04: a quarter hold the live rules closed (risk_high, fundamentals_weaker, a shock...) cannot
        # flip after that close; the live stop is already in the held-on replay
        reason = p.get("close_reason")
        other_close = p.get("state") == "closed" and reason not in rs.REAL_STOPS
        closed_day = rs._session(p.get("closed_at")) if other_close else None
        if held is None or frame is None or not entry or not atr or (other_close and closed_day is None):
            counts["unknown_positions"] += 1
            continue
        counts["positions"] += 1
        dates = frame.index.date
        start = int((dates < date.fromisoformat(str(p["opened_session"]))).sum())
        last = int((dates <= date.fromisoformat(held["exit_date"])).sum()) - 1  # the held-on exit session
        o, c = frame["Open"].to_numpy(float), frame["Close"].to_numpy(float)
        long = p.get("direction") == "long"
        sign, opposite = (1.0, "short") if long else (-1.0, "long")
        symbol = str(p.get("symbol") or "").upper()
        for j in range(start + 1, last + 1):
            day = dates[j].isoformat()
            # a shock exit comes in the session's last 15 minutes, after a flip at that open; the thesis exits leave
            # at the open themselves, so a flip that same open would add nothing
            if closed_day is not None and (day > closed_day or (day == closed_day and reason != "market_shock")):
                counts["closed_first"] += 1
                break
            profit = sign * (c[j - 1] / entry - 1) * 100
            if profit / atr < PROFIT_ATR:
                continue
            board = board_for(dates[j - 1], dates[j])
            rows = (board.get(str(p.get("agent"))) or {}).get(symbol) if board else None
            if not rows:
                counts["unknown_nights"] += 1  # no board, or not on it: unknown, held (as live)
                continue
            if not any(r.get("signal_verdict") == "candidate" and r.get("trade_direction") == opposite for r in rows):
                continue
            event = {**_base(p, entry, atr), "exit_reason": "quarter_flip", "arm": "quarter_flip",
                     "exit_session": dates[j].isoformat(), "exit_pct": round(sign * (o[j] / entry - 1) * 100, 3),
                     "exit_basis": "shadow_open", "profit_atr": round(profit / atr, 3), "status": "known",
                     "held_pct": held["result_pct"], "held_exit": held["exit"], "held_exit_date": held["exit_date"],
                     "mature": mature}
            _compare(event, spy, "Open")
            out.append(event)
            break
    return out, counts


def _wilson_lower(wins: int, total: int, z: float = 1.96) -> float | None:
    if total <= 0:
        return None
    p = wins / total
    centre = p + z * z / (2 * total)
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return round((centre - margin) / (1 + z * z / total) * 100, 1)


def _cluster_ci(diffs: list[float], clusters: list[str], level: float = 0.95, boot: int = 2000,
                seed: int = 3) -> list[float] | None:
    """Interval of the mean, resampling whole exit sessions (positions leaving the same day move together)."""
    frame = pd.DataFrame({"d": diffs, "c": clusters}).groupby("c")["d"].agg(["sum", "count"])
    if len(frame) < 5:
        return None
    sums, counts = frame["sum"].to_numpy(), frame["count"].to_numpy()
    idx = np.random.default_rng(seed).integers(0, len(sums), size=(boot, len(sums)))
    values = sums[idx].sum(1) / counts[idx].sum(1)
    tail = (1 - level) / 2 * 100
    return [round(float(v), 3) for v in np.percentile(values, [tail, 100 - tail])]


def _stats(rows: list[dict[str, Any]], level: float = 0.95) -> dict[str, Any]:
    diffs = [r["exit_minus_held_pct"] for r in rows]
    days = [str(r["exit_session"]) for r in rows]
    wins = sum(d > 0 for d in diffs)

    def mean(key: str) -> float | None:
        values = [r[key] for r in rows if r.get(key) is not None]
        return round(statistics.fmean(values), 3) if values else None
    return {"n": len(rows), "days": len(set(days)), "exit_mean_pct": mean("exit_pct"), "held_mean_pct": mean("held_pct"),
            "mean_pct": round(statistics.fmean(diffs), 3) if diffs else None,
            "exit_better_pct": round(100 * wins / len(diffs), 1) if diffs else None,
            "wilson_lower_pct": _wilson_lower(wins, len(diffs)),
            "ci": _cluster_ci(diffs, days, level) if diffs else None}


def _can_mature(event: dict[str, Any]) -> bool:
    """Still running: not mature yet, but its held-on replay exists, so a later night can complete it."""
    return not event.get("mature") and event.get("held_pct") is not None


def _arm(members: list[dict[str, Any]], margin_pct: float, today: date | None) -> dict[str, Any]:
    counted = [r for r in members if r.get("exit_session") and str(r["exit_session"]) >= SINCE.isoformat()]
    ready = sorted((r for r in counted if r.get("mature") and r.get("exit_minus_held_pct") is not None),
                   key=lambda r: str(r["exit_session"]))
    judged, prefix = None, None
    for n in range(JUDGE_AT, len(ready) + 1):
        through = str(ready[n - 1]["exit_session"])
        # whole exit sessions (review 2026-12-04): the cut never splits a day, so the input order cannot pick
        candidate = [r for r in ready if str(r["exit_session"]) <= through]
        if len({r["exit_session"] for r in candidate}) < MIN_DAYS:
            continue
        # only an event that can still mature holds the judgement: one with no held-on replay (no bars, entry or
        # ATR) stays unknown for good and would otherwise hold it until the deadline
        running = [r for r in counted if _can_mature(r) and str(r["exit_session"]) <= through]
        prefix = None if running else candidate
        break
    if prefix is not None:
        judged = {**_stats(prefix, CI_LEVEL), "through": str(prefix[-1]["exit_session"])}
        passed = (judged["mean_pct"] >= margin_pct and judged["wilson_lower_pct"] is not None
                  and judged["wilson_lower_pct"] > PASSES_WILSON_PCT
                  and judged["ci"] is not None and judged["ci"][0] > 0)
        verdict = PASSED if passed else "no clear gain"
    else:
        verdict = "deadline_insufficient" if today is not None and today >= DEADLINE else "collecting"
    mature = [r for r in members if r.get("mature") and r.get("exit_minus_held_pct") is not None]
    return {"events": len(members), "before_registration": len(members) - len(counted),
            "unknown": sum(r.get("exit_minus_held_pct") is None for r in members),
            "running": sum(_can_mature(r) for r in members), "all_mature": _stats(mature),
            # still running: held-on to the last stored close (information, never judged)
            "running_now": _stats([r for r in members if not r.get("mature") and r.get("exit_minus_held_pct") is not None]),
            "judged": judged, "verdict": verdict}


def evaluate(events: list[dict[str, Any]], margin_pct: float, today: date | None = None,
             counts: dict[str, int] | None = None) -> dict[str, Any]:
    arms = {arm: _arm([e for e in events if e.get("arm") == arm], margin_pct, today) for arm in ARMS}
    buckets: dict[str, dict[str, Any]] = {}
    unknown_profit: dict[str, int] = {}
    for reason in LIVE_EXITS:
        mine = [e for e in events if e.get("exit_reason") == reason]
        unknown_profit[reason] = sum(e.get("profit_atr") is None for e in mine)
        buckets[reason] = {}
        for name, low, high in BUCKETS:
            cell = [e for e in mine if e.get("profit_atr") is not None and low <= e["profit_atr"] < high]
            mature = [e for e in cell if e.get("mature")]
            known = [e for e in mature if e.get("exit_minus_held_pct") is not None]
            buckets[reason][name] = {"positions": len(cell), "mature": len(mature), **{
                k: v for k, v in _stats(known).items() if k != "n"}}
    by_agent: dict[str, dict[str, Any]] = {}
    for e in events:
        if e.get("arm") and e.get("mature") and e.get("exit_minus_held_pct") is not None:
            by_agent.setdefault(str(e.get("agent")), {}).setdefault(e["arm"], []).append(e["exit_minus_held_pct"])
    by_agent = {agent: {arm: {"n": len(v), "mean_pct": round(statistics.fmean(v), 3)} for arm, v in cells.items()}
                for agent, cells in by_agent.items()}
    return {"schema": "ecosystem.profit_lock_shadow.v1", "rule": RULE_GR, "registered": REGISTERED,
            "profit_atr": PROFIT_ATR, "since": SINCE.isoformat(), "judge_at": JUDGE_AT, "min_days": MIN_DAYS,
            "deadline": DEADLINE.isoformat(), "ci_level": round(CI_LEVEL, 4), "counts": counts or {},
            "arms": arms, "buckets": buckets, "unknown_profit": unknown_profit, "by_agent": by_agent,
            "verdict": arms[REGISTERED]["verdict"], "rows": events, "active_decisions_changed": False}


def lock_verdicts(root: Path, result: dict[str, Any], *, write: bool = True) -> dict[str, Any]:
    """Each arm's first final verdict is kept for good (owner 2026-12-04, ``shadow_verdict_lock``); what today's data
    would say stays beside it as ``verdict_today``."""
    for arm in ARMS:
        cell = result["arms"][arm]
        held = vl.apply(root, f"profit_lock_shadow:{arm}", cell["verdict"], cell["judged"], final=FINAL,
                        deadline=DEADLINE.isoformat(), write=write)
        cell.update(verdict=held["verdict"], judged=held["judged"], verdict_today=held["today"], lock=held["lock"])
    result["verdict"] = result["arms"][REGISTERED]["verdict"]
    return result


def summary(result: dict[str, Any]) -> dict[str, Any]:
    """What travels with the learning evaluation (no rows)."""
    return {k: result[k] for k in ("rule", "registered", "arms", "buckets", "by_agent", "verdict")}


def proposal(result: dict[str, Any]) -> list[dict[str, Any]]:
    arm = (result.get("arms") or {}).get(REGISTERED) or {}
    if arm.get("verdict") != PASSED:
        return []
    judged = arm["judged"]
    return [{"target_agent": "position_monitor", "criterion_id": f"profit_lock:quarter_flip:{PROFIT_ATR:g}atr",
             "proposed_change": f"Close a quarter hold at the next open when it is at least {PROFIT_ATR:g} daily ATR in "
                                "profit and its trader's board has an opposite candidate on the stock. Exit minus held-on "
                                f"{judged['mean_pct']}% over SPY per position, interval {judged['ci']}, {judged['n']} "
                                "whole windows.",
             "support": judged["n"], "evidence": {"judged": judged, "rule": result.get("rule")}}]


def render(result: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    names = {"thesis_direction_flip": "αλλαγή κατεύθυνσης (μετοχή)", "market_shock": "σοκ αγοράς"}
    lines = ["# Αλλαγή κατεύθυνσης ως δεύτερος φύλακας του κέρδους (shadow, χωρίς εντολές)", "",
             "Ο ιδιοκτήτης (4/12): «σαν δεύτερο μηχανισμό να έχουμε την αλλαγή κατεύθυνσης». Το stop κόβει μόνο τη "
             "ζημιά· εδώ μετριέται αν η έξοδος σε αλλαγή κατεύθυνσης, όταν η θέση είναι ήδη σε κέρδος, κρατά περισσότερα "
             "από το κράτημα ως το τέλος. Τίποτα δεν αλλάζει στις εντολές ή στο monitor.", "",
             f"Κανόνας: {result['rule']}", "",
             f"Συμπέρασμα (νέος μηχανισμός, θέσεις τριμήνου): **{VERDICT_GR.get(result['verdict'], result['verdict'])}**."
             f" Κρίση μία φορά ανά σκέλος: μέση διαφορά ≥ 0.5, Wilson «η έξοδος καλύτερη» > 50% και διάστημα "
             f"{result['ci_level'] * 100:.1f}% (ολόκληρες μέρες εξόδου) πάνω από 0· μετρούν μόνο έξοδοι από "
             f"{result['since']}.", ""]
    for arm in ARMS:  # owner 2026-12-04: a final verdict is locked once reached
        cell = result["arms"][arm]
        if cell.get("lock"):
            today = cell.get("verdict_today")
            lines.append(f"- {ARM_GR[arm]}: ετυμηγορία κλειδωμένη από {cell['lock']['locked_at'][:10]}"
                         + (f" (με τα σημερινά δεδομένα: {VERDICT_GR.get(today, today)})" if today != cell["verdict"]
                            else "") + ".")
    if any(result["arms"][arm].get("lock") for arm in ARMS):
        lines.append("")
    lines += ["## Τα τρία σκέλη", "",
             "| σκέλος | γεγονότα | πριν την καταγραφή | άγνωστα | σε εξέλιξη | ώριμα | μέρες | έξοδος % | κράτημα % | "
             "έξοδος μείον κράτημα (SPY) % | 95% διάστημα | συμπέρασμα |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for arm in ARMS:
        a = result["arms"][arm]
        m = a["all_mature"]
        lines.append(f"| {ARM_GR[arm]} | {a['events']} | {a['before_registration']} | {a['unknown']} | {a['running']} | "
                     f"{m['n']} | {m['days']} | {v(m['exit_mean_pct'])} | {v(m['held_mean_pct'])} | {v(m['mean_pct'])} | "
                     f"{v(m['ci'])} | {VERDICT_GR.get(a['verdict'], a['verdict'])} |")
        now = a["running_now"]
        if now["n"]:
            lines.append(f"| ↳ σε εξέλιξη, κράτημα ως το τελευταίο κλείσιμο | {now['n']} | | | | | {now['days']} | "
                         f"{v(now['exit_mean_pct'])} | {v(now['held_mean_pct'])} | {v(now['mean_pct'])} | {v(now['ci'])} "
                         "| ενημέρωση, όχι κρίση |")
        if a.get("judged"):
            j = a["judged"]
            lines.append(f"| ↳ κρίθηκε ως {j['through']} | {j['n']} | | | | {j['n']} | {j['days']} | "
                         f"{v(j['exit_mean_pct'])} | {v(j['held_mean_pct'])} | {v(j['mean_pct'])} | {v(j['ci'])} "
                         f"(Wilson {v(j['wilson_lower_pct'])}%) | |")
    lines += ["", "## Οι ζωντανές έξοδοι ανά κέρδος τη στιγμή της απόφασης (ATR ημέρας, περιγραφή)", "",
              "| έξοδος | κέρδος | θέσεις | ώριμες | μέρες | έξοδος % | κράτημα % | έξοδος μείον κράτημα (SPY) % | "
              "95% διάστημα |", "|---|---|---|---|---|---|---|---|---|"]
    for reason, cells in result["buckets"].items():
        for name, b in cells.items():
            lines.append(f"| {names.get(reason, reason)} | {name} | {b['positions']} | {b['mature']} | {b['days']} | "
                         f"{v(b['exit_mean_pct'])} | {v(b['held_mean_pct'])} | {v(b['mean_pct'])} | {v(b['ci'])} |")
        lines.append(f"| {names.get(reason, reason)} | άγνωστο κέρδος | {result['unknown_profit'][reason]} | | | | "
                     "| | |")
    counts = result.get("counts") or {}
    if counts:
        lines += ["", f"Θέσεις τριμήνου που εξετάστηκαν {counts.get('positions')} · χωρίς γνωστά στοιχεία "
                      f"{counts.get('unknown_positions')} · νύχτες σε κέρδος χωρίς πίνακα ή χωρίς τη μετοχή σε αυτόν "
                      f"(άγνωστες, καμία έξοδος) {counts.get('unknown_nights')} · έκλεισαν πρώτα από άλλον ζωντανό "
                      f"κανόνα πριν από αλλαγή κατεύθυνσης σε κέρδος {counts.get('closed_first')}."]
    lines += ["", "## Ανά trader (αυτό που διδάσκει ο Σωκράτης)", ""]
    lines += [f"- {agent}: " + "; ".join(f"{ARM_GR[arm]} {c['n']} ώριμα, έξοδος μείον κράτημα {c['mean_pct']}%"
                                         for arm, c in cells.items())
              for agent, cells in result["by_agent"].items()] or ["- Κανένα ώριμο γεγονός ακόμα."]
    lines += ["", "Θετική διαφορά: η έξοδος κράτησε περισσότερα από το κράτημα. Άγνωστο μένει άγνωστο: χωρίς ATR, "
                  "τιμή εισόδου, μπάρες ή SPY το γεγονός δεν μετρά. Η απόφαση είναι του ιδιοκτήτη."]
    return "\n".join(lines) + "\n"


def run(root: Path, frames: Frames, margin_pct: float, *, fills: dict[str, float | None] | None = None,
        board_for: BoardFor | None = None, write: bool = True, late: dict[str, str] | None = None) -> dict[str, Any]:
    cases = ss.positions(root / "data" / "paper_positions.json", root / "data" / "paper_positions_closed.jsonl")
    cases = fs.mark_late(cases, late)
    spy = frames("SPY")
    board_for = board_for or rs.board_reader(root / "output" / "runs", root / "cache" / "reentry_boards")
    quarter, counts = quarter_events(cases, frames, spy, board_for)
    result = evaluate(live_events(cases, frames, fills or {}, spy) + quarter, margin_pct,
                      today=datetime.now(NEW_YORK).date(), counts=counts)
    result = lock_verdicts(root, result, write=write)
    if write:
        out = root / "output" / "paper_learning"
        out.mkdir(parents=True, exist_ok=True)
        (out / "profit_lock_shadow_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                            encoding="utf-8")
        (out / "profit_lock_shadow_latest.md").write_text(render(result), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    import paper_learning as pl

    db = args.root / "data" / "paper_learning.db"
    fills: dict[str, float | None] = {}
    late: dict[str, str] = {}
    if db.is_file():
        with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:  # read-only
            fills, late = fs.exit_fills(conn), fs.late_sessions(conn)
    result = run(args.root, hs.store_frames(args.root / "data" / "price_history"), pl.MARGIN_PCT, fills=fills,
                 late=late)
    print(json.dumps({arm: {"events": a["events"], "mature": a["all_mature"]["n"], "verdict": a["verdict"]}
                      for arm, a in result["arms"].items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
