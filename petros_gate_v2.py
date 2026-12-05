"""Petros's gate to the traders rebuilt from Giannis v2, in shadow next to today's gate. No readiness, order or
verdict changes.

Owner 2026-12-04 («ναι, φτιάξε την πύλη του Petros από το v2 σε shadow», RULES_REVIEW section 19). Today only Petros's
candidate / manual_review names are ``execution_ready`` (score >= 6.25 from Giannis's score minus penalties, not High
risk, common stock); this autumn they did worse than the names the gate blocked, and the gate passes only Giannis's Core
and Selective. Over five years Giannis v2 orders far more strongly than the gate's score (section 18).

**The v2 gate (pre-registered 2026-12-04, before any value was recorded).** A name passes when its Giannis v2 score
(``giannis_v2``) is in the top ``TOP_SHARE`` of the run's names with a known v2, it is not High risk and it is a common
stock - the same two conditions as today. A name without a known v2 is unknown, in neither group. Petros writes
``petros_gate_v2`` (passes, v2 score and rank, today's gate) on every decision; ``research_readiness`` is untouched.

**The test.** From the first night with the v2 gate (``SINCE``), per entry session (the first session that opens after
the run started): the mean ``HORIZON``-session excess over SPY of the names the v2 gate passes, of the names today's
gate passes, and of the names the v2 gate blocks; a session counts with at least ``MIN_GROUP`` names in each group.
Judged once, at ``JUDGE_AT`` sessions with whole windows: the mean of (v2 gate - today's gate) at least ``MARGIN``
points with its 95% interval above 0 (circular blocks of ``HORIZON`` sessions; the windows overlap), and the v2 gate's
passes above its blocked names. By ``DEADLINE`` without the sample the verdict says so. The first final verdict is
locked (``shadow_verdict_lock``); Jarvis raises every final verdict. Making the v2 gate the real one is the owner's
decision, with tests and after the measurement period P1 (``fundamental_research_packet`` is a release-manifest file).
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import statistics
from typing import Any, Iterable

import fundamental_factors
import giannis_v2

ROOT = Path(__file__).resolve().parent
TOP_SHARE = 0.40
SINCE = date(2026, 12, 5)
HORIZON = giannis_v2.HORIZON
JUDGE_AT = 40
MIN_GROUP = 30
MARGIN = 0.5
DEADLINE = date(2027, 4, 30)
PASSED = "v2 gate did better"
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση μία φορά, στις {JUDGE_AT} συνεδρίες εισόδου με ολόκληρο παράθυρο "
                            f"{HORIZON} συνεδριών, ή στις {DEADLINE.isoformat()})",
              "deadline_insufficient": "έφτασε η προθεσμία χωρίς αρκετό δείγμα (απόφαση του ιδιοκτήτη)",
              PASSED: "η πύλη από το v2 διάλεξε καλύτερα από τη σημερινή",
              "no clear gain": "καμία σαφής βελτίωση από την πύλη του v2"}


def annotate(rows: list[dict[str, Any]], giannis_rows: list[dict[str, Any]]) -> int:
    """Shadow: ``petros_gate_v2`` on every Petros decision of one run; returns how many have a known v2."""
    scores = {str(g.get("ticker") or "").upper(): (g.get("giannis_v2") or {}).get("score") for g in giannis_rows}
    values = [scores.get(str(r.get("ticker") or "").upper()) for r in rows]
    ranks = fundamental_factors.percentiles(values)
    for row, score, rank in zip(rows, values, ranks):
        eligible = str(row.get("risk_level") or "") != "High" and str(row.get("instrument_type") or "") == "common"
        row["petros_gate_v2"] = {
            "passes": None if rank is None else bool(rank >= 1 - TOP_SHARE and eligible),
            "v2_score": score, "v2_rank_pct": None if rank is None else round(rank, 4),
            "today_gate": bool((row.get("research_readiness") or {}).get("execution_ready"))}
    return sum(r is not None for r in ranks)


def entries(runs_dir: Path, frames: Any) -> list[tuple[str, list[dict[str, Any]]]]:
    return giannis_v2.archived_entries(
        runs_dir, frames, "petros_review_latest.json", lambda row: isinstance(row.get("petros_gate_v2"), dict),
        lambda row: {"v2_gate": (row.get("petros_gate_v2") or {}).get("passes"),
                     "live_gate": bool((row.get("research_readiness") or {}).get("execution_ready"))})


def session_stats(found: Iterable[tuple[str, list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    out = []
    for session, items in found:
        known = [i for i in items if i.get("excess") is not None]
        groups = {"v2_pass": [i["excess"] for i in known if i.get("v2_gate") is True],
                  "v2_blocked": [i["excess"] for i in known if i.get("v2_gate") is False],
                  "live_pass": [i["excess"] for i in known if i.get("live_gate") is True]}
        if min(len(v) for v in groups.values()) < MIN_GROUP:
            continue
        out.append({"session": session, **{k: round(statistics.fmean(v), 3) for k, v in groups.items()},
                    **{f"n_{k}": len(v) for k, v in groups.items()}})
    return sorted(out, key=lambda s: s["session"])


def judge(stats: list[dict[str, Any]], today: date | None = None) -> dict[str, Any]:
    counted = [s for s in stats if s["session"] >= SINCE.isoformat()]

    def mean(rows: list[dict[str, Any]], key: str) -> float | None:
        return round(statistics.fmean(r[key] for r in rows), 3) if rows else None

    seen = {"sessions": len(counted), "before_since": len(stats) - len(counted),
            "v2_pass_mean": mean(counted, "v2_pass"), "live_pass_mean": mean(counted, "live_pass"),
            "v2_blocked_mean": mean(counted, "v2_blocked")}
    if len(counted) < JUDGE_AT:
        verdict = "deadline_insufficient" if today is not None and today >= DEADLINE else "collecting"
        return {**seen, "judged": None, "verdict": verdict}
    first = counted[:JUDGE_AT]
    diffs = [s["v2_pass"] - s["live_pass"] for s in first]
    judged = {"sessions": len(first), "through": first[-1]["session"], "v2_pass_mean": mean(first, "v2_pass"),
              "live_pass_mean": mean(first, "live_pass"), "v2_blocked_mean": mean(first, "v2_blocked"),
              "difference_mean": round(statistics.fmean(diffs), 3), "ci_95": giannis_v2._block_ci(diffs)}
    passed = (judged["difference_mean"] >= MARGIN and judged["ci_95"] is not None and judged["ci_95"][0] > 0
              and judged["v2_pass_mean"] > judged["v2_blocked_mean"])
    return {**seen, "judged": judged, "verdict": PASSED if passed else "no clear gain"}


def render(result: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    j = result.get("judged") or {}
    lines = ["# Η πύλη του Petros από το Giannis v2 (shadow), δίπλα στη σημερινή", "",
             "Ο ιδιοκτήτης (4/12): «φτιάξε την πύλη του Petros από το v2 σε shadow». Τίποτα δεν αλλάζει στην ετοιμότητα, "
             "στις ετυμηγορίες ή στις εντολές.", "",
             f"Περνά: το κορυφαίο {int(TOP_SHARE * 100)}% του run κατά Giannis v2, όχι High ρίσκο, κοινή μετοχή· χωρίς "
             "γνωστό v2, άγνωστο.", "",
             f"Συμπέρασμα: **{VERDICT_GR.get(result['verdict'], result['verdict'])}**. Τεστ: μέση υπέρβαση SPY σε "
             f"{HORIZON} συνεδρίες όσων περνά η πύλη του v2 μείον όσων περνά η σημερινή ≥ {MARGIN} μονάδες με 95% "
             f"διάστημα πάνω από 0, και όσα περνά το v2 καλύτερα από όσα μπλοκάρει· από {SINCE.isoformat()}.", "",
             f"- Συνεδρίες με ολόκληρο παράθυρο: {result['sessions']} (πριν την καταγραφή {result['before_since']}).",
             f"- Μέση υπέρβαση: περνά το v2 {v(result['v2_pass_mean'])} · περνά η σημερινή {v(result['live_pass_mean'])} · "
             f"μπλοκάρει το v2 {v(result['v2_blocked_mean'])}."]
    if result.get("lock"):
        lines.append(f"- Ετυμηγορία κλειδωμένη από {str(result['lock'].get('locked_at'))[:10]} (σήμερα τα δεδομένα θα "
                     f"έλεγαν: {VERDICT_GR.get(result.get('verdict_today'), v(result.get('verdict_today')))}).")
    if j:
        lines.append(f"- Κρίθηκε ως {j['through']} σε {j['sessions']} συνεδρίες: v2 {j['v2_pass_mean']} · σημερινή "
                     f"{j['live_pass_mean']} · διαφορά {j['difference_mean']} · 95% {v(j['ci_95'])}.")
    lines += ["", f"Μια συνεδρία μετρά με τουλάχιστον {MIN_GROUP} ονόματα σε κάθε ομάδα. Άγνωστο μένει άγνωστο."]
    return "\n".join(lines) + "\n"


def run(root: Path, frames: Any, *, write: bool = True, today: date | None = None) -> dict[str, Any]:
    import shadow_verdict_lock

    stats = session_stats(entries(root / "output" / "runs", frames))
    judged = judge(stats, today=today or datetime.now(giannis_v2.NEW_YORK).date())
    held = shadow_verdict_lock.apply(root, "petros_gate_v2", judged["verdict"], judged["judged"],
                                     final={PASSED, "no clear gain", "deadline_insufficient"},
                                     deadline=DEADLINE.isoformat(), write=write)
    result = {"schema": "ecosystem.petros_gate_v2_shadow.v1", "since": SINCE.isoformat(), "horizon": HORIZON,
              "top_share": TOP_SHARE, "judge_at": JUDGE_AT, "deadline": DEADLINE.isoformat(), "sessions_detail": stats,
              **judged, "verdict": held["verdict"], "judged": held["judged"], "verdict_today": held["today"],
              "lock": held["lock"], "active_decisions_changed": False}
    if write:
        out = root / "output" / "strategy_lab"
        out.mkdir(parents=True, exist_ok=True)
        (out / "petros_gate_v2_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                        encoding="utf-8")
        (out / "petros_gate_v2_latest.md").write_text(render(result), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    import holding_shadow as hs

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    result = run(args.root, hs.store_frames(args.root / "data" / "price_history"))
    print(json.dumps({"sessions": result["sessions"], "verdict": result["verdict"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
