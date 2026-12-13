"""Petros's gate with candidates only, in shadow next to today's gate. No verdict, readiness or order changes.

Owner 2026-12-14 («καντα», on the proposals of docs/agent_reviews/2026-12-12/petros.md; RULES_REVIEW section 39).
Today's gate passes ``candidate`` and ``manual_review`` (``research_readiness.execution_ready``); about 95% of what it
passes is ``manual_review``. The variant passes the ``candidate`` names only.

The review proposed two more variants: a positive free cash flow, and no ``manual_review`` with Medium risk. Counted on
the archive before any test, they remove almost nothing from today's gate (the names without a positive free cash flow
are 0-7 a night out of about 370; Medium risk passed 3 times in about 17,800), because Giannis's score already keeps
them below 6.25. A group that small cannot be measured, so they are not tested; ``removed_by_dropped_variants`` keeps
counting them, so it shows if that ever changes.

**The test (pre-registered 2026-12-14, before any counted session; the sizes were chosen on the number of names, not on
returns).** Entry sessions from ``SINCE`` (the first session that opens after the run started), read from the archived
decisions. Per session: the mean ``HORIZON``-session excess over SPY of the candidates the gate passes minus that of the
manual_reviews it passes; a session counts with at least ``MIN_KEPT`` and ``MIN_REMOVED`` names. Judged once, on the
first ``JUDGE_AT`` sessions with whole windows: the mean difference at least ``MARGIN`` points and its 95% interval
above 0 (circular blocks of ``HORIZON`` sessions). By ``DEADLINE`` without the sample the verdict says so. The autumn's
sessions before ``SINCE`` chose the variant: shown, never counted. The first final verdict is locked; making it the real
gate is the owner's decision, with tests, after the measurement period P1. It would leave the traders with about 10-25
names a night instead of about 370.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import statistics
from typing import Any, Iterable

import giannis_v2

ROOT = Path(__file__).resolve().parent
SINCE = date(2026, 12, 15)
HORIZON = giannis_v2.HORIZON
JUDGE_AT = 60
MIN_KEPT = 5
MIN_REMOVED = 30
MARGIN = 0.5
DEADLINE = date(2027, 4, 30)
PASSED = "candidates only did better"
NO_GAIN = "no clear gain"
INSUFFICIENT = "deadline_insufficient"
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση μία φορά, στις {JUDGE_AT} συνεδρίες εισόδου με ολόκληρο παράθυρο "
                            f"{HORIZON} συνεδριών, ή στις {DEADLINE.isoformat()})",
              INSUFFICIENT: "έφτασε η προθεσμία χωρίς αρκετό δείγμα (απόφαση του ιδιοκτήτη)",
              PASSED: "τα candidate πήγαν σαφώς καλύτερα από τα manual_review που περνούν",
              NO_GAIN: "καμία σαφής διαφορά ανάμεσα στα candidate και στα manual_review που περνούν"}


def item(row: dict[str, Any]) -> dict[str, Any]:
    missing = (row.get("deterministic_valuation") or {}).get("missing") or []
    return {"passes": bool((row.get("research_readiness") or {}).get("execution_ready")),
            "verdict": row.get("petros_verdict"), "risk": row.get("risk_level"),
            "fcf_not_positive": "positive_free_cash_flow" in missing}


def entries(runs_dir: Path, frames: Any) -> list[tuple[str, list[dict[str, Any]]]]:
    return giannis_v2.archived_entries(runs_dir, frames, "petros_review_latest.json",
                                       lambda row: isinstance(row.get("research_readiness"), dict), item)


def session_stats(found: Iterable[tuple[str, list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    out = []
    for session, items in found:
        passed = [i for i in items if i["passes"]]
        kept, removed = ([i["excess"] for i in passed if i["verdict"] == verdict and i.get("excess") is not None]
                         for verdict in ("candidate", "manual_review"))
        if len(kept) < MIN_KEPT or len(removed) < MIN_REMOVED:
            continue
        out.append({"session": session, "kept": round(statistics.fmean(kept), 3),
                    "removed": round(statistics.fmean(removed), 3), "n_kept": len(kept), "n_removed": len(removed),
                    "removed_by_dropped_variants": {
                        "positive_fcf": sum(i["fcf_not_positive"] for i in passed),
                        "no_medium_manual": sum(i["verdict"] == "manual_review" and i["risk"] != "Low"
                                                for i in passed)}})
    return sorted(out, key=lambda s: s["session"])


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"sessions": 0, "through": None, "kept_mean": None, "removed_mean": None, "difference_mean": None,
                "ci_95": None, "names_kept": None, "names_removed": None}
    diffs = [r["kept"] - r["removed"] for r in rows]
    return {"sessions": len(rows), "through": rows[-1]["session"],
            "kept_mean": round(statistics.fmean(r["kept"] for r in rows), 3),
            "removed_mean": round(statistics.fmean(r["removed"] for r in rows), 3),
            "difference_mean": round(statistics.fmean(diffs), 3), "ci_95": giannis_v2._block_ci(diffs),
            "names_kept": round(statistics.fmean(r["n_kept"] for r in rows)),
            "names_removed": round(statistics.fmean(r["n_removed"] for r in rows))}


def judge(stats: list[dict[str, Any]], today: date | None = None) -> dict[str, Any]:
    counted = [s for s in stats if s["session"] >= SINCE.isoformat()]
    seen = {"sessions": len(counted), "since_start": summary(counted),
            "before_since": summary([s for s in stats if s["session"] < SINCE.isoformat()])}
    if len(counted) < JUDGE_AT:
        verdict = INSUFFICIENT if today is not None and today >= DEADLINE else "collecting"
        return {**seen, "judged": None, "verdict": verdict}
    judged = summary(counted[:JUDGE_AT])
    passed = judged["difference_mean"] >= MARGIN and judged["ci_95"] is not None and judged["ci_95"][0] > 0
    return {**seen, "judged": judged, "verdict": PASSED if passed else NO_GAIN}


def render(result: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    def line(title: str, s: dict[str, Any]) -> str:
        return (f"| {title} | {s['sessions']} | {v(s['kept_mean'])} ({v(s['names_kept'])}) | {v(s['removed_mean'])} "
                f"({v(s['names_removed'])}) | {v(s['difference_mean'])} | {v(s['ci_95'])} |")

    lines = ["# Η πύλη του Petros μόνο με candidate (shadow), δίπλα στη σημερινή", "",
             "Τίποτα δεν αλλάζει στις ετυμηγορίες, στην ετοιμότητα ή στις εντολές.", "",
             f"Συμπέρασμα: **{VERDICT_GR.get(result['verdict'], result['verdict'])}**.", "",
             f"Τεστ ορισμένο από πριν: μέση υπέρβαση SPY σε {HORIZON} συνεδρίες, candidate μείον manual_review από όσα "
             f"περνά η σημερινή πύλη, ≥ {MARGIN} μονάδες με 95% διάστημα πάνω από 0.", "",
             "| περίοδος | συνεδρίες | candidate (ονόματα) | manual_review (ονόματα) | διαφορά | 95% |",
             "|---|---:|---:|---:|---:|---|"]
    if result.get("judged"):
        lines.append(line("η κρίση", result["judged"]))
    lines += [line(f"από {SINCE.isoformat()} (μετρά)", result["since_start"]),
              line("πριν (διάλεξε την παραλλαγή, δεν μετρά)", result["before_since"])]
    dropped = result.get("dropped_variants_latest")
    if dropped:
        lines += ["", "Οι άλλες δύο προτάσεις δεν μετριούνται, γιατί η σημερινή πύλη ήδη κόβει σχεδόν όλα όσα θα έκοβαν. "
                      f"Στην τελευταία συνεδρία: χωρίς θετική FCF {dropped['positive_fcf']}, manual_review χωρίς Low "
                      f"ρίσκο {dropped['no_medium_manual']}."]
    lines += ["", f"Μια συνεδρία μετρά με τουλάχιστον {MIN_KEPT} candidate και {MIN_REMOVED} manual_review."]
    return "\n".join(lines) + "\n"


def run(root: Path, frames: Any, *, write: bool = True, today: date | None = None) -> dict[str, Any]:
    import shadow_verdict_lock

    stats = session_stats(entries(root / "output" / "runs", frames))
    judged = judge(stats, today=today or datetime.now(giannis_v2.NEW_YORK).date())
    held = shadow_verdict_lock.apply(root, "petros_gate_candidate", judged["verdict"], judged["judged"],
                                     final={PASSED, NO_GAIN, INSUFFICIENT}, deadline=DEADLINE.isoformat(), write=write)
    result = {"schema": "ecosystem.petros_gate_candidate_shadow.v1", "since": SINCE.isoformat(), "horizon": HORIZON,
              "judge_at": JUDGE_AT, "deadline": DEADLINE.isoformat(), "sessions_detail": stats, **judged,
              "verdict": held["verdict"], "judged": held["judged"], "verdict_today": held["today"],
              "dropped_variants_latest": stats[-1]["removed_by_dropped_variants"] if stats else None,
              "lock": held["lock"], "active_decisions_changed": False}
    if write:
        out = root / "output" / "strategy_lab"
        out.mkdir(parents=True, exist_ok=True)
        (out / "petros_gate_candidate_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                               encoding="utf-8")
        (out / "petros_gate_candidate_latest.md").write_text(render(result), encoding="utf-8")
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
