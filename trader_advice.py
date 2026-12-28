"""The traders read Sokratis's proposals and decide for themselves (owner 2026-11-30): "they take it, read it to learn;
the final decision on every opening and closing is the trader's; this way they acquire character".

Each trader keeps his own record of how every proposal has worked **on his own ideas** (out of sample: only sessions
after the lesson was created; one yardstick: the excess over SPY of a fixed 5-session shadow hold; one observation per
session). He follows a proposal only when it has proved right for him under a test fixed in advance (``TEST``); he
ignores the rest and says why. Yankos and Periklis therefore come to listen to different things - their character.

What following can do, and nothing more: not enter (avoid), rank higher (prefer), keep only the strongest idea of a
strategy that day (one slot), or plan the hold (about a week / the same day - never the same day for a swing long).
A proposal never opens a position the trader would not open, never touches Koulis's limits or Miltos's confirmation.

Rehearsal (owner 2026-11-30: "rehearsal until 18/12, then real"; owner 2026-12-12: the test corrected first, see
``TEST``): the decisions are written and measured but no trader, gate or order reads them. Making them real changes
the traders' code, which the release freeze keeps unchanged until 2026-12-18; Jarvis raises it from 2026-12-19, to be
built with Claude only once the corrected test has proven a proposal, and only for avoid / prefer.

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
# Pre-registered (owner 2026-11-30), corrected (owner 2026-12-12, docs/agent_reviews/2026-12-12/sokratis.md: «κάνε και
# τα 2»): a proposal is proven for a trader with at least 10 independent windows of 5 sessions where it applied to his
# ideas, a mean effect in its own direction of at least 0.5 points, and a one-sided t-test that passes Holm over all
# the trader's distinct proposals (alpha 0.05).
# - Unit: a window of 5 sessions (the hold's length) and, inside it, one value per ticker. Before, each session was one
#   observation: consecutive 5-session holds overlap and the same tickers come back every day, so one basket of ~27
#   stocks counted as 15 independent days (p 1e-8 per session, 0.003 per ticker).
# - Judged on fixed dates: once a month, on the ideas whose hold ended before the 1st (``judgement``), and kept for the
#   month. Before, the test ran every morning and a proposal was proven on any day it happened to pass.
# - Identical proposals (same action, scope, condition and exit rule) are one test in the Holm family, not several.
# - Only ``avoid`` and ``prefer`` (skip / rank) can be followed (``FOLLOWABLE``). A hold or one-slot proposal is still
#   measured but never followed. Since 2026-12-13 (owner: «να γίνουν κι αυτά») each is measured as following it would
#   act: a week hold against the hold it replaces (``ss.versus``: the same day, or the month for week_vs_month; never
#   the same day for a swing long), one slot as the ideas after the strategy's first that day against the first.
# - Compared with its like (owner 2026-12-28, «Ναι, διόρθωσέ τη», RULES_REVIEW section 52; version 3): a lesson about a
#   company's results is compared only with companies that also announced that week (``ss.comparable``). Decided after
#   seeing the data to 2026-12-18; the sample, margin and correction did not change.
TEST = {"version": 3, "min_windows": 10, "window_sessions": 5, "margin_pct": 0.5, "alpha": 0.05, "correction": "holm",
        "unit": "ticker within a 5-session window", "judged": "monthly, on holds ended before the 1st",
        "results_lessons": "against ideas of a results week only", "followable": ["avoid", "prefer"]}
FOLLOWABLE = frozenset(TEST["followable"])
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


def windows_of(ideas: list[dict[str, Any]]) -> dict[str, int]:
    """Each session's window of ``window_sessions`` consecutive sessions, counted from the first session in the ledger
    (the same windows on every run: the ledger only grows at its end)."""
    sessions = sorted({i["session_date"] for i in ideas})
    return {day: n // TEST["window_sessions"] for n, day in enumerate(sessions)}


def _ticker_means(values: list[tuple[str, float]]) -> list[float]:
    by: dict[str, list[float]] = {}
    for ticker, value in values:
        by.setdefault(ticker, []).append(value)
    return [statistics.fmean(v) for v in by.values()]


def window_effects(trader: str, suggestion: dict[str, Any], ideas: list[dict[str, Any]], swing: set[str],
                   before: str | None = None, field: str = "excess_pct",
                   windows: dict[str, int] | None = None) -> tuple[list[float], int]:
    """(one number per window for this proposal on this trader's ideas, how many sessions they cover), out of sample
    (sessions after the lesson was created) and, with ``before``, only holds that ended before it (``hold_exit_date``:
    no hold that closed later is read, even on a rerun for a past day). Inside a window each ticker counts once."""
    windows = windows if windows is not None else windows_of(ideas)
    mine = [i for i in ideas if i.get("agent") == trader and i["session_date"] > suggestion["created"]
            and i.get(field) is not None
            and (before is None or (i["session_date"] < before and i.get("hold_exit_date") is not None
                                    and str(i["hold_exit_date"]) < before))]
    action = suggestion["action"]
    by: dict[int, tuple[list[tuple[str, float]], list[tuple[str, float]]]] = {}
    sessions: set[str] = set()
    for idea in mine:
        ticker = str(idea.get("ticker") or idea.get("record_id"))
        key = windows.get(idea["session_date"])
        if key is None:
            continue
        if action == "one_slot":
            continue  # measured per session below: the first idea of the strategy against the others
        if not ss.in_scope(idea, suggestion, swing):
            continue
        state = ss.condition_state(idea, suggestion)
        if state == "unknown":
            continue  # unknown stays unknown: in neither group
        if action in ("hold_week", "close_same_day"):
            # the hold of the lesson's own exit rule (code review 2026-12-11), unknown while pending
            ended = ss.hold_last_exit(idea, suggestion)  # both holds compared ended before the date
            if before is not None and (ended is None or ended >= before):
                continue
            if state == "met" and (gain := ss.hold_gain(idea, suggestion, field)) is not None:
                by.setdefault(key, ([], []))[0].append((ticker, gain))
                sessions.add(idea["session_date"])
            continue
        if not ss.comparable(idea, suggestion):
            continue  # a results lesson: a company without results that week is no comparison
        by.setdefault(key, ([], []))[0 if state == "met" else 1].append((ticker, idea[field]))
        sessions.add(idea["session_date"])
    if action == "one_slot":
        by, sessions = _one_slot(suggestion, mine, swing, field, windows)
    out = []
    for key in sorted(by):
        flagged, rest = (_ticker_means(side) for side in by[key])
        if action in ("hold_week", "close_same_day"):
            if flagged:
                out.append(statistics.fmean(flagged))
        elif flagged and rest:
            out.append(statistics.fmean(flagged) - statistics.fmean(rest))
    return out, len(sessions)


def _one_slot(suggestion: dict[str, Any], mine: list[dict[str, Any]], swing: set[str], field: str,
              windows: dict[str, int]) -> tuple[dict[int, tuple[list[tuple[str, float]], list[tuple[str, float]]]],
                                                set[str]]:
    """"Keep only the strongest idea of the strategy that day" (owner 2026-12-12), as following it would: each session
    with at least two ideas of the strategy, the ideas after the first (``flagged``: the ones it would drop) against
    the first (``rest``: the one it keeps), strongest by ``signal_score``. Each ticker once a session (its best
    score, its mean result); a session with an idea of unknown score is left out (unknown stays unknown)."""
    per_day: dict[str, dict[str, tuple[list[float], list[float]]]] = {}
    unknown: set[str] = set()
    for idea in mine:
        if not ss.in_scope(idea, suggestion, swing):
            continue
        score = idea.get("signal_score")
        if score is None:
            unknown.add(idea["session_date"])
            continue
        ticker = str(idea.get("ticker") or idea.get("record_id"))
        scores, values = per_day.setdefault(idea["session_date"], {}).setdefault(ticker, ([], []))
        scores.append(float(score))
        values.append(idea[field])
    by: dict[int, tuple[list[tuple[str, float]], list[tuple[str, float]]]] = {}
    sessions: set[str] = set()
    for day, tickers in per_day.items():
        if day in unknown or len(tickers) < 2 or (key := windows.get(day)) is None:
            continue
        ranked = sorted(tickers.items(), key=lambda kv: (-max(kv[1][0]), kv[0]))
        dropped, kept = by.setdefault(key, ([], []))
        kept.append((ranked[0][0], statistics.fmean(ranked[0][1][1])))
        dropped.extend((ticker, statistics.fmean(v[1])) for ticker, v in ranked[1:])
        sessions.add(day)
    return by, sessions


def _same_test(suggestion: dict[str, Any]) -> str:
    """Identical proposals are one test (33 duplicate groups on 2026-12-12, e.g. results_entry drift5 and drift20)."""
    return json.dumps([suggestion["action"], suggestion["scope"], suggestion["condition"], ss.hold_rule(suggestion)],
                      sort_keys=True)


def track_record(trader: str, suggestions: list[dict[str, Any]], ideas: list[dict[str, Any]], swing: set[str],
                 before: str | None = None) -> dict[str, dict[str, Any]]:
    """{lesson_id: {windows, sessions, mean_pct, p, p_holm, passes_test, followable, proven, reason, beta_*}} for this
    trader. Proven only when the test passes on the excess over SPY and again beta-adjusted, for a followable action."""
    windows = windows_of(ideas)
    tests: dict[str, dict[str, Any]] = {}
    members: dict[str, list[str]] = {}
    for s in suggestions:
        if s["action"] not in LEAN:
            continue
        key = _same_test(s)
        members.setdefault(key, []).append(s["lesson_id"])
        if key in tests:
            continue
        lean = LEAN[s["action"]]
        row: dict[str, Any] = {"action": s["action"]}
        for prefix, field in (("", "excess_pct"), ("beta_", "beta_excess_pct")):
            values, sessions = window_effects(trader, s, ideas, swing, before, field, windows)
            row.update({f"{prefix}windows": len(values), f"{prefix}sessions": sessions,
                        f"{prefix}mean_pct": round(statistics.fmean(values), 3) if values else None,
                        f"{prefix}p": _p_one_sided(values, lean)})
        tests[key] = row
    for prefix in ("", "beta_"):
        tested = sorted(((r[f"{prefix}p"], k) for k, r in tests.items() if r[f"{prefix}p"] is not None))
        m, running = len(tested), 0.0
        for i, (p, k) in enumerate(tested):
            running = max(running, min(1.0, (m - i) * p))
            tests[k][f"{prefix}p_holm"] = round(running, 6)

    def passes(r: dict[str, Any], prefix: str) -> tuple[bool, bool, bool]:
        r.setdefault(f"{prefix}p_holm", None)
        lean = LEAN[r["action"]]
        enough = r[f"{prefix}windows"] >= TEST["min_windows"]
        direction = r[f"{prefix}mean_pct"] is not None and r[f"{prefix}mean_pct"] * lean >= TEST["margin_pct"]
        luck = r[f"{prefix}p_holm"] is not None and r[f"{prefix}p_holm"] < TEST["alpha"]
        return enough, direction, luck

    rows: dict[str, dict[str, Any]] = {}
    for key, r in tests.items():
        enough, direction, luck = passes(r, "")
        beta_ok = all(passes(r, "beta_"))
        r["followable"] = r["action"] in FOLLOWABLE
        r["passes_test"] = enough and direction and luck and beta_ok
        r["proven"] = r["passes_test"] and r["followable"]
        r["reason"] = ("αποδείχθηκε σωστή για μένα" if r["proven"] else
                       "μετριέται μόνο: πρόταση κράτησης ή μίας θέσης δεν ακολουθείται (ιδιοκτήτης 2026-12-12)"
                       if not r["followable"] else
                       f"λίγο δείγμα για μένα ({r['windows']} ανεξάρτητα πενθήμερα, χρειάζονται {TEST['min_windows']})"
                       if not enough else "δεν βγαίνει σωστή για μένα" if not direction else
                       "δεν ξεχωρίζει από την τύχη" if not luck else
                       f"σωστή μόνο έναντι SPY: με διόρθωση για το beta δεν περνά ({r['beta_windows']} πενθήμερα)")
        r["same_test_as"] = len(members[key])
        for lesson_id in members[key]:
            rows[lesson_id] = dict(r)
    return rows


def judgement_day(session: date) -> date:
    """The fixed date the test is judged on for this session: the 1st of its month (holds ended before it)."""
    return session.replace(day=1)


def judgement(root: Path, session: date) -> dict[str, Any]:
    """The month's judgement, made once and kept (``judgement_<YYYY-MM>.json``): every decision of the month reads it,
    so a proposal is not re-tested every morning. A file made under another version of the test is made again."""
    day = judgement_day(session)
    path = root / OUT / f"judgement_{day.strftime('%Y-%m')}.json"
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        if stored.get("test") == TEST:
            return stored
    except (OSError, ValueError):
        pass
    suggestions, _ = ss.load_suggestions(root / "data" / "market_intel.db")
    ideas = ss.load_ideas(root / "data" / "paper_learning.db", root)
    swing = ss.swing_longs(root)
    records = {t: track_record(t, suggestions, ideas, swing, before=day.isoformat()) for t in ss.TRADERS}
    # no proposals or no matured ideas read (a locked or missing database, a bad nightly on the 1st): judged as
    # nothing proven today, and not kept, so the next morning judges the month again (code review 2026-12-13 R2)
    incomplete = not suggestions or not ideas
    result = {"schema": "ecosystem.trader_advice_judgement.v1", "judged_on": day.isoformat(),
              "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"), "test": TEST,
              "incomplete": incomplete, "records": records,
              "proven": {t: sorted(k for k, r in rec.items() if r["proven"]) for t, rec in records.items()}}
    if incomplete:
        return result
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def decide(root: Path, session: date) -> dict[str, Any]:
    """Each trader's decision on each of today's proposals, on the month's fixed judgement (rehearsal: nothing reads
    it until the live wiring is built)."""
    path = root / ss.OUT / f"suggestions_{session.isoformat()}.json"
    try:
        proposals = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        proposals = ss.suggest(root, session)
    judged = judgement(root, session)
    records = judged["records"]
    decisions = []
    for row in proposals.get("rows") or []:
        trader = row["agent"]
        made = []
        for p in row["suggestions"]:
            rec = records.get(trader, {}).get(p["lesson_id"]) or {"proven": False, "reason": "χωρίς ιστορικό",
                                                                  "windows": 0, "sessions": 0, "mean_pct": None}
            made.append({"lesson_id": p["lesson_id"], "action": p["action"], "text": p["text"],
                         **({"hold_rule": p["hold_rule"]} if "hold_rule" in p else {}),
                         "decision": "follow" if rec["proven"] else "ignore", "reason": rec["reason"],
                         "windows": rec["windows"], "sessions": rec["sessions"], "mean_pct": rec["mean_pct"]})
        followed = sorted({effect_label(d) for d in made if d["decision"] == "follow"})
        decisions.append({**{k: row[k] for k in ("agent", "ticker", "playbook", "direction")},
                          "decisions": made, "would_change": followed})
    mode = "rehearsal" if session <= REHEARSAL_UNTIL else "rehearsal_until_wired"
    result = {"schema": "ecosystem.trader_advice.v1", "session_date": session.isoformat(), "mode": mode,
              "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"), "test": TEST,
              "judged_on": judged["judged_on"], "proven": judged["proven"],
              "candidates": len(decisions), "followed": sum(1 for d in decisions if d["would_change"]),
              "decisions": decisions,
              "authority": "rehearsal: no trader, gate or order reads this until the live wiring is built, after the "
                           "corrected test has judged (owner 2026-11-30, 2026-12-12)"}
    folder = root / OUT
    folder.mkdir(parents=True, exist_ok=True)
    for name in (f"decisions_{session.isoformat()}.json", "decisions_latest.json"):
        (folder / name).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "decisions_latest.md").write_text(render(result), encoding="utf-8")
    return result


def render(result: dict[str, Any]) -> str:
    lines = [f"# Οι traders διαβάζουν τον Sokratis · συνεδρία {result['session_date']} (πρόβα)", "",
             "Κάθε trader ακολουθεί μια πρόταση «απόφυγε» ή «προτίμησε» μόνο αν έχει αποδειχθεί σωστή για τον ίδιο "
             f"(κρίση της {result.get('judged_on', '?')}, ανεξάρτητα πενθήμερα ανά μετοχή). Πρόβα: τίποτα δεν "
             "αλλάζει στις εντολές.", "",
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
                lines.append(f"- ακολουθώ: {item['text']} ({item['windows']} πενθήμερα, {item['mean_pct']:+})")
        lines.append("")
    return "\n".join(lines) + "\n"


def evaluate(root: Path) -> dict[str, Any]:
    """Whether the traders' own decisions would have helped. For each rehearsal day, the proposals each trader had
    accepted *before* that session (stored by ``decide``) are applied to that day's ideas with everything known at the
    entry (pre-market gap, results...), as the live wiring will: the ideas he would have skipped against the ones he
    would have kept, the ones he would have ranked higher against the rest, and the hold he would have planned
    against the other - one observation per session. Skipped and ranked ideas are compared with their like
    (``ss.fair_days``)."""
    suggestions = {s["lesson_id"]: s for s in ss.load_suggestions(root / "data" / "market_intel.db")[0]}
    ideas = ss.load_ideas(root / "data" / "paper_learning.db", root)
    swing = ss.swing_longs(root)
    by_day: dict[str, list[dict[str, Any]]] = {}
    for idea in ideas:
        by_day.setdefault(idea["session_date"], []).append(idea)
    out: dict[str, Any] = {t: {"avoid": ([], []), "prefer": ([], []), "hold": []} for t in ss.TRADERS}
    days_seen = 0
    for path in sorted((root / OUT).glob("decisions_2*.json")):
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        day = result["session_date"]
        if date.fromisoformat(day).weekday() >= 5:
            continue  # a weekend decision has no session of its own (the morning pass also runs on Saturdays)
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
                    out[trader][action][0 if action in hit else 1].append(idea)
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
            diffs = list(ss.fair_days(*parts[action])[0].values())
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
