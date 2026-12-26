"""Shadow: may Yankos's ``mean_reversion_overextension`` short send orders again? (RULES_REVIEW section 46)

Its orders stop after period P2 (owner 2026-12-23) because five years show no gain after costs on stocks that can be
shorted. This is its way back, started by the owner on 2026-12-23 («Ναι, από 28/12»). The rules were fixed before the
first session and do not change:

* sample: every Yankos ``mean_reversion_overextension`` short in the paper ledger, whatever became of it, one per stock
  and session, sessions ``JUDGED_FROM`` to ``DEADLINE``;
* measure: the week hold (``paper_holding_shadows`` week / fixed) minus ``COST``, over SPY and beta-adjusted, one
  observation per session (the mean of its ideas);
* a session counts once the holds of all its ideas are stored, and holds back the later ones until then; a hold still
  missing after ``PENDING_GRACE_DAYS`` never comes and is left out, counted in the report. An unknown beta leaves the
  beta-adjusted yardstick only;
* one final reading: the first ``SESSIONS`` sessions known on both yardsticks. Pass: mean >= ``MIN_EFFECT`` and the 95%
  interval (circular blocks of ``BLOCK`` sessions) above 0, on both. The deadline without them: insufficient.

**Until the final reading the report shows counts only, never a return.** The first final verdict is locked
(``shadow_verdict_lock``) and Jarvis raises it (check ``overextension_return_test``). Read-only: a pass is a proposal
to the owner, nothing here can send an order.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

import filter_shadow
import shadow_verdict_lock as vl

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "paper_learning.db"
OUT = ROOT / "output" / "paper_learning"
REGISTERED = "2026-12-23"
JUDGED_FROM = date(2026, 12, 28)
DEADLINE = "2028-06-30"
AGENT, PLAYBOOK, DIRECTION = "yankos", "mean_reversion_overextension", "short"
SESSIONS, MIN_EFFECT, COST = 100, 0.5, 0.5
BLOCK, BOOTSTRAP, SEED = 5, 4000, 20261223
PENDING_GRACE_DAYS = 30
PASS, NO_GAIN, COLLECTING = "passes", "no clear gain", "collecting"
FINAL = (PASS, NO_GAIN, vl.DEADLINE_VERDICT)
LOCK_KEY = "overextension_return_shadow:short:week"
YARDSTICKS = (("excess", "excess_pct"), ("beta_adjusted", "beta_excess_pct"))


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _hold(record: dict[str, Any]) -> dict[str, Any] | None:
    return ((record.get("holds") or {}).get("week") or {}).get("fixed")


def ideas(records: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any] | None]]:
    """session -> ticker -> its stored week hold (None while missing)."""
    out: dict[str, dict[str, dict[str, Any] | None]] = {}
    for r in records:
        if (r.get("agent"), r.get("playbook"), r.get("direction")) != (AGENT, PLAYBOOK, DIRECTION):
            continue
        if not JUDGED_FROM <= date.fromisoformat(str(r["session_date"])) <= date.fromisoformat(DEADLINE):
            continue
        held = out.setdefault(str(r["session_date"]), {})
        ticker = str(r["ticker"]).upper()
        held[ticker] = held.get(ticker) or _hold(r)
    return dict(sorted(out.items()))


def sessions(records: list[dict[str, Any]], today: date) -> dict[str, Any]:
    """``ready``: the sessions that count, in date order and net of the cost, up to the first one still waiting."""
    counts = {"ideas": 0, "sessions_with_ideas": 0, "ideas_waiting": 0, "ideas_never_stored": 0,
              "ideas_unknown_beta": 0}
    ready: list[dict[str, Any]] = []
    blocked = False
    for session, held in ideas(records).items():
        late = (today - date.fromisoformat(session)).days > PENDING_GRACE_DAYS
        missing = sum(1 for hold in held.values() if hold is None)
        counts["ideas"] += len(held)
        counts["sessions_with_ideas"] += 1
        counts["ideas_never_stored" if late else "ideas_waiting"] += missing
        stored = [hold for hold in held.values() if hold is not None]
        counts["ideas_unknown_beta"] += sum(1 for hold in stored if _number(hold.get("beta_excess_pct")) is None)
        blocked = blocked or bool(missing and not late)
        if blocked:
            continue
        row: dict[str, Any] = {"session": session}
        for name, field in YARDSTICKS:
            known = [value for hold in stored if (value := _number(hold.get(field))) is not None]
            if known:
                row[name] = float(np.mean(known)) - COST
        if all(name in row for name, _ in YARDSTICKS):
            ready.append(row)
    counts["sessions"] = len(ready)
    return {"ready": ready, "counts": counts}


def yardstick(values: list[float]) -> dict[str, Any]:
    data = np.array(values)
    n = len(data)
    starts = np.random.default_rng(SEED).integers(0, n, (BOOTSTRAP, -(-n // BLOCK)))
    index = (starts[:, :, None] + np.arange(BLOCK)[None, None, :]).reshape(BOOTSTRAP, -1)[:, :n] % n
    lower, upper = (float(x) for x in np.percentile(data[index].mean(axis=1), [2.5, 97.5]))
    mean = float(data.mean())
    return {"sessions": n, "mean": round(mean, 3), "lower": round(lower, 3), "upper": round(upper, 3),
            "passes": bool(mean >= MIN_EFFECT and lower > 0)}


def judge(records: list[dict[str, Any]], today: date) -> dict[str, Any]:
    state = sessions(records, today)
    ready, counts = state["ready"], state["counts"]
    if len(ready) >= SESSIONS:
        judged = {name: yardstick([row[name] for row in ready[:SESSIONS]]) for name, _ in YARDSTICKS}
        verdict = PASS if all(y["passes"] for y in judged.values()) else NO_GAIN
        return {"verdict": verdict, "judged": judged, "counts": counts}
    over = today > date.fromisoformat(DEADLINE) and not counts["ideas_waiting"]
    return {"verdict": vl.DEADLINE_VERDICT if over else COLLECTING, "judged": None, "counts": counts}


def run(records: list[dict[str, Any]], *, root: Path = ROOT, write_lock: bool = True,
        today: date | None = None) -> dict[str, Any]:
    now = judge(records, today or date.today())
    held = vl.apply(root, LOCK_KEY, now["verdict"], now["judged"], final=FINAL, deadline=DEADLINE, write=write_lock)
    return {"schema": "ecosystem.overextension_return_shadow.v1", "generated_at": datetime.now(timezone.utc).isoformat(),
            "registered": REGISTERED, "judged_from": str(JUDGED_FROM), "deadline": DEADLINE,
            "rules": {"sessions": SESSIONS, "least_effect": MIN_EFFECT, "cost": COST, "both_yardsticks": True,
                      "interval": f"95%, circular block bootstrap of sessions, blocks of {BLOCK}"},
            "verdict": held["verdict"], "judged": held["judged"], "lock": held["lock"], "counts": now["counts"]}


def render(report: dict[str, Any]) -> str:
    c = report["counts"]
    lines = ["# Shadow: επιστροφή του mean_reversion_overextension short", "",
             f"Συνεδρίες από {report['judged_from']}, μία τελική ανάγνωση στις {SESSIONS} συνεδρίες ή στις "
             f"{report['deadline']}. Ετυμηγορία: **{report['verdict']}**.", "",
             f"- Συνεδρίες που μετρούν: {c['sessions']} από {SESSIONS} (με ιδέες: {c['sessions_with_ideas']})",
             f"- Ιδέες: {c['ideas']}· περιμένουν αποτέλεσμα: {c['ideas_waiting']}· δεν θα έχουν ποτέ (σταμάτησε η "
             f"διαπραγμάτευση): {c['ideas_never_stored']}· άγνωστο beta: {c['ideas_unknown_beta']}"]
    if report["judged"] is None:
        lines += ["", "Ως την τελική ανάγνωση φαίνονται μόνο πλήθη, ποτέ αποδόσεις."]
    else:
        lines += ["", "| μέτρο (καθαρό από κόστος) | συνεδρίες | μέσος % | 95% |", "|---|---|---|---|"]
        for name, label in (("excess", "πάνω από SPY"), ("beta_adjusted", "με beta")):
            y = report["judged"][name]
            lines.append(f"| {label} | {y['sessions']} | {y['mean']} | [{y['lower']}, {y['upper']}] |")
    lines += ["", "Καμία εντολή δεν επιστρέφει χωρίς την απόφαση του ιδιοκτήτη."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    report = run(filter_shadow.load_records(args.db))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "overextension_return_shadow_latest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (args.out / "overextension_return_shadow_latest.md").write_text(render(report), encoding="utf-8")
    print(json.dumps({"verdict": report["verdict"], "counts": report["counts"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
