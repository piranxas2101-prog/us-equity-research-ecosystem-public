"""The traders read Sokratis's proposals and decide for themselves (owner 2026-11-30): "they take it, read it to learn;
the final decision on every opening and closing is the trader's; this way they acquire character".

Each trader keeps his own record of how every proposal has worked **on his own ideas** (out of sample: only sessions
after the lesson was created; one yardstick: the excess over SPY of a fixed 5-session shadow hold; one observation per
session). He follows a proposal only when it has proved right for him under a test fixed in advance (``TEST``); he
ignores the rest and says why. Yankos and Periklis therefore come to listen to different things - their character.

What following can do, and nothing more: not enter (avoid), rank higher (prefer), keep only the strongest idea of a
strategy that day (one slot), or plan the hold (about a week / the same day - never the same day for a swing long).
A proposal never opens a position the trader would not open, never touches Koulis's limits or Miltos's confirmation.

Rehearsal until period P1 ends (owner 2026-11-30: "rehearsal until 18/12, then real"): the decisions are written and
measured but no trader, gate or order reads them. Making them real from 2026-12-21 changes the traders' code, which
the release freeze keeps unchanged until 2026-12-18; Jarvis raises it on 2026-12-19 to be built with Claude.

    python trader_advice.py decide [--session-date YYYY-MM-DD]
    python trader_advice.py evaluate
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
import math
from pathlib import Path
import statistics
from typing import Any

import sokratis_suggestions as ss

ROOT = Path(__file__).resolve().parent
OUT = Path("output") / "trader_advice"
REHEARSAL_UNTIL = date(2026, 12, 18)
LIVE_FROM = date(2026, 12, 21)
# Pre-registered (owner 2026-11-30): a proposal is proven for a trader with at least 10 sessions where it applied to
# his ideas, a mean daily effect in its own direction of at least 0.5 points, and a one-sided t-test that passes Holm
# over all the trader's proposals tested that day (alpha 0.05) - many proposals, so luck must be ruled out.
TEST = {"min_sessions": 10, "margin_pct": 0.5, "alpha": 0.05, "correction": "holm"}
# Second condition (owner 2026-12-10, docs/HIGH_52W_BREAKOUT_REVIEW_2026-12.md section 5B): the same test passed again
# on the beta-adjusted yardstick (stock minus beta x SPY, ``beta_excess_pct``), with its own Holm. Against SPY alone a
# calm stock "beats" a falling market with no edge, so a proposal like "prefer calm" or "hold a week" could be proven by
# the market's fall. An idea whose beta is unknown is left out of that test (unknown stays unknown).
YARDSTICKS = ss.SAME_DAY_FIELD  # each yardstick and its same-day side (the hold side: ss.hold_gain)
LEAN = {"avoid": -1, "prefer": 1, "one_slot": -1, "hold_week": 1, "close_same_day": 1}
EFFECT_GR = {"avoid": "δεν μπαίνει", "prefer": "το ανεβάζει στη σειρά", "one_slot": "κρατά μόνο την πιο δυνατή ιδέα "
             "της στρατηγικής", "hold_week": "σχεδιάζει κράτηση περίπου μιας εβδομάδας",
             "close_same_day": "σχεδιάζει κλείσιμο την ίδια μέρα"}


def effect_label(suggestion: dict[str, Any]) -> str:
    """What following it would change; a week hold of another exit rule names its rule (code review 2026-12-11)."""
    if suggestion["action"] == "hold_week" and ss.hold_rule(suggestion) != "fixed":
        return "σχεδιάζει: " + ss.action_label(suggestion)
    return EFFECT_GR[suggestion["action"]]


def _p_one_sided(values: list[float], lean: int) -> float | None:
    if len(values) < 3:
        return None
    sd = statistics.stdev(values)
    if sd == 0:
        return None
    from scipy import stats

    t = statistics.fmean(values) / (sd / math.sqrt(len(values)))
    return float(stats.t.sf(t, len(values) - 1) if lean > 0 else stats.t.cdf(t, len(values) - 1))


def daily_effects(trader: str, suggestion: dict[str, Any], ideas: list[dict[str, Any]], swing: set[str],
                  before: str | None = None, field: str = "excess_pct") -> list[float]:
    """One number per session for this proposal on this trader's ideas, out of sample (and before ``before``), on the
    yardstick ``field`` (an idea without it is left out)."""
    mine = [i for i in ideas if i.get("agent") == trader and i["session_date"] > suggestion["created"]
            and (before is None or i["session_date"] < before) and i.get(field) is not None]
    action = suggestion["action"]
    by: dict[str, tuple[list[float], list[float]]] = {}
    for idea in mine:
        if action == "one_slot":
            if not ss.in_scope({**idea, "agent": trader}, {**suggestion, "scope": {"agent": trader}}, swing):
                continue
            inside = all(idea.get(k) == v for k, v in suggestion["scope"].items())
            by.setdefault(idea["session_date"], ([], []))[0 if inside else 1].append(idea[field])
            continue
        if not ss.in_scope(idea, suggestion, swing):
            continue
        state = ss.condition_state(idea, suggestion)
        if state == "unknown":
            continue  # unknown stays unknown: in neither group
        if action in ("hold_week", "close_same_day"):
            # the hold of the lesson's own exit rule (code review 2026-12-11), unknown while pending
            if state == "met" and (gain := ss.hold_gain(idea, suggestion, field)) is not None:
                by.setdefault(idea["session_date"], ([], []))[0].append(gain)
            continue
        by.setdefault(idea["session_date"], ([], []))[0 if state == "met" else 1].append(idea[field])
    out = []
    for flagged, rest in by.values():
        if action in ("hold_week", "close_same_day"):
            if flagged:
                out.append(statistics.fmean(flagged))
        elif flagged and rest:
            out.append(statistics.fmean(flagged) - statistics.fmean(rest))
    return out


def track_record(trader: str, suggestions: list[dict[str, Any]], ideas: list[dict[str, Any]], swing: set[str],
                 before: str | None = None) -> dict[str, dict[str, Any]]:
    """{lesson_id: {sessions, mean, p, p_holm, proven, reason, beta_*}} for this trader. Proven only when the test
    passes on the excess over SPY and again beta-adjusted (``beta_sessions``, ``beta_mean_pct``, ``beta_p_holm``)."""
    rows: dict[str, dict[str, Any]] = {}
    for s in suggestions:
        if s["action"] not in LEAN:
            continue
        lean = LEAN[s["action"]]
        row: dict[str, Any] = {"action": s["action"]}
        for prefix, field in (("", "excess_pct"), ("beta_", "beta_excess_pct")):
            values = daily_effects(trader, s, ideas, swing, before, field)
            row.update({f"{prefix}sessions": len(values),
                        f"{prefix}mean_pct": round(statistics.fmean(values), 3) if values else None,
                        f"{prefix}p": _p_one_sided(values, lean)})
        rows[s["lesson_id"]] = row
    for prefix in ("", "beta_"):
        tested = sorted(((r[f"{prefix}p"], k) for k, r in rows.items() if r[f"{prefix}p"] is not None))
        m, running = len(tested), 0.0
        for i, (p, k) in enumerate(tested):
            running = max(running, min(1.0, (m - i) * p))
            rows[k][f"{prefix}p_holm"] = round(running, 6)

    def passes(r: dict[str, Any], prefix: str) -> tuple[bool, bool, bool]:
        r.setdefault(f"{prefix}p_holm", None)
        lean = LEAN[r["action"]]
        enough = r[f"{prefix}sessions"] >= TEST["min_sessions"]
        direction = r[f"{prefix}mean_pct"] is not None and r[f"{prefix}mean_pct"] * lean >= TEST["margin_pct"]
        luck = r[f"{prefix}p_holm"] is not None and r[f"{prefix}p_holm"] < TEST["alpha"]
        return enough, direction, luck

    for r in rows.values():
        enough, direction, luck = passes(r, "")
        beta_ok = all(passes(r, "beta_"))
        r["proven"] = enough and direction and luck and beta_ok
        r["reason"] = ("αποδείχθηκε σωστή για μένα" if r["proven"] else
                       f"λίγο δείγμα για μένα ({r['sessions']} συνεδρίες, χρειάζονται {TEST['min_sessions']})"
                       if not enough else "δεν βγαίνει σωστή για μένα" if not direction else
                       "δεν ξεχωρίζει από την τύχη" if not luck else
                       f"σωστή μόνο έναντι SPY: με διόρθωση για το beta δεν περνά ({r['beta_sessions']} συνεδρίες)")
    return rows


def decide(root: Path, session: date) -> dict[str, Any]:
    """Each trader's decision on each of today's proposals (rehearsal until REHEARSAL_UNTIL: nothing reads it)."""
    path = root / ss.OUT / f"suggestions_{session.isoformat()}.json"
    try:
        proposals = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        proposals = ss.suggest(root, session)
    suggestions, _ = ss.load_suggestions(root / "data" / "market_intel.db")
    ideas = ss.load_ideas(root / "data" / "paper_learning.db", root)
    swing = ss.swing_longs(root)
    records = {t: track_record(t, suggestions, ideas, swing, before=session.isoformat()) for t in ss.TRADERS}
    decisions = []
    for row in proposals.get("rows") or []:
        trader = row["agent"]
        made = []
        for p in row["suggestions"]:
            rec = records.get(trader, {}).get(p["lesson_id"]) or {"proven": False, "reason": "χωρίς ιστορικό",
                                                                  "sessions": 0, "mean_pct": None}
            made.append({"lesson_id": p["lesson_id"], "action": p["action"], "text": p["text"],
                         **({"hold_rule": p["hold_rule"]} if "hold_rule" in p else {}),
                         "decision": "follow" if rec["proven"] else "ignore", "reason": rec["reason"],
                         "sessions": rec["sessions"], "mean_pct": rec["mean_pct"]})
        followed = sorted({effect_label(d) for d in made if d["decision"] == "follow"})
        decisions.append({**{k: row[k] for k in ("agent", "ticker", "playbook", "direction")},
                          "decisions": made, "would_change": followed})
    mode = "rehearsal" if session <= REHEARSAL_UNTIL else "rehearsal_until_wired"
    result = {"schema": "ecosystem.trader_advice.v1", "session_date": session.isoformat(), "mode": mode,
              "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"), "test": TEST,
              "proven": {t: sorted(k for k, r in rec.items() if r["proven"]) for t, rec in records.items()},
              "candidates": len(decisions), "followed": sum(1 for d in decisions if d["would_change"]),
              "decisions": decisions,
              "authority": "rehearsal: no trader, gate or order reads this until the live wiring is built after "
                           "period P1 (owner 2026-11-30)"}
    folder = root / OUT
    folder.mkdir(parents=True, exist_ok=True)
    for name in (f"decisions_{session.isoformat()}.json", "decisions_latest.json"):
        (folder / name).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "decisions_latest.md").write_text(render(result), encoding="utf-8")
    return result


def render(result: dict[str, Any]) -> str:
    lines = [f"# Οι traders διαβάζουν τον Sokratis · συνεδρία {result['session_date']} (πρόβα)", "",
             "Κάθε trader ακολουθεί μια πρόταση μόνο αν έχει αποδειχθεί σωστή για τον ίδιο. Πρόβα ως τις 18/12: "
             "τίποτα δεν αλλάζει στις εντολές.", "",
             f"Υποψήφιοι με πρόταση {result['candidates']} · όπου ο trader θα άλλαζε κάτι {result['followed']}.", ""]
    for trader, proven in result["proven"].items():
        lines.append(f"- {trader}: προτάσεις που έχει αποδεχθεί {len(proven)}")
    lines.append("")
    for d in result["decisions"]:
        if not d["would_change"]:
            continue
        lines.append(f"## {d['agent']} · {d['ticker']} · {d['playbook']} ({d['direction']}): {', '.join(d['would_change'])}")
        for item in d["decisions"]:
            if item["decision"] == "follow":
                lines.append(f"- ακολουθώ: {item['text']} ({item['sessions']} συνεδρίες, {item['mean_pct']:+})")
        lines.append("")
    return "\n".join(lines) + "\n"


def evaluate(root: Path) -> dict[str, Any]:
    """Whether the traders' own decisions would have helped. For each rehearsal day, the proposals each trader had
    accepted *before* that session (stored by ``decide``) are applied to that day's ideas with everything known at the
    entry (pre-market gap, results...), as the live wiring will: the ideas he would have skipped against the ones he
    would have kept, the ones he would have ranked higher against the rest, and the hold he would have planned
    against the other - one observation per session."""
    suggestions = {s["lesson_id"]: s for s in ss.load_suggestions(root / "data" / "market_intel.db")[0]}
    ideas = ss.load_ideas(root / "data" / "paper_learning.db", root)
    swing = ss.swing_longs(root)
    by_day: dict[str, list[dict[str, Any]]] = {}
    for idea in ideas:
        by_day.setdefault(idea["session_date"], []).append(idea)
    out: dict[str, Any] = {t: {"avoid": {}, "prefer": {}, "hold": []} for t in ss.TRADERS}
    days_seen = 0
    for path in sorted((root / OUT).glob("decisions_2*.json")):
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        day = result["session_date"]
        days_seen += 1
        for trader in ss.TRADERS:
            accepted = [suggestions[k] for k in result.get("proven", {}).get(trader, []) if k in suggestions]
            if not accepted:
                continue
            for idea in by_day.get(day, []):
                if idea.get("agent") != trader:
                    continue
                hit = {s["action"] for s in accepted
                       if ss.in_scope(idea, s, swing) and ss.condition_state(idea, s) == "met"}
                for action in ("avoid", "prefer"):
                    out[trader][action].setdefault(day, ([], []))[0 if action in hit else 1].append(idea["excess_pct"])
                held = next((s for s in sorted(accepted, key=lambda s: s["action"] != "hold_week")
                             if s["action"] in ("hold_week", "close_same_day")
                             and ss.in_scope(idea, s, swing) and ss.condition_state(idea, s) == "met"), None)
                gain = None if held is None else ss.hold_gain(idea, held)
                if gain is not None:  # the hold of the accepted lesson's own exit rule (code review 2026-12-11)
                    out[trader]["hold"].append((day, gain))
    summary: dict[str, Any] = {}
    for trader, parts in out.items():
        row: dict[str, Any] = {}
        for action in ("avoid", "prefer"):
            diffs = [statistics.fmean(a) - statistics.fmean(b) for a, b in parts[action].values() if a and b]
            row[action] = {"sessions": len(diffs),
                           "acted_minus_rest_pct": round(statistics.fmean(diffs), 3) if diffs else None}
        hold: dict[str, list[float]] = {}
        for day, gain in parts["hold"]:
            hold.setdefault(day, []).append(gain)
        gains = [statistics.fmean(v) for v in hold.values()]
        row["hold"] = {"sessions": len(gains), "gain_pct": round(statistics.fmean(gains), 3) if gains else None}
        summary[trader] = row
    result = {"schema": "ecosystem.trader_advice_eval.v1", "rehearsal_days": days_seen,
              "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"), "traders": summary,
              "reading": "avoid: below 0 means the skipped ideas did worse (right); prefer and hold: above 0 is right"}
    folder = root / OUT
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "evaluation_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The traders decide on Sokratis's proposals (rehearsal until P1 ends).")
    parser.add_argument("command", choices=("decide", "evaluate"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--session-date", default=None)
    args = parser.parse_args(argv)
    if args.command == "decide":
        session = date.fromisoformat(args.session_date) if args.session_date else datetime.now(ss.NEW_YORK).date()
        result = decide(args.root, session)
        print(f"TRADER_ADVICE {result['mode']} followed {result['followed']}/{result['candidates']}; proven "
              + " ".join(f"{t}={len(v)}" for t, v in result["proven"].items()))
    else:
        print(json.dumps(evaluate(args.root)["traders"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
