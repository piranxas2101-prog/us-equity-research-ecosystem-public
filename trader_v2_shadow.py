"""The traders' live candidates against Giannis v2, in shadow. No filter, playbook, order or limit changes.

Owner 2026-12-04 («Υποψήφια × v2», RULES_REVIEW section 22). Over five years (``trader_v2_lab.py``) short signals on
companies in the bottom 40% of Giannis v2 did better than the other shorts (+2.25 points at 20 sessions, 5/5 years);
for longs the top 40% added little. This measures the same split on the traders' own candidates, night by night:

* every candidate of Yankos and Periklis on the board decided before an entry session
  (``reentry_shadow.board_reader``, the compact cache) takes its company's v2 rank in that night's Giannis run - v2
  computed from the archived row the way ``giannis_v2`` does (rule score, long_quality, avoid, Piotroski; unknown
  when fewer than three parts are known) - and its ``HORIZON``-session excess over SPY in its own direction (open of
  the entry session to the close, the same window as the other shadows);
* per session: for shorts, the mean of the bottom ``TOP`` minus the rest; for longs, the top ``TOP`` minus the rest;
  a side counts that day with at least ``MIN_GROUP`` candidates in each group.

**The test (pre-registered 2026-12-04).** The short side is the registered one (the five-year finding); the long side
is judged the same way as information. Each is judged once, at ``JUDGE_AT`` sessions from ``SINCE``: mean >= ``MARGIN``
points with its 95% interval (circular blocks of ``HORIZON`` sessions) above 0. By ``DEADLINE`` without the sample the
verdict says so; the first final verdict is locked (``shadow_verdict_lock``). Jarvis raises every final verdict; a
filter in the traders (release-manifest files) is the owner's decision, after the measurement period P1.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import statistics
from typing import Any, Callable, Iterable

import fundamental_factors
import giannis_v2

ROOT = Path(__file__).resolve().parent
TOP = 0.40
HORIZON = giannis_v2.HORIZON
SINCE = date(2026, 12, 5)
JUDGE_AT = 40
MIN_GROUP = 10
MARGIN = 0.5
DEADLINE = date(2027, 4, 30)
PASSED = "v2 split did better"
SIDES = ("short", "long")
AGENTS = ("yankos", "periklis")
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση μία φορά, στις {JUDGE_AT} συνεδρίες από {SINCE.isoformat()} ή "
                            f"στις {DEADLINE.isoformat()})",
              "deadline_insufficient": "έφτασε η προθεσμία χωρίς αρκετό δείγμα (απόφαση του ιδιοκτήτη)",
              PASSED: "ο διαχωρισμός με το v2 πήγε καλύτερα", "no clear gain": "καμία σαφής διαφορά"}
Frames = Callable[[str], Any]
BoardFor = Callable[[date, date], Any]


def ranks_from(giannis_rows: list[dict[str, Any]]) -> dict[str, float]:
    """Each ticker's v2 percentile in one archived Giannis run (computed from its row, as giannis_v2 does)."""
    scores = giannis_v2.v2_scores([giannis_v2.parts(row) for row in giannis_rows])
    ranks = fundamental_factors.percentiles(scores)
    return {str(row.get("ticker") or "").upper(): rank for row, rank in zip(giannis_rows, ranks) if rank is not None}


def candidates(giannis_rows: list[dict[str, Any]], board: dict[str, Any], *, frames: Frames, session: date,
               end: date) -> list[dict[str, Any]]:
    import pandas as pd

    ranks = ranks_from(giannis_rows)
    spy = frames("SPY")
    s0, s1 = pd.Timestamp(session), pd.Timestamp(end)
    if spy is None or s0 not in spy.index or s1 not in spy.index:
        return []
    bench = float(spy["Close"].loc[s1]) / float(spy["Open"].loc[s0]) - 1
    out = []
    for agent in AGENTS:
        for ticker, rows in ((board or {}).get(agent) or {}).items():
            for row in rows or []:
                direction = row.get("trade_direction")
                if row.get("signal_verdict") != "candidate" or direction not in SIDES:
                    continue
                frame = frames(str(ticker))
                excess = None
                if frame is not None and s0 in frame.index and s1 in frame.index:
                    o = float(frame["Open"].loc[s0])
                    if o > 0:
                        move = float(frame["Close"].loc[s1]) / o - 1 - bench
                        excess = round((move if direction == "long" else -move) * 100, 4)
                out.append({"agent": agent, "ticker": str(ticker).upper(), "playbook": row.get("playbook_name"),
                            "direction": direction, "v2_rank": ranks.get(str(ticker).upper()), "excess": excess})
    return out


