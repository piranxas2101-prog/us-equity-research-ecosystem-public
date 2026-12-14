"""Giannis v2: his score rebuilt from the proven parts only, in shadow next to the live one. No score, tier or order
changes.

Owner 2026-12-04 ("ναι, και τα δύο", RULES_REVIEW section 18). The live score (rule base + liquidity + catalyst + smart
money - penalties) did not order the stocks from September to December 2026: rank IC ~0.02, Core the worst tier at 20
sessions. Only the rule base had five-year evidence; the cash-profitability and financing composites and Piotroski,
also proven on five years (``fundamental_lab.py``), sit outside the score. v2 is defined before any live result was
read (pre-registered 2026-12-04) and is the same function the lab uses:

* the parts: the rule score (``fundamental_attention_score``, 0-100, what the live base is made of), ``long_quality``
  and ``avoid`` (reversed) from the run's composites (``fundamental_factors``), and the Piotroski share (signals passed
  / signals known, at least ``MIN_PIOTROSKI_KNOWN`` known, ``quality_factors``);
* each part becomes its percentile among the run's rows; v2 is their mean (0-100) with at least ``MIN_PARTS`` known,
  otherwise unknown - never a default. The run's rows are then labelled by their v2 rank: top 20%, middle 60%,
  bottom 20% (``outcome_evaluator`` judges the labels like every shadow factor).

**The test (pre-registered).** From the first night with v2 (``SINCE``), on each entry session (the first session
after a run): the mean ``HORIZON``-session excess over SPY of v2's top 20% minus its bottom 20%, and the same for the
live ``score_final``. Judged once, when ``JUDGE_AT`` entry sessions have their whole window: the mean of (v2 spread -
live spread) at least ``MARGIN`` points with its 95% interval above 0 (resampling blocks of ``HORIZON`` consecutive
sessions, the windows overlap), and v2's own spread above 0. By ``DEADLINE`` without the sample the verdict says so.
The first final verdict is locked (``shadow_verdict_lock.py``). Jarvis raises every final verdict; replacing the live
score stays the owner's decision, with tests.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, time
import json
from pathlib import Path
import random
import re
import statistics
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

import fundamental_factors

ROOT = Path(__file__).resolve().parent
PARTS = ("rules_score", "long_quality", "avoid", "piotroski_share")
SIGNS = {"rules_score": 1, "long_quality": 1, "avoid": -1, "piotroski_share": 1}
MIN_PARTS = 3
MIN_PIOTROSKI_KNOWN = 5
LABELS = ("top 20%", "middle 60%", "bottom 20%")
SINCE = date(2026, 12, 5)   # the first nightly that can carry v2
HORIZON = 10
JUDGE_AT = 40
MARGIN = 0.5
BOOTSTRAP = 2000
DEADLINE = date(2027, 4, 30)
RUN_NAME = re.compile(r"^full_research_(\d{8})_(\d{6})$")
ATHENS = ZoneInfo("Europe/Athens")  # the run folders are named by their start, Athens time
NY_OPEN = time(9, 30)
PASSED = "v2 ordered better"
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση μία φορά, στις {JUDGE_AT} συνεδρίες εισόδου με ολόκληρο παράθυρο "
                            f"{HORIZON} συνεδριών, ή στις {DEADLINE.isoformat()})",
              "deadline_insufficient": "έφτασε η προθεσμία χωρίς αρκετό δείγμα (απόφαση του ιδιοκτήτη)",
              PASSED: "το v2 ταξινόμησε καλύτερα από το ζωντανό σκορ",
              "no clear gain": "καμία σαφής βελτίωση από το v2"}
NEW_YORK = ZoneInfo("America/New_York")
Frames = Callable[[str], Any]


def v2_scores(items: list[dict[str, Any]]) -> list[float | None]:
    """v2 (0-100) for one cross-section: the mean of the parts' signed percentiles, >= ``MIN_PARTS`` known."""
    ranks = {name: fundamental_factors.percentiles([item.get(name) for item in items]) for name in PARTS}
    out: list[float | None] = []
    for k in range(len(items)):
        known = [ranks[name][k] if SIGNS[name] > 0 else 1.0 - ranks[name][k]
                 for name in PARTS if ranks[name][k] is not None]
        out.append(round(sum(known) / len(known) * 100, 1) if len(known) >= MIN_PARTS else None)
    return out


