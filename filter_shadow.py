"""Shadow: does the fundamental filter block better shorts than it lets through? (Periklis review 2026-12-12)

The filter (``fundamental_filter.py``, RULES_REVIEW section 11) takes a short away when the company sits in the top
20% of Giannis's ``long_quality``. The live record (2026-10-15..12-11, docs/agent_reviews/2026-12-12/periklis.md, R4)
pointed the other way over a week: the shorts it blocked beat the shorts it let through by +1.6 points beta-adjusted
[+0.38, +2.81], on 57 blocked records from 13 sessions - in sample, one autumn, not past Holm. This measures it out
of sample before anything is proposed.

Method, fixed before the first judged session:

* blocked: ledger records of kind ``filter_blocked``; passed: shadow candidates tagged ``fundamental_filter=pass``
  of the same agent, playbook and direction (``paper_learning.filter_counterparts``);
* yardsticks: the week hold (``paper_holding_shadows``, class week, rule fixed: entry at the session's open, out at
  the fifth close) in excess over SPY, and beta-adjusted (beta of 252 sessions; unknown stays out of that yardstick);
  a hold not yet stored is unknown and stays out;
* per session and cell: mean blocked minus mean passed; the session's difference is the mean of its cells weighted
  by blocked records; sessions with no counterpart do not count;
* judged: sessions from ``JUDGED_FROM`` (2026-12-21, the first session of period P2) only; earlier ones are shown as
  in sample;
* test (the primary one is the short side; the long side - Yankos's ``avoid`` rule - is information only): at least
  ``MIN_BLOCKED`` blocked records on ``MIN_SESSIONS`` sessions on both yardsticks, mean difference >= ``MIN_EFFECT``
  and the 95% interval (circular block bootstrap, blocks of 5 sessions, since the week holds overlap) above 0 on
  both. A session counts once all its holds are stored. A pass reads "the blocked did better": the filter costs, and
  loosening it becomes a proposal. Deadline ``DEADLINE``. The first final verdict is locked
  (``shadow_verdict_lock``) and Jarvis raises it (check ``fundamental_filter_shorts``).

Read-only: it writes its own report only. Changing the filter (``fundamental_filter.py``, the playbook configs, all in
the release manifest) stays the owner's decision, made with Claude.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
import sqlite3
from typing import Any

import numpy as np

import holding_shadow
import paper_learning
import paper_trade_ledger as ledger
import shadow_verdict_lock as vl

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "paper_learning.db"
OUT = ROOT / "output" / "paper_learning"
REGISTERED = "2026-12-12"
JUDGED_FROM = date(2026, 12, 21)
DEADLINE = "2027-06-30"
MIN_BLOCKED, MIN_SESSIONS, MIN_EFFECT = 30, 10, 0.5
BOOTSTRAP, SEED = 4000, 20261212
BLOCK = 5                 # sessions per bootstrap block: the week hold's length (code review 2026-12-13, P1)
PENDING_GRACE_DAYS = 30   # a hold still missing after this many days never comes (no bars): left out (P5)
CLASS, RULE = "week", "fixed"
PASS, NO_GAIN, COLLECTING = "blocked did better", "no clear difference", "collecting"
FINAL = (PASS, NO_GAIN, vl.DEADLINE_VERDICT)
LOCK_KEY = "filter_shadow:short:week"
YARDSTICKS = (("excess", "excess_pct"), ("beta_adjusted", "beta_excess_pct"))


def _value(record: dict[str, Any], field: str) -> float | None:
    cell = (record.get("holds") or {}).get(CLASS, {}).get(RULE)
    value = None if cell is None else cell.get(field)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _stored(record: dict[str, Any]) -> bool:
    return (record.get("holds") or {}).get(CLASS, {}).get(RULE) is not None


def session_differences(records: list[dict[str, Any]], direction: str, field: str,
                        today: date | None = None) -> list[dict[str, Any]]:
    """One row per session: blocked minus passed in the same cells, weighted by blocked records.

    A session counts only once every record of it on either side has its week hold stored (code review 2026-12-13,
    P5: a verdict must not lock on a session whose holds are still pending); after ``PENDING_GRACE_DAYS`` a record
    whose hold never came (no bars) is left out and the session counts with what is known."""
    today = today or date.today()
    blocked = [r for r in records if r.get("kind") == "filter_blocked" and r.get("direction") == direction]
    passed = paper_learning.filter_counterparts(blocked, records)
    pending = {str(r["session_date"]) for r in blocked + passed if not _stored(r)
               and (today - date.fromisoformat(str(r["session_date"]))).days <= PENDING_GRACE_DAYS}
    groups: dict[tuple[str, tuple[Any, ...]], dict[str, list[float]]] = {}
    for side, rows in (("blocked", blocked), ("passed", passed)):
        for r in rows:
            if str(r["session_date"]) in pending:
                continue
            value = _value(r, field)
            if value is None:
                continue
            key = (str(r["session_date"]), (r.get("agent"), r.get("playbook"), r.get("direction")))
            groups.setdefault(key, {"blocked": [], "passed": []})[side].append(value)
    sessions: dict[str, dict[str, float]] = {}
    for (session, _cell), sides in groups.items():
        if not sides["blocked"] or not sides["passed"]:
            continue
        n = len(sides["blocked"])
        diff = float(np.mean(sides["blocked"]) - np.mean(sides["passed"]))
        acc = sessions.setdefault(session, {"weighted": 0.0, "blocked": 0, "passed": 0})
        acc["weighted"] += diff * n
        acc["blocked"] += n
        acc["passed"] += len(sides["passed"])
    return [{"session": s, "difference": v["weighted"] / v["blocked"], "blocked": v["blocked"], "passed": v["passed"]}
            for s, v in sorted(sessions.items())]


def block_bootstrap_means(diffs: np.ndarray) -> np.ndarray:
    """Circular block bootstrap of the session differences in session order, blocks of ``BLOCK`` sessions (code
    review 2026-12-13, P1): neighbouring sessions' week holds overlap, so resampling single sessions made the interval
    too narrow - a risk of a false pass in a test that would loosen a filter."""
    n = len(diffs)
    block = max(1, min(BLOCK, n))
    count = -(-n // block)
    rng = np.random.default_rng(SEED)
    starts = rng.integers(0, n, (BOOTSTRAP, count))
    index = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(BOOTSTRAP, -1)[:, :n] % n
    return diffs[index].mean(axis=1)


def yardstick(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n_sessions, n_blocked = len(rows), sum(r["blocked"] for r in rows)
    if not rows:
        return {"sessions": 0, "blocked": 0, "passed": 0, "mean_difference": None, "lower": None, "upper": None,
                "passes": False}
    diffs = np.array([r["difference"] for r in rows])
    means = block_bootstrap_means(diffs)
    lower, upper = (float(x) for x in np.percentile(means, [2.5, 97.5]))
    mean = float(diffs.mean())
    return {"sessions": n_sessions, "blocked": n_blocked, "passed": sum(r["passed"] for r in rows),
            "mean_difference": round(mean, 3), "lower": round(lower, 3), "upper": round(upper, 3),
            "passes": bool(n_blocked >= MIN_BLOCKED and n_sessions >= MIN_SESSIONS and mean >= MIN_EFFECT
                           and lower > 0)}


def judge(records: list[dict[str, Any]], direction: str, today: date | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"judged": {}, "in_sample": {}}
    for name, field in YARDSTICKS:
        rows = session_differences(records, direction, field, today)
        out["judged"][name] = yardstick([r for r in rows if date.fromisoformat(r["session"]) >= JUDGED_FROM])
        out["in_sample"][name] = yardstick([r for r in rows if date.fromisoformat(r["session"]) < JUDGED_FROM])
    judged = out["judged"].values()
    if all(y["blocked"] >= MIN_BLOCKED and y["sessions"] >= MIN_SESSIONS for y in judged):
        out["verdict"] = PASS if all(y["passes"] for y in judged) else NO_GAIN
    elif (today or date.today()) > date.fromisoformat(DEADLINE):
        out["verdict"] = vl.DEADLINE_VERDICT
    else:
        out["verdict"] = COLLECTING
    return out


def load_records(db: Path) -> list[dict[str, Any]]:
    """The ledger with its stored holds, read-only."""
    with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as conn:
        records = ledger.load(conn)
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='paper_holding_shadows'").fetchone():
            holding_shadow.attach(conn, records)
    return records


def run(records: list[dict[str, Any]], *, root: Path = ROOT, write_lock: bool = True,
        today: date | None = None) -> dict[str, Any]:
    short = judge(records, "short", today)
    held = vl.apply(root, LOCK_KEY, short["verdict"], short["judged"], final=FINAL, deadline=DEADLINE,
                    write=write_lock)
    return {"schema": "ecosystem.filter_shadow.v1", "generated_at": datetime.now(timezone.utc).isoformat(),
            "registered": REGISTERED, "judged_from": str(JUDGED_FROM), "deadline": DEADLINE,
            "hold": f"{CLASS}/{RULE}",
            "test": {"min_blocked": MIN_BLOCKED, "min_sessions": MIN_SESSIONS, "min_effect": MIN_EFFECT,
                     "interval": "95%, circular block bootstrap of sessions, blocks of 5", "both_yardsticks": True},
            "verdict": held["verdict"], "judged": held["judged"], "today": held["today"], "lock": held["lock"],
            "in_sample": short["in_sample"],
            # Yankos's long rule (top 20% of avoid): information only, never judged
            "long_information": judge(records, "long", today)}


def render(report: dict[str, Any]) -> str:
    def line(label: str, y: dict[str, Any]) -> str:
        return (f"| {label} | {y['blocked']} | {y['passed']} | {y['sessions']} | {y['mean_difference']} | "
                f"[{y['lower']}, {y['upper']}] |")

    lines = ["# Shadow: θεμελιώδες φίλτρο στα short (μπλοκαρισμένα έναντι όσων πέρασαν)", "",
             f"Προεγγραφή {report['registered']}. Κρίνονται συνεδρίες από {report['judged_from']}, προθεσμία "
             f"{report['deadline']}. Ετυμηγορία: **{report['verdict']}** (σήμερα: {report['today']}).", "",
             "Μέτρο: κράτηση εβδομάδας (άνοιγμα → 5ο κλείσιμο), μπλοκαρισμένα μείον όσα πέρασαν στο ίδιο κελί "
             "(trader · playbook · κατεύθυνση), ανά συνεδρία. Τεστ: ≥ "
             f"{MIN_BLOCKED} μπλοκαρισμένα σε ≥ {MIN_SESSIONS} συνεδρίες, διαφορά ≥ {MIN_EFFECT} και διάστημα 95% "
             "πάνω από 0, και στα δύο μέτρα. Πέρασμα σημαίνει ότι το φίλτρο κόβει καλύτερα short.", "",
             "| δείγμα | μπλοκαρ. | πέρασαν | συνεδρίες | μέση διαφορά | 95% |", "|---|---|---|---|---|---|"]
    for key, label in (("excess", "κρίση · υπέρβαση SPY"), ("beta_adjusted", "κρίση · με beta")):
        if key in (report.get("judged") or {}):
            lines.append(line(label, report["judged"][key]))
    for key, label in (("excess", "εντός δείγματος · υπέρβαση SPY"), ("beta_adjusted", "εντός δείγματος · με beta")):
        lines.append(line(label, report["in_sample"][key]))
    info = report["long_information"]
    for key, label in (("excess", "long (μόνο πληροφορία) · υπέρβαση SPY"), ("beta_adjusted", "long (μόνο πληροφορία) · με beta")):
        lines.append(line(label, info["judged"][key]))
    lines += ["", "Τίποτα δεν αλλάζει στο φίλτρο χωρίς την απόφαση του ιδιοκτήτη."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    report = run(load_records(args.db))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "filter_shadow_latest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str),
                                                        encoding="utf-8")
    (args.out / "filter_shadow_latest.md").write_text(render(report), encoding="utf-8")
    print(json.dumps({"verdict": report["verdict"], "judged": report["judged"]}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