def session_stats(found: Iterable[tuple[str, list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    out = []
    for session, items in found:
        row: dict[str, Any] = {"session": session}
        for side in SIDES:
            # review 2026-12-04: one stock picked by several playbooks or by both traders is one trade that day
            seen: set[str] = set()
            known = []
            for i in items:
                if i["direction"] == side and i.get("v2_rank") is not None and i.get("excess") is not None                         and i["ticker"] not in seen:
                    seen.add(i["ticker"])
                    known.append(i)
            good = [i["excess"] for i in known if (i["v2_rank"] < TOP if side == "short" else i["v2_rank"] >= 1 - TOP)]
            rest = [i["excess"] for i in known if (i["v2_rank"] >= TOP if side == "short" else i["v2_rank"] < 1 - TOP)]
            row[side] = (round(statistics.fmean(good) - statistics.fmean(rest), 3)
                         if len(good) >= MIN_GROUP and len(rest) >= MIN_GROUP else None)
            row[f"n_{side}"] = len(known)
        out.append(row)
    return out


def judge(stats: list[dict[str, Any]], today: date | None = None) -> dict[str, Any]:
    sides = {}
    for side in SIDES:
        counted = [s for s in stats if s["session"] >= SINCE.isoformat() and s.get(side) is not None]
        before = [s[side] for s in stats if s["session"] < SINCE.isoformat() and s.get(side) is not None]
        cell: dict[str, Any] = {"sessions": len(counted),
                                "mean": round(statistics.fmean(s[side] for s in counted), 3) if counted else None,
                                "before_since_sessions": len(before),
                                "before_since_mean": round(statistics.fmean(before), 3) if before else None}
        if len(counted) < JUDGE_AT:
            cell.update(judged=None, verdict="deadline_insufficient" if today is not None and today >= DEADLINE
                        else "collecting")
        else:
            first = [s[side] for s in counted[:JUDGE_AT]]
            judged = {"sessions": JUDGE_AT, "through": counted[JUDGE_AT - 1]["session"],
                      "mean": round(statistics.fmean(first), 3), "ci_95": giannis_v2._block_ci(first)}
            passed = judged["mean"] >= MARGIN and judged["ci_95"] is not None and judged["ci_95"][0] > 0
            cell.update(judged=judged, verdict=PASSED if passed else "no clear gain")
        sides[side] = cell
    return {"sides": sides, "verdict": sides["short"]["verdict"], "judged": sides["short"]["judged"]}


def entries(runs_dir: Path, frames: Frames, board_for: BoardFor) -> list[tuple[str, list[dict[str, Any]]]]:
    spy = frames("SPY")
    if spy is None or not len(spy):
        return []
    sessions = list(spy.index.date)
    out = []
    for session, path in sorted(giannis_v2.session_runs(runs_dir, sessions, "giannis_rule_based_latest.json").items()):
        k = sessions.index(session)
        if k == 0 or k + HORIZON - 1 >= len(sessions):
            continue
        board = board_for(sessions[k - 1], session)
        if not board:
            continue  # no board that night: unknown, not counted
        try:
            rows = json.loads(path.read_text(encoding="utf-8")).get("results") or []
        except (OSError, ValueError):
            continue
        out.append((session.isoformat(), candidates(rows, board, frames=frames, session=session,
                                                    end=sessions[k + HORIZON - 1])))
    return out


def render(result: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    names = {"short": "short: χειρότερο 40% του v2 μείον τα υπόλοιπα (κρίνεται)",
             "long": "long: κορυφαίο 40% του v2 μείον τα υπόλοιπα (πληροφορία)"}
    lines = ["# Τα υποψήφια των traders απέναντι στο Giannis v2 (shadow)", "",
             "Ο ιδιοκτήτης (4/12): «Υποψήφια × v2». Στα πέντε χρόνια τα short σε εταιρείες με χαμηλό v2 πήγαν καλύτερα. "
             "Εδώ μετριέται το ίδιο στα ζωντανά υποψήφια του Yankos και του Periklis. Κανένα φίλτρο, καμία εντολή δεν "
             "αλλάζει.", "",
             f"Συμπέρασμα (short): **{VERDICT_GR.get(result['verdict'], result['verdict'])}**. Τεστ: μέση διαφορά "
             f"υπέρβασης SPY σε {HORIZON} συνεδρίες ≥ {MARGIN} μονάδες με 95% διάστημα πάνω από 0, μία φορά, στις "
             f"{JUDGE_AT} συνεδρίες από {SINCE.isoformat()}.", ""]
    for side in SIDES:
        c = result["sides"][side]
        lines.append(f"- {names[side]}: συνεδρίες {c['sessions']} · μέσο {v(c['mean'])} · πριν την καταγραφή "
                     f"{c['before_since_sessions']} συνεδρίες, μέσο {v(c['before_since_mean'])} · "
                     f"{VERDICT_GR.get(c['verdict'], c['verdict'])}")
        if c.get("judged"):
            j = c["judged"]
            lines.append(f"  - κρίθηκε ως {j['through']}: μέσο {j['mean']} · 95% {v(j['ci_95'])}")
    if result.get("lock"):
        lines.append(f"- Ετυμηγορία κλειδωμένη από {str(result['lock'].get('locked_at'))[:10]}.")
    lines += ["", f"Μια συνεδρία μετρά με τουλάχιστον {MIN_GROUP} υποψήφια σε κάθε ομάδα. Υποψήφιο χωρίς γνωστό v2 ή "
                  "χωρίς μπάρες μένει έξω."]
    return "\n".join(lines) + "\n"


def run(root: Path, frames: Frames, *, board_for: BoardFor | None = None, today: date | None = None,
        write: bool = True) -> dict[str, Any]:
    import reentry_shadow as rs
    import shadow_verdict_lock

    board_for = board_for or rs.board_reader(root / "output" / "runs", root / "cache" / "reentry_boards")
    stats = session_stats(entries(root / "output" / "runs", frames, board_for))
    judged = judge(stats, today=today or datetime.now(giannis_v2.NEW_YORK).date())
    held = shadow_verdict_lock.apply(root, "trader_v2_short", judged["verdict"], judged["judged"],
                                     final={PASSED, "no clear gain", "deadline_insufficient"},
                                     deadline=DEADLINE.isoformat(), write=write)
    result = {"schema": "ecosystem.trader_v2_shadow.v1", "since": SINCE.isoformat(), "horizon": HORIZON, "top": TOP,
              "judge_at": JUDGE_AT, "deadline": DEADLINE.isoformat(), "sessions_detail": stats, **judged,
              "verdict": held["verdict"], "judged": held["judged"], "verdict_today": held["today"],
              "lock": held["lock"], "active_decisions_changed": False}
    if write:
        out = root / "output" / "strategy_lab"
        out.mkdir(parents=True, exist_ok=True)
        (out / "trader_v2_shadow_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                          encoding="utf-8")
        (out / "trader_v2_shadow_latest.md").write_text(render(result), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    import holding_shadow as hs

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    result = run(args.root, hs.store_frames(args.root / "data" / "price_history"))
    print(json.dumps({"verdict": result["verdict"], "short_sessions": result["sides"]["short"]["sessions"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
