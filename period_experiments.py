"""The measurement period's pre-registered experiments (owner 2026-11-18, ADR-002, RULES_REVIEW section 14).

Five lessons stay in shadow for one period; ``period_experiments.json`` fixes before the period starts what each one
claims, on which candidates, with which measure and when it is judged. This module judges them, read-only:

* one yardstick for every candidate, traded or not: the excess over SPY of a fixed 5-session hold
  (``paper_holding_shadows``, class ``week``, rule ``fixed``). A trade's real fill and a simulated candidate are
  never compared with each other (the 2026-11-18 triage found that mixing them reversed the Koulis and Miltos
  lessons);
* one observation per session: each group's mean on the entry day, then the day's difference. Candidates of one day
  move with one market, so they are not independent cases;
* ``cell_vs_book``: the cell (agent, playbook, direction) against every other candidate of the same day;
  ``tag_in_cell``: inside the cell, the candidates whose category is the value against those whose category is
  known and different. An unknown or missing category is in neither group (unknown stays unknown);
  ``hold_in_cell`` (owner 2026-11-18, E1a): the same candidates of the cell held two ways, the experiment's ``short``
  hold against its ``long`` one; a candidate counts only once both have matured. It may carry its own
  ``judge_date`` (a month hold matures 20 sessions after the period's last entry);
* ``entry_vs_open`` (owner 2026-12-10 and 2026-12-14, P2-C): every approval that reached Miltos, over the same window two
  ways - entered at the session's open, or as Miltos did: from his fill to the same exit, and 0 when he never entered
  (no position). An approval without an opening, or refused by the broker, never was his decision (``reached_miltos``)
  and is left out. An opening sent at the open (``entry_mode`` open) was not his decision and is left out. A trade whose
  fill or open price is unknown is left out, never 0, and so is a fill outside the stored day's range (a later split
  adjusted the stored prices, not the fill). The open is a few minutes before the first possible order;
* one-sided t-test on the daily differences in the lesson's direction, Holm correction over all experiments; m is
  always the number of experiments: an experiment not yet judged, or whose test is undefined, counts as p = 1;
* before the judge date the verdict is ``collecting`` (numbers shown, nothing decided). After it: ``passed``,
  ``failed`` or ``insufficient_sample`` (fewer than ``min_sessions`` days with both groups; one extension is the
  owner's call).

Nothing here changes a score, limit, order or lesson status; a passed lesson is a proposal to the owner (Jarvis).

    python period_experiments.py                 # the period's window, as pre-registered
    python period_experiments.py --baseline      # the same test on the sessions before the period (in sample)

Beta-adjusted too (owner 2026-12-10, RULES_REVIEW section 28): an experiment with ``"beta_adjusted": true`` is judged
a second time on the same holds' ``beta_excess_pct`` (result minus beta x SPY's move, ``holding_shadow.py``), with
its own Holm over the flagged experiments of the period, and passes only if both tests pass. A hold whose beta is
unknown is left out of the second test (never counted as beta 1). Unflagged experiments are judged as before.

Next periods (owner 2026-12-10, RULES_REVIEW section 25): ``next_periods`` in the same file pre-registers the periods
that follow, each with the shape of the top-level period (its own window, yardstick, experiments and Holm family). The
top-level period stays where it was, so its pre-registration and its output files (read by Jarvis) are unchanged; a
next period is written to ``period_experiments_<id>_latest.*`` and is ``not_started`` before its first session.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
import sqlite3
import statistics
from typing import Any, Callable
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "period_experiments.json"
DB = ROOT / "data" / "paper_learning.db"
OUT_JSON = ROOT / "output" / "paper_learning" / "period_experiments_latest.json"
OUT_MD = ROOT / "output" / "paper_learning" / "period_experiments_latest.md"
NEW_YORK = ZoneInfo("America/New_York")
KINDS = {"cell_vs_book", "tag_in_cell", "hold_in_cell", "entry_vs_open"}
Bars = Callable[[str, date], "tuple[float, float, float] | None"]  # a session's open, low and high
FILL_TOLERANCE = 0.02
UNKNOWN = {None, "", "unknown"}


PERIOD_KEYS = ("period", "yardstick", "min_sessions", "alpha", "correction", "experiments")


def load_config(path: Path = CONFIG) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    blocks = period_configs(config)
    ids = [exp["id"] for block in blocks for exp in block["experiments"]]
    if len(ids) != len(set(ids)):
        raise ValueError("an experiment id repeats across the periods")
    if len({block["period"]["id"] for block in blocks}) != len(blocks):
        raise ValueError("a period id repeats")
    for block in blocks:
        _check_period(block)
    for before, after in zip(blocks, blocks[1:]):
        if date.fromisoformat(after["period"]["start"]) <= date.fromisoformat(before["period"]["end"]):
            raise ValueError(f"period {after['period']['id']} must start after {before['period']['id']} ends")
    _check_repeats(blocks)
    return config


def _check_repeats(blocks: list[dict[str, Any]]) -> None:
    """A lesson measured again in a later period (code review 2026-12-10: E1b's lesson in P2-A2) is allowed only when
    that experiment names the earlier one it repeats (``repeats``), which must hold the lesson; Jarvis then changes no
    status on the earlier verdict (``jarvis_decisions.period_proposals``)."""
    owner: dict[str, str] = {}  # lesson -> the earlier period's experiment that holds it
    for block in blocks:
        here: dict[str, str] = {}
        for exp in block["experiments"]:
            earlier = {owner[i] for i in exp["lesson_ids"] if i in owner}
            declared = exp.get("repeats")
            if earlier and declared not in earlier:
                raise ValueError(f"experiment {exp['id']}: a lesson of {sorted(earlier)} needs \"repeats\" naming it")
            if declared is not None and declared not in earlier:
                raise ValueError(f"experiment {exp['id']}: repeats {declared!r}, which holds none of its lessons")
            here.update({i: exp["id"] for i in exp["lesson_ids"]})
        owner.update(here)


def period_configs(config: dict[str, Any]) -> list[dict[str, Any]]:
    """The top-level period and every next period, each as a standalone period config ``judge`` accepts."""
    first = {k: config[k] for k in PERIOD_KEYS if k in config}
    return [first, *[dict(block) for block in config.get("next_periods") or []]]


def _check_period(config: dict[str, Any]) -> None:
    period = config["period"]
    start, end, judge = (date.fromisoformat(period[k]) for k in ("start", "end", "judge_date"))
    if not start <= end < judge:
        raise ValueError("period: start <= end < judge_date")
    seen: set[str] = set()
    for exp in config["experiments"]:
        if exp["id"] in seen:
            raise ValueError(f"experiment {exp['id']} repeated")
        seen.add(exp["id"])
        if exp["kind"] not in KINDS:
            raise ValueError(f"experiment {exp['id']}: unknown kind {exp['kind']!r}")
        if exp["lean"] not in {"worse", "better"}:
            raise ValueError(f"experiment {exp['id']}: lean must be worse or better")
        if not isinstance(exp.get("beta_adjusted", False), bool):
            raise ValueError(f"experiment {exp['id']}: beta_adjusted must be true or false")
        if exp["kind"] == "tag_in_cell" and (not exp.get("tag") or exp.get("value") in UNKNOWN):
            raise ValueError(f"experiment {exp['id']}: tag_in_cell needs a tag and a known value")
        if exp["kind"] == "entry_vs_open" and any(exp.get(k) for k in ("agent", "playbook", "direction", "beta_adjusted")):
            raise ValueError(f"experiment {exp['id']}: entry_vs_open covers every strategy and is not beta-adjusted")
        if exp["kind"] == "hold_in_cell":
            short, long = exp.get("short") or {}, exp.get("long") or {}
            if not all(m.get("holding_class") and m.get("rule") for m in (short, long)) or short == long:
                raise ValueError(f"experiment {exp['id']}: hold_in_cell needs two different holds")
        if exp.get("judge_date") and date.fromisoformat(exp["judge_date"]) <= end:
            raise ValueError(f"experiment {exp['id']}: its judge_date must come after the period's end")


def measure(spec: dict[str, Any]) -> tuple[str, str]:
    return str(spec["holding_class"]), str(spec["rule"])


def measures(config: dict[str, Any]) -> set[tuple[str, str]]:
    """Every (holding class, rule) the period reads: the yardstick and the holds compared in ``hold_in_cell``."""
    out = {measure(config["yardstick"])}
    for exp in config["experiments"]:
        if exp["kind"] == "hold_in_cell":
            out |= {measure(exp["short"]), measure(exp["long"])}
    return out


def load_rows(db: Path, wanted: set[tuple[str, str]]) -> list[dict[str, Any]]:
    """Every ledger record with at least one matured shadow hold among ``wanted`` (read-only); ``holds`` maps each
    matured (class, rule) to its excess over SPY, ``beta_holds`` to its beta-adjusted excess where beta is known.
    A hold that has not matured, or whose beta is unknown, is absent, never 0."""
    if not db.exists() or not wanted:
        return []
    uri = f"file:{db.as_posix()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        query = ("SELECT l.record_id, l.session_date, l.kind, l.record_json, h.holding_class, h.rule, h.excess_pct, {}"
                 " FROM paper_trade_ledger l JOIN paper_holding_shadows h USING(record_id)")
        try:
            rows = conn.execute(query.format("h.beta_excess_pct")).fetchall()
        except sqlite3.OperationalError:
            try:  # a table stored before the beta measure: no beta-adjusted holds
                rows = conn.execute(query.format("NULL")).fetchall()
            except sqlite3.OperationalError:  # tables not created yet
                return []
    out: dict[str, dict[str, Any]] = {}
    for record_id, session, kind, record_json, holding_class, rule, excess, beta_excess in rows:
        if excess is None or (holding_class, rule) not in wanted:
            continue
        row = out.get(record_id)
        if row is None:
            record = json.loads(record_json)
            row = out[record_id] = {"record_id": record_id, "session_date": str(session), "kind": kind,
                                    "agent": record.get("agent"), "playbook": record.get("playbook"),
                                    "direction": record.get("direction"), "categories": record.get("categories") or {},
                                    "holds": {}, "beta_holds": {}}
        row["holds"][(holding_class, rule)] = float(excess)
        if beta_excess is not None:
            row["beta_holds"][(holding_class, rule)] = float(beta_excess)
    return list(out.values())


def reached_miltos(record: dict[str, Any]) -> bool:
    """Whether an approval that did not enter was Miltos's to decide. One without an opening never reached him, and one
    the broker or the amount limit refused (``submit_failed``) was not held back by him: neither is his zero (code
    review 2026-12-14). Records before 2026-12-11 do not say who judged them; their order still waiting for the
    confirmation does."""
    status = record.get("order_status")
    if status == "submit_failed":
        return False
    judged = (record.get("miltos_confirmation") or {}).get("judged_by_miltos")
    return judged is True if judged is not None else status == "waiting_confirmation"


def load_entry_rows(db: Path, yardstick: tuple[str, str], bars: Bars) -> list[dict[str, Any]]:
    """Every approval that reached Miltos with a matured yardstick hold (read-only): its excess over SPY entered at the
    open and entered as Miltos did, and how much worse his fill was than the open."""
    if not db.exists():
        return []
    with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as conn:
        try:
            rows = conn.execute("SELECT l.record_id, l.session_date, l.kind, l.record_json, h.result_pct, h.spy_pct,"
                                " h.excess_pct FROM paper_trade_ledger l JOIN paper_holding_shadows h USING(record_id)"
                                " WHERE h.holding_class = ? AND h.rule = ? AND l.kind IN ('trade', 'approved_not_entered')",
                                yardstick).fetchall()
        except sqlite3.OperationalError:  # tables not created yet
            return []
    out = []
    for record_id, session, kind, record_json, result, spy, excess in rows:
        record = json.loads(record_json)
        if (record.get("miltos_confirmation") or {}).get("entry_mode") == "open" or None in (result, spy, excess):
            continue
        if kind != "trade" and not reached_miltos(record):
            continue
        row = {"record_id": record_id, "session_date": str(session), "agent": record.get("agent"),
               "playbook": record.get("playbook"), "direction": record.get("direction"), "open_excess": float(excess),
               "miltos_excess": 0.0, "delay_pct": None}
        if kind == "trade":
            fill = record.get("entry_price")
            bar = bars(str(record.get("ticker") or ""), date.fromisoformat(str(session)))
            if not fill or not bar or not bar[0] or row["direction"] not in {"long", "short"}:
                continue
            start, low, high = bar
            if not low * (1 - FILL_TOLERANCE) <= fill <= high * (1 + FILL_TOLERANCE):
                continue
            sign = 1.0 if row["direction"] == "long" else -1.0
            leave = start * (1 + sign * result / 100)
            row["miltos_excess"] = sign * (leave / fill - 1) * 100 - sign * spy
            row["delay_pct"] = sign * (fill / start - 1) * 100
        out.append(row)
    return out


def entry_side(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Side measures of ``entry_vs_open``: shown, never judged."""
    delays = [r["delay_pct"] for r in rows if r.get("delay_pct") is not None]
    cells: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for r in rows:
        cells.setdefault((str(r["agent"]), str(r["playbook"]), str(r["direction"])), []).append(r)
    return {"delay_trades": len(delays), "delay_mean_pct": round(statistics.fmean(delays), 3) if delays else None,
            "delay_median_pct": round(statistics.median(delays), 3) if delays else None,
            "by_cell": [{"agent": a, "playbook": p, "direction": d, "candidates": len(items),
                         "open_mean_pct": round(statistics.fmean(r["open_excess"] for r in items), 3),
                         "miltos_mean_pct": round(statistics.fmean(r["miltos_excess"] for r in items), 3)}
                        for (a, p, d), items in sorted(cells.items(), key=lambda c: (-len(c[1]), c[0]))]}


def in_cell(row: dict[str, Any], exp: dict[str, Any]) -> bool:
    return all(row.get(k) == exp[k] for k in ("agent", "playbook", "direction"))


def _scored(rows: list[dict[str, Any]], key: tuple[str, str], beta: bool = False) -> list[dict[str, Any]]:
    field = "beta_holds" if beta else "holds"
    return [{**r, "excess_pct": r[field][key]} for r in rows if key in (r.get(field) or {})]


def groups(rows: list[dict[str, Any]], exp: dict[str, Any], yardstick: tuple[str, str] = ("week", "fixed"),
           beta: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the lesson's group, the comparison group), each row with ``excess_pct`` on the measure that applies
    (beta-adjusted with ``beta``)."""
    if exp["kind"] == "entry_vs_open":  # the same approvals, as Miltos entered them against the open
        return ([{**r, "excess_pct": r["miltos_excess"]} for r in rows],
                [{**r, "excess_pct": r["open_excess"]} for r in rows])
    if exp["kind"] == "hold_in_cell":
        short, long = measure(exp["short"]), measure(exp["long"])
        field = "beta_holds" if beta else "holds"
        both = [r for r in rows if in_cell(r, exp) and short in (r.get(field) or {}) and long in (r.get(field) or {})]
        return _scored(both, short, beta), _scored(both, long, beta)
    rows = _scored(rows, yardstick, beta)
    if exp["kind"] == "cell_vs_book":
        return [r for r in rows if in_cell(r, exp)], [r for r in rows if not in_cell(r, exp)]
    cell = [r for r in rows if in_cell(r, exp)]
    known = [r for r in cell if r["categories"].get(exp["tag"]) not in UNKNOWN]
    return ([r for r in known if r["categories"][exp["tag"]] == exp["value"]],
            [r for r in known if r["categories"][exp["tag"]] != exp["value"]])


def daily_differences(inside: list[dict[str, Any]], rest: list[dict[str, Any]]) -> list[tuple[str, float]]:
    """(session, mean excess inside - mean excess rest) for every session where both groups have candidates."""
    def by_day(items: list[dict[str, Any]]) -> dict[str, list[float]]:
        out: dict[str, list[float]] = {}
        for r in items:
            out.setdefault(r["session_date"], []).append(r["excess_pct"])
        return out
    a, b = by_day(inside), by_day(rest)
    return [(d, statistics.fmean(a[d]) - statistics.fmean(b[d])) for d in sorted(a.keys() & b.keys())]


def one_sided_p(diffs: list[float], lean: str) -> float | None:
    """One-sided t-test of the daily differences against zero, in the lesson's direction; None below 3 days or with
    no spread (the test is undefined, not passed)."""
    if len(diffs) < 3:
        return None
    sd = statistics.stdev(diffs)
    if sd == 0:
        return None
    from scipy import stats

    t = statistics.fmean(diffs) / (sd / math.sqrt(len(diffs)))
    return float(stats.t.cdf(t, len(diffs) - 1) if lean == "worse" else stats.t.sf(t, len(diffs) - 1))


def holm(pvalues: dict[str, float | None]) -> dict[str, float | None]:
    """Holm step-down adjusted p-values over every test given; an undefined p is undefined in the result but still
    counts in m as p = 1 (pre-registered: m is the number of experiments, whatever is judged first)."""
    known = sorted(((1.0 if p is None else p, k) for k, p in pvalues.items()))
    m, out, running = len(known), {k: None for k in pvalues}, 0.0
    for i, (p, k) in enumerate(known):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = None if pvalues[k] is None else round(running, 6)
    return out


def not_started(config: dict[str, Any]) -> dict[str, Any]:
    """A pre-registered period whose first session has not come: nothing is measured or counted yet."""
    return {"schema": "ecosystem.period_experiments_result.v1", "generated_at": datetime.now(timezone.utc).isoformat(),
            "period": config["period"], "window": {"start": config["period"]["start"], "end": config["period"]["end"]},
            "baseline": False, "yardstick": config["yardstick"], "min_sessions": config["min_sessions"],
            "alpha": config["alpha"], "verdict": "not_started",
            "experiments": [{"id": e["id"], "title": e["title"], "lesson_ids": e["lesson_ids"], "lean": e["lean"],
                             "kind": e["kind"], "verdict": "not_started"} for e in config["experiments"]]}


def judge(config: dict[str, Any], rows: list[dict[str, Any]], *, today: date, start: date, end: date,
          baseline: bool = False, entry_rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    window = [r for r in rows if start.isoformat() <= r["session_date"] <= end.isoformat()]
    entries = [r for r in entry_rows or [] if start.isoformat() <= r["session_date"] <= end.isoformat()]
    judge_date = date.fromisoformat(config["period"]["judge_date"])
    final = not baseline and today >= judge_date
    yardstick = measure(config["yardstick"])
    results, raw, beta_raw = [], {}, {}
    for exp in config["experiments"]:
        inside, rest = groups(entries if exp["kind"] == "entry_vs_open" else window, exp, yardstick)
        diffs = daily_differences(inside, rest)
        values = [d for _, d in diffs]
        own_judge = date.fromisoformat(exp.get("judge_date") or config["period"]["judge_date"])
        exp_final = not baseline and today >= own_judge
        p_value = one_sided_p(values, exp["lean"])
        raw[exp["id"]] = p_value if (exp_final or baseline or not final) else None  # not judged yet: p = 1 for m
        results.append({"id": exp["id"], "title": exp["title"], "lesson_ids": exp["lesson_ids"], "lean": exp["lean"],
                        "kind": exp["kind"], "judge_date": own_judge.isoformat(), "final": exp_final,
                        "inside_candidates": len(inside), "rest_candidates": len(rest), "sessions": len(diffs),
                        "mean_daily_difference_pct": round(statistics.fmean(values), 3) if values else None,
                        "days_in_lesson_direction": sum(1 for d in values if (d < 0) == (exp["lean"] == "worse")),
                        "p_one_sided": None if p_value is None else round(p_value, 6)})
        if exp["kind"] == "entry_vs_open":
            results[-1]["side"] = entry_side(entries)
        if exp.get("beta_adjusted"):
            b_inside, b_rest = groups(window, exp, yardstick, beta=True)
            b_values = [d for _, d in daily_differences(b_inside, b_rest)]
            b_p = one_sided_p(b_values, exp["lean"])
            beta_raw[exp["id"]] = b_p if (exp_final or baseline or not final) else None
            results[-1]["beta"] = {"sessions": len(b_values),
                                   "mean_daily_difference_pct": round(statistics.fmean(b_values), 3) if b_values else None,
                                   "p_one_sided": None if b_p is None else round(b_p, 6)}
    adjusted, beta_adjusted = holm(raw), holm(beta_raw)
    alpha, min_sessions = float(config["alpha"]), int(config["min_sessions"])

    def leans(mean: float | None, lean: str) -> bool:
        return mean is not None and mean != 0 and (mean < 0) == (lean == "worse")

    for item in results:
        item["p_holm"] = adjusted[item["id"]]
        beta = item.get("beta")
        if beta is not None:
            beta["p_holm"] = beta_adjusted[item["id"]]
        beta_ok = beta is None or (beta["sessions"] >= min_sessions and leans(beta["mean_daily_difference_pct"],
                                                                                item["lean"])
                                   and beta["p_holm"] is not None and beta["p_holm"] < alpha)
        if baseline:
            item["verdict"] = "baseline"
        elif not item["final"]:
            item["verdict"] = "collecting"
        elif item["sessions"] < min_sessions or (beta is not None and beta["sessions"] < min_sessions):
            item["verdict"] = "insufficient_sample"
        elif (leans(item["mean_daily_difference_pct"], item["lean"]) and item["p_holm"] is not None
              and item["p_holm"] < alpha and beta_ok):
            item["verdict"] = "passed"
        else:
            item["verdict"] = "failed"
    return {"schema": "ecosystem.period_experiments_result.v1", "generated_at": datetime.now(timezone.utc).isoformat(),
            "period": config["period"], "window": {"start": start.isoformat(), "end": end.isoformat()},
            "baseline": baseline, "yardstick": config["yardstick"], "min_sessions": config["min_sessions"],
            "alpha": config["alpha"], "verdict": "judged" if final else ("baseline" if baseline else "collecting"),
            "experiments": results}


VERDICT_GR = {"not_started": "δεν ξεκίνησε", "baseline": "—", "collecting": "μαζεύει δείγμα", "passed": "πέρασε", "failed": "δεν πέρασε",
              "insufficient_sample": "λίγο δείγμα (μία παράταση: απόφαση του ιδιοκτήτη)"}


def markdown(result: dict[str, Any]) -> str:
    p, w = result["period"], result["window"]
    head = ("Δείγμα πριν την περίοδο (in sample, δεν κρίνει τίποτα)" if result["baseline"]
            else f"Περίοδος {p['id']}: {p['start']} έως {p['end']}, κρίση {p['judge_date']}")
    lines = ["# Πειράματα της περιόδου μέτρησης", "", head, "",
             f"Παράθυρο: {w['start']} έως {w['end']}. Μέτρο: {result['yardstick']['description']}. "
             f"Μία παρατήρηση ανά συνεδρία, μονόπλευρο t-test, διόρθωση Holm, α = {result['alpha']}, "
             f"τουλάχιστον {result['min_sessions']} συνεδρίες.", "",
             "| Πείραμα | Συνεδρίες | Μέση διαφορά/μέρα | Μέρες προς το δίδαγμα | p | p Holm | Ετυμηγορία |",
             "|---|---:|---:|---:|---:|---:|---|"]
    for e in result["experiments"]:
        if e["verdict"] == "not_started":
            lines.append(f"| {e['id']} {e['title']} | — | — | — | — | — | {VERDICT_GR['not_started']} |")
            continue
        lines.append(f"| {e['id']} {e['title']} | {e['sessions']} | {e['mean_daily_difference_pct']} | "
                     f"{e['days_in_lesson_direction']} | {e['p_one_sided']} | {e['p_holm']} | "
                     f"{VERDICT_GR[e['verdict']]} |")
    flagged = [e for e in result["experiments"] if e.get("beta")]
    if flagged:
        lines += ["", "Με διόρθωση beta (το πείραμα περνά μόνο αν περάσει και εδώ· Holm μόνο σε αυτά):", "",
                  "| Πείραμα | Συνεδρίες | Μέση διαφορά/μέρα | p | p Holm |", "|---|---:|---:|---:|---:|"]
        lines += [f"| {e['id']} | {e['beta']['sessions']} | {e['beta']['mean_daily_difference_pct']} | "
                  f"{e['beta']['p_one_sided']} | {e['beta']['p_holm']} |" for e in flagged]
    for e in (e for e in result["experiments"] if e.get("side")):
        side = e["side"]
        lines += ["", f"{e['id']}, για ενημέρωση: ο Miltos γέμισε {side['delay_mean_pct']}% χειρότερα από το άνοιγμα "
                      f"(διάμεσος {side['delay_median_pct']}%, {side['delay_trades']} είσοδοι).", "",
                  "| Στρατηγική | Εγκρίσεις | Στο άνοιγμα % | Με Miltos % |", "|---|---:|---:|---:|"]
        lines += [f"| {c['agent']} {c['playbook']} {c['direction']} | {c['candidates']} | {c['open_mean_pct']} | "
                  f"{c['miltos_mean_pct']} |" for c in side["by_cell"]]
    lines += ["", "Τίποτα από αυτά δεν αλλάζει σκορ, όρια ή εντολές· ό,τι περάσει γίνεται πρόταση προς τον ιδιοκτήτη."]
    return "\n".join(lines) + "\n"


def stored_bars(directory: Path) -> Bars:
    import holding_shadow

    frames = holding_shadow.store_frames(directory)

    def bars(ticker: str, day: date) -> tuple[float, float, float] | None:
        frame = frames(ticker)
        found = None if frame is None else frame[frame.index.date == day]
        if found is None or not len(found):
            return None
        bar = found.iloc[0]
        return float(bar["Open"]), float(bar["Low"]), float(bar["High"])

    return bars


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Judge the measurement period's pre-registered experiments.")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--baseline", action="store_true", help="the same test on the sessions before the period")
    parser.add_argument("--today", default=None, help="YYYY-MM-DD (default: today in New York)")
    parser.add_argument("--db", type=Path, default=None, help="paper ledger (default: <root>/data/paper_learning.db)")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    config = load_config(root / CONFIG.name)
    today = date.fromisoformat(args.today) if args.today else datetime.now(NEW_YORK).date()
    blocks = period_configs(config)
    rows = load_rows(args.db or root / "data" / DB.name, set().union(*(measures(b) for b in blocks)))
    out_json = root / OUT_JSON.relative_to(ROOT)
    out_md = root / OUT_MD.relative_to(ROOT)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    for index, block in enumerate(blocks):
        if args.baseline and index:
            break  # the baseline is the first period's in-sample check only
        start, end = date.fromisoformat(block["period"]["start"]), date.fromisoformat(block["period"]["end"])
        if args.baseline:
            start, end = date.min, date.fromordinal(start.toordinal() - 1)
        waiting = bool(index) and today < start
        entry = (load_entry_rows(args.db or root / "data" / DB.name, measure(block["yardstick"]),
                                 stored_bars(root / "data" / "price_history"))
                 if not waiting and any(e["kind"] == "entry_vs_open" for e in block["experiments"]) else None)
        result = (not_started(block) if waiting
                  else judge(block, rows, today=today, start=start, end=end, baseline=args.baseline, entry_rows=entry))
        name = "period_experiments_baseline" if args.baseline else (
            "period_experiments_latest" if not index else f"period_experiments_{block['period']['id']}_latest")
        out_json.with_name(f"{name}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        out_md.with_name(f"{name}.md").write_text(markdown(result), encoding="utf-8")
        print(f"PERIOD {block['period']['id']} {result['verdict']} "
              + " ".join(f"{e['id']}={e['verdict']}" for e in result["experiments"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