def parts(row: dict[str, Any]) -> dict[str, float | None]:
    """The four parts of one live Giannis row; unknown stays None."""
    def number(value: Any) -> float | None:
        try:
            out = float(value)
        except (TypeError, ValueError):
            return None
        return out if out == out else None

    combos = ((row.get("fundamental_factors") or {}).get("composites")) or {}
    piotroski = (row.get("quality_factors") or {}).get("piotroski") or {}
    known, passed = number(piotroski.get("known")), number(piotroski.get("passed"))
    return {"rules_score": number(row.get("fundamental_attention_score")),
            "long_quality": number(combos.get("long_quality")), "avoid": number(combos.get("avoid")),
            "piotroski_share": passed / known if known and known >= MIN_PIOTROSKI_KNOWN and passed is not None else None}


def labels(scores: list[float | None]) -> list[str | None]:
    ranks = fundamental_factors.percentiles(scores)
    return [None if r is None else LABELS[0] if r >= 0.8 else LABELS[2] if r < 0.2 else LABELS[1] for r in ranks]


def annotate(rows: list[dict[str, Any]]) -> int:
    """Shadow: ``giannis_v2`` on every row of one run (score, parts known, label); never touches the live score."""
    items = [parts(row) for row in rows]
    scores = v2_scores(items)
    for row, item, score, label in zip(rows, items, scores, labels(scores)):
        row["giannis_v2"] = {"score": score, "label": label, "parts_known": sum(v is not None for v in item.values()),
                             "parts": item}
    return sum(s is not None for s in scores)


# --- the pre-registered test ------------------------------------------------------------------------------------
def _spread(pairs: list[tuple[float, float]]) -> float | None:
    """Top 20% minus bottom 20% of one session's (signal, excess) pairs, by the signal's rank."""
    if len(pairs) < 50:
        return None
    ranks = fundamental_factors.percentiles([p[0] for p in pairs])
    top = [e for (_, e), r in zip(pairs, ranks) if r is not None and r >= 0.8]
    bottom = [e for (_, e), r in zip(pairs, ranks) if r is not None and r < 0.2]
    return statistics.fmean(top) - statistics.fmean(bottom) if top and bottom else None


