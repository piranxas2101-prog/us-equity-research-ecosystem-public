"""Buying back a held position after its stop, in shadow: does the setup stand again, and would a re-entry pay? No order.

Owner's decision 2026-12-02. He said yes to F4 (the class stop did better on 75 whole windows: +1.08% against +0.26%
per position, 95% interval [0.25, 1.48]) with a note: a re-entry should follow when the position can bear it and
the numbers support it; Sokratis could help. He asked for the shadow only: the live stop of
``alpaca_multi_day_monitor.py`` is not touched here, and nothing reads this to decide.

**The stops (three families).** Every held paper position (``stop_shadow.positions``) stopped out:

* ``class`` - the stop of its whole planned hold from the first session (``stop_shadow.replay`` rule ``class``), the
  stop the owner approved. **The verdict reads this family**: a re-entry would come with that stop;
* ``live`` - the stop that widens with the sessions held (the same replay, rule ``live``), shown as description;
* ``real`` - the monitor's own stop exits (``scaled_stop``/``stop_loss`` in ``paper_positions_closed.jsonl``), at
  its exit price (the fill when read, else the decision's ``exit_plpc``), shown as description.

The stop level of a replay is ``entry x (1 -/+ stop)``; of a real exit, the price it went out at.

**The setup stands again (decided before any result was read, 2026-12-03).** On the stop session or one of the next
``WINDOW - 1`` sessions, the first session that meets, in order:

1. *price*: the close is back beyond the stop level (above it for a long, below for a short) - the break failed;
2. *thesis*: on the board decided before the next session, the stock is still on the trader's board and the
   monitor's own thesis rule (``thesis_exit.thesis_break``: no opposite candidate, the setup not rejected, risk not
   High, Giannis not down by 1 point for month/quarter) finds nothing broken;
3. *market*: no market shock against the position on that session (``thesis_exit.market_shocks`` on SPY, the same
   reading the monitor uses: volatile, or a 2 x ATR day against the direction).

A session where a condition is false is skipped; one where a condition is unknown (no board that night, the stock not
on it, no SPY bar) ends the event as unknown - never a yes and never a no. One re-entry per stop, no second one.
Three variants show what each filter does: ``price`` (1), ``thesis`` (1-2), ``gated`` (1-3, **the registered one**).

**The re-entry.** Bought at the next session's open, held ``HOLD`` sessions (the ecosystem's one yardstick) with the
stop of that hold (``thesis_exit.scaled_stop(ATR at the first entry, HOLD)``, a gap beyond it exits at the open) -
``stop``, the registered exit - and without a stop (``fixed``) as description. SPY from the re-entry session's open
to the exit session's close gives the excess. A re-entry counts only once its whole hold is stored (mature).

**The test (RULES_REVIEW section 8, pre-registered).** Judged once, on the first ``JUDGE_AT`` mature re-entries of
``class · gated · stop`` in entry order (from at least ``MIN_DAYS`` entry sessions, and only when no earlier one is
still pending), never again on later ones: mean excess over SPY >= the control margin (0.5 points), the Wilson lower
bound of "beat SPY" above 50%, and the 95% interval of the mean excess (resampling whole entry sessions) above 0. If the
sample is not there by ``DEADLINE``, the verdict says so and the owner decides. On a pass a lesson candidate is
proposed; Jarvis raises it (check ``reentry_after_stop``) and turning anything on stays the owner's call. Sokratis
teaches each trader his own re-entry record as a shadow measurement that changes nothing.

Note on the sample: the stops seen so far of positions still running are the early ones; each re-entry is still its
own trade, judged on its own stored window.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pandas as pd

import flip_shadow as fs
import holding_shadow as hs
import shadow_verdict_lock as vl
import stop_shadow as ss
import thesis_exit as te

NEW_YORK = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent
FAMILIES = ("class", "live", "real")
VARIANTS = ("price", "thesis", "gated")
EXITS = ("stop", "fixed")
REAL_STOPS = {"scaled_stop", "stop_loss"}
WINDOW = 5            # the stop session and the next four closes
HOLD = 5              # the one yardstick: five sessions
REGISTERED = ("class", "gated", "stop")
JUDGE_AT = 30
MIN_DAYS = 10
PASSES_WILSON_PCT = 50.0
DEADLINE = date(2027, 2, 26)
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση μία φορά, στις πρώτες {JUDGE_AT} ώριμες επαναγορές ή στις "
                            f"{DEADLINE.isoformat()})",
              "deadline_insufficient": "έφτασε η προθεσμία χωρίς αρκετό δείγμα (απόφαση του ιδιοκτήτη)",
              "re-entry would have helped": "η επαναγορά θα βοηθούσε",
              "no clear gain": "κανένα σαφές κέρδος από την επαναγορά"}
FAMILY_GR = {"class": "stop της κλάσης (replay)", "live": "σημερινό stop (replay)", "real": "πραγματικά stop του monitor"}
VARIANT_GR = {"price": "μόνο τιμή", "thesis": "τιμή + thesis", "gated": "τιμή + thesis + αγορά"}
RULE_GR = (f"Μετά από stop: αν μέσα σε {WINDOW} συνεδρίες η τιμή κλείσει ξανά πέρα από το επίπεδο του stop, η thesis "
           f"στέκει στον πίνακα της νύχτας και η αγορά δεν έχει σοκ εναντίον της, επαναγορά στο επόμενο άνοιγμα για "
           f"{HOLD} συνεδρίες με το stop τους.")

Frames = Callable[[str], "pd.DataFrame | None"]
BoardFor = Callable[[date, date], "te.Board | None"]


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _session(closed_at: Any) -> str | None:
    try:
        stamp = datetime.fromisoformat(str(closed_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp.astimezone(NEW_YORK).date().isoformat()


def events(cases: list[dict[str, Any]], frames: Frames, fills: dict[str, float | None]) -> list[dict[str, Any]]:
    """Every stop of a held position, per family; a position without a known entry, ATR or bars gives none."""
    out = []
    for p in cases:
        entry, atr = _float(p.get("entry_price")), _float(p.get("atr_14_pct"))
        direction = p.get("direction") or "long"
        long = direction == "long"
        base = {k: p.get(k) for k in ("agent", "symbol", "playbook", "direction", "holding_class", "giannis_score",
                                      "opened_session")}
        base.update(entry_price=entry, atr_14_pct=atr)
        if p.get("state") == "closed" and p.get("close_reason") in REAL_STOPS and entry:
            fill = _float(fills.get(str(p.get("exit_order_id") or "")))
            plpc = _float(p.get("exit_plpc"))
            level = fill if fill else (entry * (1 + plpc) if long else entry * (1 - plpc)) if plpc is not None else None
            day = p.get("filled_session") or _session(p.get("closed_at"))  # a close that filled a later session
            if level and day:
                out.append({**base, "family": "real", "stop_date": day, "level": round(level, 4),
                            "stop_result_pct": round((1 if long else -1) * (level / entry - 1) * 100, 3)})
        frame = frames(str(p.get("symbol") or ""))
        if not (entry and atr and atr > 0) or frame is None or not len(frame):
            continue
        session = date.fromisoformat(str(p["opened_session"]))
        for rule in ("class", "live"):
            run = ss.replay(frame, session, entry, atr, p["horizon_sessions"], direction, rule)
            if not run or run["exit"] not in ("stop", "stop_gap"):
                continue
            stop = te.scaled_stop(atr, run["sessions_held"] if rule == "live" else p["horizon_sessions"])
            level = entry * (1 - stop) if long else entry * (1 + stop)
            out.append({**base, "family": rule, "stop_date": run["exit_date"], "level": round(level, 4),
                        "stop_result_pct": run["result_pct"]})
    return out


def _thesis(event: dict[str, Any], board: te.Board | None) -> bool | None:
    if board is None or event.get("holding_class") not in te.CLASSES:
        return None
    rows = (board.get(str(event.get("agent"))) or {}).get(str(event.get("symbol") or "").upper())
    if not rows:
        return None  # not on that night's board: unknown
    opening = {"direction": event["direction"], "playbook": event.get("playbook"),
               "giannis_score": event.get("giannis_score")}
    return te.thesis_break(str(event["holding_class"]), opening, rows, {}) is None


def _market(event: dict[str, Any], spy: pd.DataFrame | None, shocks: dict[date, str], day: date) -> bool | None:
    if spy is None or not (spy.index.date == day).any():
        return None
    shock = shocks.get(day)
    long = event["direction"] == "long"
    return not (shock == "volatile" or (shock == "down" and long) or (shock == "up" and not long))


def reenter(event: dict[str, Any], frame: pd.DataFrame | None, spy: pd.DataFrame | None, shocks: dict[date, str],
            board_for: BoardFor) -> dict[str, Any]:
    """One stop event: per variant ``reentered`` (with the hold's result per exit), ``no_reentry``, ``unknown`` or
    ``pending`` (the window or the hold not stored yet)."""
    row = {**event, "status": "known", "variants": {}}
    atr = _float(event.get("atr_14_pct"))
    if frame is None or not len(frame) or not atr or atr <= 0:
        return {**row, "status": "unknown"}
    dates = frame.index.date
    stop_day = date.fromisoformat(event["stop_date"])
    start = int((dates < stop_day).sum())
    if start >= len(frame) or dates[start] != stop_day:
        return {**row, "status": "unknown"}
    close = frame["Close"].to_numpy(float)
    long, level = event["direction"] == "long", float(event["level"])
    for variant in VARIANTS:
        outcome: dict[str, Any] = {"status": "no_reentry", "signal_date": None, "entry_date": None, "exits": {}}
        for j in range(start, start + WINDOW):
            if j + 1 >= len(frame):
                outcome["status"] = "pending"
                break
            if not (close[j] > level if long else close[j] < level):
                continue
            checks = []
            if variant in ("thesis", "gated"):
                checks.append(_thesis(event, board_for(dates[j], dates[j + 1])))
            if variant == "gated":
                checks.append(_market(event, spy, shocks, dates[j]))
            if False in checks:
                continue
            if None in checks:
                outcome.update(status="unknown", signal_date=str(dates[j]))
                break
            outcome.update(status="reentered", signal_date=str(dates[j]), entry_date=str(dates[j + 1]))
            entry_index = j + 1
            break
        if outcome["status"] == "reentered":
            session, price = dates[entry_index], float(frame["Open"].iloc[entry_index])
            for exit_rule in EXITS:
                held = fs.forward(frame, session, price, HOLD, event["direction"], exit_rule, atr,
                                  checks_entry_day=True)
                bench = hs._spy(spy, outcome["entry_date"], held["exit_date"]) if held else None
                if held is None or bench is None:
                    outcome["status"] = "pending"
                    outcome["exits"] = {}
                    break
                excess = held["result_pct"] - bench if long else held["result_pct"] + bench
                outcome["exits"][exit_rule] = {
                    "entry_price": round(price, 4), "exit_date": held["exit_date"], "exit_price": held["exit_price"],
                    "result_pct": held["result_pct"], "spy_pct": bench, "excess_pct": round(excess, 3),
                    "sessions_held": held["sessions_held"], "stopped_again": False}
            stop, fixed = (outcome["exits"].get(x) for x in EXITS)
            if stop and fixed:  # the stop exit left before the fixed one, or at another price on the last session
                stop["stopped_again"] = (stop["exit_date"], stop["exit_price"]) != (fixed["exit_date"],
                                                                                   fixed["exit_price"])
        row["variants"][variant] = outcome
    return row


def _rows(items: list[dict[str, Any]], family: str, variant: str, exit_rule: str) -> list[dict[str, Any]]:
    out = []
    for r in items:
        cell = (r.get("variants") or {}).get(variant) or {}
        hold = (cell.get("exits") or {}).get(exit_rule)
        if r.get("family") == family and cell.get("status") == "reentered" and hold:
            out.append({"session_date": cell["entry_date"], "outcome_pct": hold["result_pct"],
                        "excess_pct": hold["excess_pct"], "agent": r.get("agent"),
                        "stopped_again": hold["stopped_again"]})
    return out


def _judged_prefix(items: list[dict[str, Any]], mature: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The first ``JUDGE_AT`` mature registered re-entries (at least ``MIN_DAYS`` entry sessions), or None while the
    sample is short or an earlier event of the registered family is still pending."""
    family, variant, _ = REGISTERED
    ordered = sorted(mature, key=lambda r: r["session_date"])
    for n in range(JUDGE_AT, len(ordered) + 1):
        last = ordered[n - 1]["session_date"]
        # whole entry sessions (review 2026-12-04): the cut never splits a day, so the input order cannot pick
        prefix = [r for r in ordered if r["session_date"] <= last]
        if len({r["session_date"] for r in prefix}) < MIN_DAYS:
            continue
        waiting = [r for r in items if r.get("family") == family
                   and ((r.get("variants") or {}).get(variant) or {}).get("status") == "pending"
                   and (((r["variants"][variant].get("entry_date")) or r["stop_date"]) <= last)]
        return None if waiting else prefix
    return None


def evaluate(items: list[dict[str, Any]], metrics: Callable[[list[dict[str, Any]]], dict[str, Any]],
             margin_pct: float, today: date | None = None) -> dict[str, Any]:
    family, variant, exit_rule = REGISTERED
    summary, counts = {}, {}
    for fam in FAMILIES:
        members = [r for r in items if r.get("family") == fam]
        counts[fam] = {"stops": len(members), "unknown_event": sum(r.get("status") == "unknown" for r in members)}
        for var in VARIANTS:
            states = [((r.get("variants") or {}).get(var) or {}).get("status") for r in members
                      if r.get("status") == "known"]
            counts[fam][var] = {s: states.count(s) for s in ("reentered", "no_reentry", "unknown", "pending")}
            for ex in EXITS:
                rows = _rows(items, fam, var, ex)
                cell = metrics(rows)
                cell["stopped_again"] = sum(r["stopped_again"] for r in rows)
                cell["ci_95"] = ss._cluster_ci([r["excess_pct"] for r in rows], [r["session_date"] for r in rows]) \
                    if rows else None
                summary[f"{fam} · {var} · {ex}"] = cell
    registered = _rows(items, family, variant, exit_rule)
    prefix = _judged_prefix(items, registered)
    judged: dict[str, Any] | None = None
    if prefix is not None:
        judged = metrics(prefix)
        judged["ci_95"] = ss._cluster_ci([r["excess_pct"] for r in prefix], [r["session_date"] for r in prefix])
        judged["through"] = prefix[-1]["session_date"]
        passed = (judged.get("mean_excess_pct") is not None and judged["mean_excess_pct"] >= margin_pct
                  and judged.get("beat_spy_wilson_lower_pct") is not None  # unknown never passes
                  and judged["beat_spy_wilson_lower_pct"] > PASSES_WILSON_PCT
                  and judged["ci_95"] is not None and judged["ci_95"][0] > 0)
        verdict = "re-entry would have helped" if passed else "no clear gain"
    else:
        verdict = "deadline_insufficient" if today is not None and today >= DEADLINE else "collecting"
    by_agent = {}
    for agent in sorted({str(r["agent"]) for r in registered}):
        mine = [r for r in registered if str(r["agent"]) == agent]
        by_agent[agent] = {**metrics(mine), "stopped_again": sum(r["stopped_again"] for r in mine)}
    return {"schema": "ecosystem.reentry_shadow.v1", "rule": RULE_GR, "registered": " · ".join(REGISTERED),
            "window": WINDOW, "hold": HOLD, "judge_at": JUDGE_AT, "deadline": DEADLINE.isoformat(),
            "counts": counts, "summary": summary, "judged": judged, "by_agent": by_agent, "verdict": verdict,
            "rows": items, "active_decisions_changed": False}


FINAL = ("re-entry would have helped", "no clear gain", "deadline_insufficient")  # locked once reached


def lock_verdict(root: Path, result: dict[str, Any], *, write: bool = True) -> dict[str, Any]:
    """The first final verdict is kept for good (owner 2026-12-04, ``shadow_verdict_lock``); what today's data would
    say stays beside it as ``verdict_today``."""
    held = vl.apply(root, "reentry_shadow:" + ":".join(REGISTERED), result["verdict"], result["judged"], final=FINAL,
                    deadline=DEADLINE.isoformat(), write=write)
    return {**result, "verdict": held["verdict"], "judged": held["judged"], "verdict_today": held["today"],
            "lock": held["lock"]}


def proposal(result: dict[str, Any]) -> list[dict[str, Any]]:
    if result.get("verdict") != "re-entry would have helped":
        return []
    judged = result["judged"]
    return [{"target_agent": "koulis", "criterion_id": "reentry_after_stop:" + ":".join(REGISTERED) + f":{HOLD}",
             "proposed_change": "After a held position's stop, re-enter at the next open when the close is back beyond "
                                "the stop level, the thesis stands on that night's board and no market shock is against "
                                f"it (an ordinary entry through Koulis and Miltos), held {HOLD} sessions with its stop. "
                                f"Mean excess over SPY {judged['mean_excess_pct']}%, 95% interval {judged['ci_95']}, "
                                f"{judged['known']} re-entries.",
             "support": judged["known"], "evidence": {"judged": judged, "rule": result["rule"]}}]


def render(result: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    judged = result.get("judged") or {}
    lines = ["# Επαναγορά μετά το stop (shadow, χωρίς εντολές)", "",
             "Ο ιδιοκτήτης (2/12, ναι στο F4): «να γίνεται και επαναγορά εάν το αντέχει και το υποστηρίζουν οι "
             "αριθμοί». Εδώ μετριέται μόνο· το ζωντανό stop και οι εντολές δεν αλλάζουν.", "",
             f"Κανόνας: {result['rule']}", "",
             f"Συμπέρασμα: **{VERDICT_GR.get(result['verdict'], result['verdict'])}** · κρίνεται το "
             f"«{result['registered']}» μία φορά: μέση υπέρβαση SPY ≥ 0.5, κατώτερο όριο Wilson «νίκησε τον SPY» "
             f"> 50% και 95% διάστημα (ολόκληρες μέρες) πάνω από 0.", ""]
    if judged:
        lines += [f"Κρίθηκε σε {judged.get('known')} επαναγορές ως {judged.get('through')}: υπέρβαση "
                  f"{v(judged.get('mean_excess_pct'))}% · 95% διάστημα {v(judged.get('ci_95'))} · Wilson "
                  f"{v(judged.get('beat_spy_wilson_lower_pct'))}%.", ""]
    if result.get("lock"):  # owner 2026-12-04: a final verdict is locked once reached
        today = result.get("verdict_today")
        lines += [f"Ετυμηγορία κλειδωμένη από {result['lock']['locked_at'][:10]}"
                  + (f" (με τα σημερινά δεδομένα: {VERDICT_GR.get(today, today)})" if today != result["verdict"] else "")
                  + ".", ""]
    lines += ["## Τα stop και τι έγινε μετά", "",
              "| stop | σύνολο | χωρίς γνωστά στοιχεία | φίλτρο | επαναγορά | καμία | άγνωστο | εκκρεμεί |",
              "|---|---|---|---|---|---|---|---|"]
    for fam in FAMILIES:
        c = result["counts"][fam]
        for var in VARIANTS:
            s = c[var]
            lines.append(f"| {FAMILY_GR[fam]} | {c['stops']} | {c['unknown_event']} | {VARIANT_GR[var]} | "
                         f"{s['reentered']} | {s['no_reentry']} | {s['unknown']} | {s['pending']} |")
    lines += ["", "## Πώς πήγαν οι επαναγορές (ώριμες μόνο)", "",
              "Μόνο η γραμμή «κρίνεται» κρίνεται, μία φορά· οι άλλες δείχνουν τι κάνει κάθε φίλτρο και κάθε stop "
              "(περιγραφή, όχι κρίση).", "",
              "| stop · φίλτρο · έξοδος | επαναγορές | μέρες | μέσο % | υπέρβαση SPY % | νίκησαν SPY % | ξανά stop | "
              "95% διάστημα | ρόλος |", "|---|---|---|---|---|---|---|---|---|"]
    for name, m in result["summary"].items():
        fam, var, ex = name.split(" · ")
        role = "**κρίνεται**" if (fam, var, ex) == REGISTERED else "περιγραφή"
        lines.append(f"| {FAMILY_GR[fam]} · {VARIANT_GR[var]} · {ex} | {m.get('known')} | {m.get('days')} | "
                     f"{v(m.get('mean_pct'))} | {v(m.get('mean_excess_pct'))} | {v(m.get('beat_spy_pct'))} | "
                     f"{m.get('stopped_again')} | {v(m.get('ci_95'))} | {role} |")
    lines += ["", "## Ανά trader (αυτό που διδάσκει ο Σωκράτης)", ""]
    lines += [f"- {agent}: {m.get('known')} επαναγορές · υπέρβαση SPY {v(m.get('mean_excess_pct'))}% · ξανά stop "
              f"{m.get('stopped_again')}" for agent, m in result["by_agent"].items()] or ["- Καμία ώριμη επαναγορά ακόμα."]
    lines += ["", "Άγνωστο μένει άγνωστο: χωρίς πίνακα της νύχτας, χωρίς τη μετοχή σε αυτόν ή χωρίς μπάρα SPY, η "
                  "επαναγορά δεν μετρά ούτε ως ναι ούτε ως όχι."]
    return "\n".join(lines) + "\n"


def board_reader(runs_dir: Path, cache_dir: Path) -> BoardFor:
    """The board decided before a session (the latest full run after the previous session), compacted once per run to
    ``thesis_exit.FIELDS`` in ``cache_dir`` (the archived boards are ~100 MB a night)."""
    runs = []
    for folder in sorted(p for p in runs_dir.iterdir() if p.is_dir()) if runs_dir.is_dir() else []:
        match = te.RUN_NAME.match(folder.name)
        if match:
            runs.append((datetime.strptime(match.group(1), "%Y%m%d").date(), folder))
    loaded: dict[str, te.Board | None] = {}

    def compact(folder: Path) -> te.Board | None:
        cached = cache_dir / f"{folder.name}.json"
        if cached.is_file():
            payload = json.loads(cached.read_text(encoding="utf-8"))
            return payload.get("board")
        board: te.Board | None = {}
        for agent in te.AGENTS:
            try:
                rows = json.loads((folder / "artifacts" / f"{agent}_strategy_latest.json").read_text(
                    encoding="utf-8")).get("results") or []
            except (OSError, ValueError):
                rows = []
            if len(rows) < te.MIN_BOARD_ROWS:
                board = None
                break
            table: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                ticker = str(row.get("ticker") or "").upper()
                if ticker:
                    table.setdefault(ticker, []).append({k: row.get(k) for k in te.FIELDS})
            board[agent] = table
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps({"board": board}), encoding="utf-8")
        return board

    def board_for(previous: date, session: date) -> te.Board | None:
        chosen = [folder for run_date, folder in runs if previous < run_date <= session]
        for folder in reversed(chosen):  # the latest complete one
            if folder.name not in loaded:
                loaded[folder.name] = compact(folder)
            if loaded[folder.name]:
                return loaded[folder.name]
        return None
    return board_for


def run(root: Path, frames: Frames, metrics: Callable[[list[dict[str, Any]]], dict[str, Any]], margin_pct: float, *,
        fills: dict[str, float | None] | None = None, board_for: BoardFor | None = None,
        write: bool = True, late: dict[str, str] | None = None) -> dict[str, Any]:
    cases = ss.positions(root / "data" / "paper_positions.json", root / "data" / "paper_positions_closed.jsonl")
    cases = fs.mark_late(cases, late)
    spy = frames("SPY")
    shocks = te.market_shocks(spy) if spy is not None else {}
    board_for = board_for or board_reader(root / "output" / "runs", root / "cache" / "reentry_boards")
    items = [reenter(e, frames(str(e.get("symbol") or "")), spy, shocks, board_for)
             for e in events(cases, frames, fills or {})]
    result = evaluate(items, metrics, margin_pct, today=datetime.now(NEW_YORK).date())
    result = lock_verdict(root, result, write=write)
    if write:
        out = root / "output" / "paper_learning"
        out.mkdir(parents=True, exist_ok=True)
        (out / "reentry_shadow_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                        encoding="utf-8")
        (out / "reentry_shadow_latest.md").write_text(render(result), encoding="utf-8")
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
    result = run(args.root, hs.store_frames(args.root / "data" / "price_history"), pl.metrics, pl.MARGIN_PCT,
                 fills=fills, late=late)
    print(json.dumps({"stops": {f: result["counts"][f]["stops"] for f in FAMILIES},
                      "registered": result["summary"][" · ".join(REGISTERED)]["known"], "verdict": result["verdict"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