def session_spreads(entries: Iterable[tuple[str, list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    """Per entry session: v2's and the live score's top-minus-bottom spread on the rows with both known."""
    out = []
    for session, rows in entries:
        both = [r for r in rows if r.get("v2") is not None and r.get("live") is not None and r.get("excess") is not None]
        v2, live = _spread([(r["v2"], r["excess"]) for r in both]), _spread([(r["live"], r["excess"]) for r in both])
        if v2 is not None and live is not None:
            out.append({"session": session, "v2_spread": round(v2, 3), "live_spread": round(live, 3),
                        "rows": len(both)})
    return sorted(out, key=lambda s: s["session"])


def _block_ci(values: list[float], seed: int = 5) -> list[float] | None:
    if len(values) < 2 * HORIZON:
        return None
    rng = random.Random(seed)
    boots = []
    for _ in range(BOOTSTRAP):
        sample: list[float] = []
        while len(sample) < len(values):
            start = rng.randrange(len(values))
            sample += (values + values)[start:start + HORIZON]  # circular: the last sessions weigh as the others
        boots.append(statistics.fmean(sample[:len(values)]))
    boots.sort()
    return [round(boots[int(0.025 * BOOTSTRAP)], 3), round(boots[int(0.975 * BOOTSTRAP)], 3)]


def judge(spreads: list[dict[str, Any]], today: date | None = None) -> dict[str, Any]:
    """Once: on the first ``JUDGE_AT`` sessions from ``SINCE`` (a later session never changes it)."""
    counted = [s for s in spreads if s["session"] >= SINCE.isoformat()]
    seen = {"sessions": len(counted), "before_since": len(spreads) - len(counted),
            "v2_spread_mean": round(statistics.fmean(s["v2_spread"] for s in counted), 3) if counted else None,
            "live_spread_mean": round(statistics.fmean(s["live_spread"] for s in counted), 3) if counted else None}
    if len(counted) < JUDGE_AT:
        verdict = "deadline_insufficient" if today is not None and today >= DEADLINE else "collecting"
        return {**seen, "judged": None, "verdict": verdict}
    first = counted[:JUDGE_AT]
    diffs = [s["v2_spread"] - s["live_spread"] for s in first]
    judged = {"sessions": len(first), "through": first[-1]["session"],
              "v2_spread_mean": round(statistics.fmean(s["v2_spread"] for s in first), 3),
              "live_spread_mean": round(statistics.fmean(s["live_spread"] for s in first), 3),
              "difference_mean": round(statistics.fmean(diffs), 3), "ci_95": _block_ci(diffs)}
    passed = (judged["difference_mean"] >= MARGIN and judged["ci_95"] is not None and judged["ci_95"][0] > 0
              and judged["v2_spread_mean"] > 0)
    return {**seen, "judged": judged, "verdict": PASSED if passed else "no clear gain"}


def entries(runs_dir: Path, frames: Frames) -> list[tuple[str, list[dict[str, Any]]]]:
    """Every archived Giannis run that carries v2: per entry session, each row's v2, live score and excess."""
    return archived_entries(runs_dir, frames, "giannis_rule_based_latest.json",
                            lambda row: isinstance(row.get("giannis_v2"), dict),
                            lambda row: {"v2": (row.get("giannis_v2") or {}).get("score"), "live": row.get("score_final")})


def session_runs(runs_dir: Path, sessions: list[date], artifact: str) -> dict[date, Path]:
    """Entry session -> the ``artifact`` of the latest run before it: the first session that opens after the run
    started (review 2026-12-04: a run started after a session's open never enters that session at a price it did not
    know). Shared by the shadows and the weekend reviews that read the archived runs."""
    latest: dict[date, Path] = {}
    for folder in sorted(p for p in runs_dir.iterdir() if p.is_dir()) if runs_dir.is_dir() else []:
        match = RUN_NAME.match(folder.name)
        path = folder / "artifacts" / artifact
        if not match or not path.is_file():
            continue
        started = datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S").replace(tzinfo=ATHENS)
        started = started.astimezone(NEW_YORK)
        after = [s for s in sessions if s > started.date() or (s == started.date() and started.time() < NY_OPEN)]
        if after:
            latest[after[0]] = path  # sorted by name: the latest run of the session wins
    return latest


def archived_entries(runs_dir: Path, frames: Frames, artifact: str, carries: Callable[[dict[str, Any]], bool],
                     item: Callable[[dict[str, Any]], dict[str, Any]],
                     last: int | None = None, since: date | None = None) -> list[tuple[str, list[dict[str, Any]]]]:
    """Per entry session (``session_runs``), every row of ``artifact`` in runs where some row ``carries`` the shadow:
    ``item(row)`` plus its ``HORIZON``-session excess over SPY (open to close). A row without bars for the whole window
    has no excess (unknown, left out). ``last``: only the latest sessions whose window is stored; ``since``: only the
    sessions from that day on (the earlier runs are not read). Shared by the shadows
    that rank the archived runs (giannis_v2, petros_gate_v2) and the weekend reviews."""
    import pandas as pd

    spy = frames("SPY")
    if spy is None or not len(spy):
        return []
    sessions = list(spy.index.date)
    latest = session_runs(runs_dir, sessions, artifact)
    stored = [s for s in sorted(latest) if sessions.index(s) + HORIZON - 1 < len(sessions)]
    if since is not None:
        latest = {s: path for s, path in latest.items() if s >= since}
    if last is not None:
        latest = {s: latest[s] for s in stored[-last:]}
    out = []
    for session, path in sorted(latest.items()):
        try:
            rows = json.loads(path.read_text(encoding="utf-8")).get("results") or []
        except (OSError, ValueError):
            continue
        if not any(carries(r) for r in rows):
            continue
        start = sessions.index(session)
        if start + HORIZON - 1 >= len(sessions):
            continue  # the window is not stored yet
        end = sessions[start + HORIZON - 1]
        bench = float(spy["Close"].loc[pd.Timestamp(end)]) / float(spy["Open"].loc[pd.Timestamp(session)]) - 1
        items = []
        for row in rows:
            frame = frames(str(row.get("ticker") or ""))
            excess = None
            if frame is not None and pd.Timestamp(session) in frame.index and pd.Timestamp(end) in frame.index:
                o, c = float(frame["Open"].loc[pd.Timestamp(session)]), float(frame["Close"].loc[pd.Timestamp(end)])
                excess = (c / o - 1 - bench) * 100 if o > 0 else None
            items.append({**item(row), "excess": excess})
        out.append((session.isoformat(), items))
    return out


def render(result: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    j = result.get("judged") or {}
    lines = ["# Giannis v2 (shadow): μόνο τα αποδεδειγμένα κομμάτια, δίπλα στο ζωντανό σκορ", "",
             "Ο ιδιοκτήτης (4/12): τεστ πέντε ετών για κάθε κομμάτι του Giannis και σκορ από τα αποδεδειγμένα σε shadow. "
             "Τίποτα δεν αλλάζει στο σκορ, στις κατηγορίες ή στις εντολές.", "",
             "v2 = μέσος όρος των εκατοστημορίων (στο run) του σκορ κανόνων, του long_quality, του avoid (ανάποδα) και "
             f"του ποσοστού Piotroski· τουλάχιστον {MIN_PARTS} από τα 4 γνωστά, αλλιώς άγνωστο.", "",
             f"Συμπέρασμα: **{VERDICT_GR.get(result['verdict'], result['verdict'])}**. Τεστ: η διαφορά «κορυφαίο 20% μείον "
             f"χειρότερο 20%» στις {HORIZON} συνεδρίες, v2 μείον ζωντανό, ≥ {MARGIN} μονάδες με 95% διάστημα πάνω από 0 "
             f"και θετική η διαφορά του ίδιου του v2· μετρούν συνεδρίες από {SINCE.isoformat()}.", "",
             f"- Συνεδρίες με ολόκληρο παράθυρο: {result['sessions']} (πριν την καταγραφή {result['before_since']}).",
             f"- Μέση διαφορά κορυφαίου-χειρότερου 20%: v2 {v(result['v2_spread_mean'])} · ζωντανό "
             f"{v(result['live_spread_mean'])} μονάδες."]
    if result.get("lock"):
        lines.append(f"- Ετυμηγορία κλειδωμένη από {str(result['lock'].get('locked_at'))[:10]} (σήμερα τα δεδομένα θα "
                     f"έλεγαν: {VERDICT_GR.get(result.get('verdict_today'), v(result.get('verdict_today')))}).")
    if j:
        lines.append(f"- Κρίθηκε ως {j['through']} σε {j['sessions']} συνεδρίες: v2 {j['v2_spread_mean']} · ζωντανό "
                     f"{j['live_spread_mean']} · διαφορά {j['difference_mean']} · 95% {v(j['ci_95'])}.")
    lines += ["", "Άγνωστο μένει άγνωστο: γραμμή χωρίς v2, χωρίς σκορ ή χωρίς μπάρες για όλο το παράθυρο δεν μετρά."]
    return "\n".join(lines) + "\n"


def run(root: Path, frames: Frames, *, write: bool = True, today: date | None = None) -> dict[str, Any]:
    import shadow_verdict_lock

    spreads = session_spreads(entries(root / "output" / "runs", frames))
    judged = judge(spreads, today=today or datetime.now(NEW_YORK).date())
    # the first final verdict is kept for good (shadow_verdict_lock.py); today's reading stays beside it
    held = shadow_verdict_lock.apply(root, "giannis_v2", judged["verdict"], judged["judged"],
                                     final={PASSED, "no clear gain", "deadline_insufficient"},
                                     deadline=DEADLINE.isoformat(), write=write)
    result = {"schema": "ecosystem.giannis_v2_shadow.v1", "since": SINCE.isoformat(), "horizon": HORIZON,
              "judge_at": JUDGE_AT, "deadline": DEADLINE.isoformat(), "spreads": spreads,
              **judged, "verdict": held["verdict"], "judged": held["judged"], "verdict_today": held["today"],
              "lock": held["lock"], "active_decisions_changed": False}
    if write:
        out = root / "output" / "strategy_lab"
        out.mkdir(parents=True, exist_ok=True)
        (out / "giannis_v2_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "giannis_v2_latest.md").write_text(render(result), encoding="utf-8")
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
