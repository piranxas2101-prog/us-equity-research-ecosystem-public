"""Sokratis's daily suggestions to the traders (owner 2026-11-30: "Sokratis proposes to the traders whatever is
needed, without approval - only proposes").

Every morning, for each trade the traders propose for the day, Sokratis lists what his lessons (in shadow or waiting,
the ones he already teaches) suggest for it: **avoid**, **prefer**, **one slot a day** for the strategy, **hold about
a week**, or **close the same day** (never for a swing long: the owner's rule of 2026-11-05). A suggestion that depends on something not known in the morning (e.g. the pre-market gap) is written
as a condition ("if premarket_gap = against_large"). Nothing is approved and nothing changes: no trader, gate or order
reads these suggestions; they are a written proposal beside each trade.

After the sessions, ``evaluate`` measures whether the suggestions were right, out of sample (a lesson counts only on
sessions after it was created) and on one yardstick for every idea: the excess over SPY of a fixed 5-session hold
(``paper_holding_shadows`` week / fixed). Each session is one observation: the mean of the ideas Sokratis would have
had avoided (or preferred) minus the mean of the other ideas that day. A hold suggestion is measured on the same
ideas held both ways: the week hold minus the same-day close (or the reverse for "close the same day"). A condition on an unknown category does not
apply (unknown stays unknown) and is counted.

    python sokratis_suggestions.py suggest [--session-date YYYY-MM-DD]
    python sokratis_suggestions.py evaluate
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
import statistics
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
NEW_YORK = ZoneInfo("America/New_York")
OUT = Path("output") / "sokratis"
TRADERS = ("yankos", "periklis")
TASKS = ("paper_trading", "earnings_journal", "jarvis_learning")
OPEN = ("shadow", "candidate")
MEASURE = ("week", "fixed")
SAME_DAY = ("day", "fixed")
UNKNOWN = {None, "", "unknown"}
ACTION_GR = {"avoid": "απόφυγε", "prefer": "προτίμησε", "one_slot": "μία θέση τη μέρα για τη στρατηγική",
             "hold_week": "κράτα περίπου μία εβδομάδα", "close_same_day": "κλείσε την ίδια μέρα"}
# A week lesson of another exit rule (code review 2026-12-11): said and measured as its own rule, never as the fixed
# 5-session week (``hold_rule``; "fixed" when absent).
HOLD_RULE_GR = {"sma5": "κράτα ως το πρώτο κλείσιμο πέρα από τον μέσο 5 ημερών (έως 10 συνεδρίες)",
                "thesis": "κράτα έως μία εβδομάδα, κλείσε νωρίτερα αν σπάσει η θέση",
                "atr_bracket": "κράτα έως μία εβδομάδα με όρια ATR (στόχος και stop)"}
SAME_DAY_FIELD = {"excess_pct": "same_day_pct", "beta_excess_pct": "same_day_beta_pct"}


def hold_rule(suggestion: dict[str, Any]) -> str:
    return str(suggestion.get("hold_rule") or "fixed")


def action_label(suggestion: dict[str, Any]) -> str:
    """The suggestion in Greek; a week hold of another exit rule says its own rule."""
    action, rule = suggestion["action"], hold_rule(suggestion)
    if action == "hold_week" and rule != "fixed":
        return HOLD_RULE_GR.get(rule, f"κράτα έως μία εβδομάδα με τον κανόνα εξόδου {rule}")
    return ACTION_GR.get(action, action)


def versus(suggestion: dict[str, Any]) -> str:
    """The hold a week-hold lesson replaces (owner 2026-12-12): "day" (the same-day close) unless the lesson names
    another class (``hold_compare … week_vs_month`` replaces the month)."""
    return str(suggestion.get("versus") or "day")


def _other_side(idea: dict[str, Any], suggestion: dict[str, Any], field: str) -> float | None:
    cls = versus(suggestion)
    if cls == "day":
        return idea.get(SAME_DAY_FIELD[field])
    return ((((idea.get("class_holds") or {}).get(cls)) or {}).get("fixed") or {}).get(field)


def hold_gain(idea: dict[str, Any], suggestion: dict[str, Any], field: str = "excess_pct") -> float | None:
    """The hold the suggestion proposes minus the hold it replaces (``versus``: the same-day close, or the month for a
    ``week_vs_month`` lesson - owner 2026-12-12) on the yardstick ``field``, in the suggestion's own direction
    (positive = it was right); the week hold of the suggestion's own exit rule (code review 2026-12-11). None while
    either side is unknown (a pending SMA5 or month hold stays unknown, it is never replaced by another)."""
    other = _other_side(idea, suggestion, field)
    rule = hold_rule(suggestion)
    held = idea.get(field) if rule == "fixed" else (((idea.get("week_holds") or {}).get(rule)) or {}).get(field)
    if held is None or other is None:
        return None
    gain = held - other
    return gain if suggestion["action"] == "hold_week" else -gain


def hold_last_exit(idea: dict[str, Any], suggestion: dict[str, Any]) -> str | None:
    """The last session of both holds a hold lesson compares (None while either is unknown): the traders' test reads
    a comparison only once both ended before its date."""
    rule = hold_rule(suggestion)
    held = idea.get("hold_exit_date") if rule == "fixed" else \
        (((idea.get("week_holds") or {}).get(rule)) or {}).get("exit_date")
    cls = versus(suggestion)
    other = idea.get("session_date") if cls == "day" else \
        ((((idea.get("class_holds") or {}).get(cls)) or {}).get("fixed") or {}).get("exit_date")
    if held is None or other is None:
        return None
    return max(str(held), str(other))
# The results journal's tags whose ledger category has another name (feature_registry.periodic_results): without it
# the runway lessons looked for "results_runway_bucket", which no record carries (code review 2026-12-01).
JOURNAL_TO_LEDGER = {"runway_bucket": "results_runway"}
# The five sides of the market (trend, mood, ...) are not stored in the ledger: learning reads them per session from
# this timeline (paper_learning.attach_market_reading), and so does Sokratis.
MARKET_TIMELINE = Path("output") / "market_state_review_latest.json"


def _journal_key(tag: str) -> str:
    """The ledger category that carries a results-journal tag (press-release tags keep their own name)."""
    return tag if tag.startswith("pr_") else JOURNAL_TO_LEDGER.get(tag, f"results_{tag}")


def attach_market(root: Path, ideas: list[dict[str, Any]]) -> None:
    """Each idea read with the market as it stood the night before its session, exactly as learning reads it when it
    makes the market_* lessons (code review 2026-12-01: without it every market_* condition stayed unknown, so those
    lessons were never proposed, measured or followed). A side not known stays "unknown"."""
    import paper_learning

    paper_learning.attach_market_reading(ideas, paper_learning.load_market_timeline(root / MARKET_TIMELINE))


LEDGER_SAMPLE = 2000  # the latest ledger records whose category names tell what a record carries


def ledger_fields(root: Path, ideas: list[dict[str, Any]], session: date) -> set[str]:
    """The categories a ledger record can carry: the morning board's and the market's, every registered data
    source's, and whatever the ledger itself adds at the entry (pre-open recheck, a return after demotion, standing...)
    - read from its latest records. A condition on any other field can never be known; it is reported as such, not as
    waiting for the pre-open."""
    import feature_registry

    fields = {k for idea in ideas for k in (idea.get("categories") or {})}
    try:
        fields |= set(feature_registry.load(root / "output")("", session))
    except Exception:  # noqa: BLE001 - a broken source only narrows what is reported as knowable
        pass
    db = root / "data" / "paper_learning.db"
    if db.exists():
        try:
            with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as conn:
                for (payload,) in conn.execute("SELECT record_json FROM paper_trade_ledger ORDER BY rowid DESC LIMIT ?",
                                               (LEDGER_SAMPLE,)):
                    fields |= set((json.loads(payload).get("categories") or {}))
        except (sqlite3.Error, ValueError):
            pass
    return fields


def parse(lesson: dict[str, Any]) -> dict[str, Any] | None:
    """A lesson as a suggestion: action, scope (agent / playbook / direction) and condition {field: value}; None for a
    lesson that suggests nothing to a trader (Giannis's, the position monitor's, control-team ones)."""
    criterion, agent = str(lesson["criterion_id"]), str(lesson["target_agent"])
    parts = criterion.split(":")
    base = {"lesson_id": lesson["lesson_id"], "status": lesson["status"], "created": str(lesson["created_at"])[:10],
            "text": lesson.get("proposed_change") or criterion, "criterion_id": criterion}
    if parts[0] == "category" and len(parts) == 6 and "=" in parts[5] and parts[1] in ("avoid", "prefer"):
        tag, value = parts[5].split("=", 1)
        return {**base, "action": parts[1], "scope": {"agent": parts[2], "playbook": parts[3], "direction": parts[4]},
                "condition": {tag: value}}
    if parts[0] == "live_strategy_underperforms" and len(parts) == 4:
        return {**base, "action": "one_slot", "scope": {"agent": parts[1], "playbook": parts[2], "direction": parts[3]},
                "condition": {}}
    if parts[0] == "hold_compare" and len(parts) == 5 and parts[4].startswith("week_vs_"):
        # owner 2026-12-12: measured against the class it replaces (week_vs_month: a week against a month)
        return {**base, "action": "hold_week", "scope": {"agent": parts[1], "playbook": parts[2], "direction": parts[3]},
                "condition": {}, "versus": parts[4].removeprefix("week_vs_")}
    if parts[0] == "holding_by_category" and len(parts) == 4 and parts[1] == "week" and "=" in parts[2] \
            and agent in TRADERS:
        tag, value = parts[2].split("=", 1)
        return {**base, "action": "hold_week" if parts[3] == "prefer" else "close_same_day", "scope": {"agent": agent},
                "condition": {tag: value}}
    if parts[0] == "holding_class" and len(parts) == 6 and parts[4] == "week":
        return {**base, "action": "hold_week", "scope": {"agent": parts[1], "playbook": parts[2], "direction": parts[3]},
                "condition": {}, "hold_rule": parts[5]}
    if parts[0] == "results_entry" and len(parts) == 4 and "=" in parts[2] and agent in TRADERS:
        tag, value = parts[2].split("=", 1)
        return {**base, "action": "avoid" if parts[3] == "worse" else "prefer",
                "scope": {"agent": agent, "direction": "long"},
                "condition": {_journal_key(tag): value, "results_this_week": "yes"}}
    if parts[0] == "jarvis_loss_rule" and len(parts) == 2:
        pairs = dict(p.split("=", 1) for p in parts[1].split("|") if "=" in p)
        scope = {k: pairs.pop(k) for k in ("agent", "playbook", "direction") if k in pairs}
        return {**base, "action": "avoid", "scope": scope, "condition": pairs}
    return None


def load_suggestions(db: Path) -> tuple[list[dict[str, Any]], int]:
    """(the suggestions of every open lesson, how many open lessons suggest nothing to a trader)."""
    if not db.exists():
        return [], 0
    try:
        with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as conn:
            marks = ",".join("?" for _ in TASKS)
            rows = conn.execute(
                "SELECT lesson_id, target_agent, task_id, criterion_id, status, proposal_json, created_at FROM "
                f"agent_lesson_candidates WHERE task_id IN ({marks}) AND status IN ('shadow','candidate')",
                TASKS).fetchall()
    except sqlite3.Error:
        return [], 0
    out, skipped = [], 0
    for lesson_id, agent, task, criterion, status, proposal, created in rows:
        item = parse({"lesson_id": lesson_id, "target_agent": agent, "criterion_id": criterion, "status": status,
                      "created_at": created, "proposed_change": json.loads(proposal or "{}").get("proposed_change")})
        if item is None:
            skipped += 1
        else:
            out.append(item)
    return sorted(out, key=lambda s: s["lesson_id"]), skipped


def taught_not_proposed(db: Path) -> dict[str, int]:
    """Open lessons about a trader that never become a daily proposal, by family (owner 2026-12-12, RULES_REVIEW
    section 38): a review's entry or exit finding (``sbs_review``, ``cbs_review``, ``prb_review``...), a month or
    quarter hold. Sokratis teaches them; making one real needs code and its own measurement, not the traders' test."""
    if not db.exists():
        return {}
    try:
        with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as conn:
            marks = ",".join("?" for _ in TASKS)
            rows = conn.execute(
                "SELECT lesson_id, target_agent, criterion_id, status, created_at FROM agent_lesson_candidates "
                f"WHERE task_id IN ({marks}) AND status IN ('shadow','candidate')", TASKS).fetchall()
    except sqlite3.Error:
        return {}
    out: dict[str, int] = {}
    for lesson_id, agent, criterion, status, created in rows:
        criterion = str(criterion)
        about_trader = agent in TRADERS or any(f":{t}:" in f":{criterion}:" for t in TRADERS)
        if about_trader and parse({"lesson_id": lesson_id, "target_agent": agent, "criterion_id": criterion,
                                   "status": status, "created_at": created}) is None:
            family = criterion.split(":")[0]
            out[family] = out.get(family, 0) + 1
    return dict(sorted(out.items()))


def swing_longs(root: Path) -> set[str]:
    try:
        config = json.loads((root / "scanner_config.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return set()
    return set((config.get("paper_session") or {}).get("swing_long_playbooks") or [])


def in_scope(idea: dict[str, Any], suggestion: dict[str, Any], swing: set[str] = frozenset()) -> bool:
    if idea.get("direction") == "long" and idea.get("playbook") in swing:
        if suggestion["action"] == "close_same_day":
            return False  # owner 2026-11-05: a swing long never closes the same day; Sokratis does not suggest it
        if suggestion["action"] == "hold_week" and versus(suggestion) == "day":
            return False  # owner 2026-12-12: a week against the same day is no choice a swing long ever has
    return all(idea.get(k) == v for k, v in suggestion["scope"].items())


def _value(idea: dict[str, Any], field: str) -> Any:
    value = idea.get(field)
    if value in UNKNOWN or isinstance(value, dict):
        value = (idea.get("categories") or {}).get(field)
    if isinstance(value, dict):
        value = value.get("state")
    return None if value in UNKNOWN else str(value)


def condition_state(idea: dict[str, Any], suggestion: dict[str, Any]) -> str:
    """"met", "not_met" or "unknown" (a needed field not known yet / at all)."""
    state = "met"
    for field, wanted in suggestion["condition"].items():
        value = _value(idea, field)
        if value is None:
            state = "unknown"
        elif value != str(wanted):
            return "not_met"
    return state


# ---------------------------------------------------------------------------------------------------- morning

def candidates(root: Path, session: date | None = None,
               verdicts: tuple[str, ...] = ("candidate",)) -> list[dict[str, Any]]:
    """Today's trader candidates with the categories the morning board already tells (volatility, timing, score,
    sector, ...) - the ledger's own definitions; the rest (pre-market gap, results, market cap) stay unknown."""
    import paper_trade_ledger

    session = session or datetime.now(NEW_YORK).date()
    out = []
    for agent in TRADERS:
        try:
            payload = json.loads((root / "output" / f"{agent}_strategy_latest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for row in payload.get("results") or []:
            verdict = row.get("post_gate_verdict")
            direction = str(row.get("trade_direction") or "").lower()
            if verdict not in verdicts or direction not in ("long", "short"):
                continue
            out.append({"agent": agent, "ticker": str(row.get("ticker") or "").upper(),
                        "playbook": row.get("playbook_name"), "direction": direction, "verdict": verdict,
                        "categories": paper_trade_ledger.categories(row, {}, {}, None, None, session),
                        "signal_score": row.get("signal_score"), "session_date": session.isoformat()})
    attach_market(root, out)  # last night's reading is known in the morning
    return out


def _notes(idea: dict[str, Any], usable: list[dict[str, Any]], swing: set[str]) -> tuple[list[dict[str, Any]], int]:
    """The suggestions met by this idea, and how many wait on what the morning does not know yet."""
    notes, pending = [], 0
    for s in usable:
        if not in_scope(idea, s, swing):
            continue
        state = condition_state(idea, s)
        if state == "unknown":
            pending += 1  # depends on what the morning does not know yet (gap, results, market cap...)
        elif state == "met":
            notes.append({"lesson_id": s["lesson_id"], "action": s["action"], "status": s["status"], "text": s["text"],
                          **({"hold_rule": s["hold_rule"]} if "hold_rule" in s else {}),
                          **({"versus": s["versus"]} if "versus" in s else {})})
    return notes, pending


def suggest(root: Path, session: date) -> dict[str, Any]:
    import sokratis_watch

    suggestions, skipped = load_suggestions(root / "data" / "market_intel.db")
    everything = candidates(root, session, ("candidate", "watch"))
    ideas = [i for i in everything if i["verdict"] == "candidate"]
    watch = [i for i in everything if i["verdict"] == "watch"]
    # owner 2026-12-01: the watch ideas too, to learn from ~7x more examples; kept in their own store, measured apart
    recorded = sokratis_watch.record(root, session, watch)
    swing = swing_longs(root)
    known = ledger_fields(root, everything, session)
    never: dict[str, int] = {}
    usable = []
    for s in suggestions:
        missing = sorted(f for f in s["condition"] if f not in known)
        for field in missing:
            never[field] = never.get(field, 0) + 1
        if not missing:
            usable.append(s)
    rows, pending_total = [], 0
    for idea in ideas:
        notes, pending = _notes(idea, usable, swing)
        pending_total += pending
        if notes:
            rows.append({**{k: idea[k] for k in ("agent", "ticker", "playbook", "direction")}, "suggestions": notes,
                         "pending": pending})
    # the watch ideas' suggestions, apart: "rows" stays the candidates', which the traders' rehearsal reads
    watch_rows = []
    for idea in watch:
        notes, _ = _notes(idea, usable, swing)
        if notes:
            watch_rows.append({**{k: idea[k] for k in ("agent", "ticker", "playbook", "direction")},
                               "suggestions": [{"lesson_id": n["lesson_id"], "action": n["action"]} for n in notes]})
    result = {"schema": "ecosystem.sokratis_suggestions.v1", "session_date": session.isoformat(),
              "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
              "candidates": len(ideas), "with_suggestions": len(rows), "lessons_used": len(suggestions),
              "watch": len(watch), "watch_with_suggestions": len(watch_rows), "watch_recorded": recorded,
              "pending_on_later_data": pending_total,
              # lessons on a field no ledger record carries: never applicable until that field is recorded
              "lessons_never_applicable": dict(sorted(never.items())),
              "lessons_not_for_traders": skipped,
              "lessons_taught_not_proposed": taught_not_proposed(root / "data" / "market_intel.db"),
              "rows": rows, "watch_rows": watch_rows,
              "watch_lessons": {s["lesson_id"]: {"action": s["action"], "text": s["text"]} for s in usable
                                if any(n["lesson_id"] == s["lesson_id"] for r in watch_rows for n in r["suggestions"])},
              "authority": "proposal only: no trader, gate or order reads this; nothing is switched on or off"}
    folder = root / OUT
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"suggestions_{session.isoformat()}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                                     encoding="utf-8")
    (folder / "suggestions_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "suggestions_latest.md").write_text(render_suggestions(result), encoding="utf-8")
    return result


def render_suggestions(result: dict[str, Any]) -> str:
    lines = [f"# Ο Sokratis προτείνει · συνεδρία {result['session_date']}", "",
             "Μόνο πρόταση: κανένας trader, έλεγχος ή εντολή δεν τη διαβάζει. Μετριέται μετά τη συνεδρία.", "",
             f"Υποψήφιοι {result['candidates']} · με πρόταση {result['with_suggestions']} · διδάγματα "
             f"{result['lessons_used']} · προτάσεις που εξαρτώνται από στοιχεία του pre-open (κενό, αποτελέσματα, "
             f"μέγεθος) {result['pending_on_later_data']}: κρίνονται μετά τη συνεδρία.", ""]
    never = result.get("lessons_never_applicable") or {}
    if never:
        lines += ["Διδάγματα σε πεδίο που δεν καταγράφεται σε καμία εγγραφή, άρα δεν εφαρμόζονται ποτέ: "
                  + ", ".join(f"{field} ({n})" for field, n in never.items()) + ".", ""]
    taught = result.get("lessons_taught_not_proposed") or {}
    if taught:
        lines += ["Διδάγματα για τους traders που διδάσκονται αλλά δεν γίνονται ποτέ πρόταση (θέλουν κώδικα και δική "
                  "τους μέτρηση, όχι το test των traders): " + ", ".join(f"{k} ({n})" for k, n in taught.items()) + ".",
                  ""]
    for row in result["rows"]:
        lines.append(f"## {row['agent']} · {row['ticker']} · {row['playbook']} ({row['direction']})")
        for s in row["suggestions"]:
            lines.append(f"- {action_label(s)} — {s['text']} "
                         f"({'shadow' if s['status'] == 'shadow' else 'σε αναμονή'})")
        lines.append("")
    watch_rows = result.get("watch_rows") or []
    if result.get("watch"):
        per_lesson: dict[str, int] = {}
        for row in watch_rows:
            for s in row["suggestions"]:
                per_lesson[s["lesson_id"]] = per_lesson.get(s["lesson_id"], 0) + 1
        lessons = result.get("watch_lessons") or {}
        lines += [f"## Ιδέες watch (μόνο για μάθηση): {result['watch']} · με πρόταση {len(watch_rows)}", "",
                  "Δεν τις ανοίγουν οι traders. Καταγράφονται χωριστά και μετριούνται με το ίδιο μέτρο "
                  "(5 συνεδρίες έναντι SPY), για να μαθαίνει ο Sokratis από περισσότερα παραδείγματα.", ""]
        for lesson_id, n in sorted(per_lesson.items(), key=lambda kv: (-kv[1], kv[0])):
            lesson = lessons.get(lesson_id) or {"action": "", "text": lesson_id}
            lines.append(f"- {n} ιδέες watch: {ACTION_GR.get(lesson['action'], lesson['action'])} — {lesson['text']}")
        lines.append("")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------- evaluate

def load_ideas(db: Path, root: Path | None = None) -> list[dict[str, Any]]:
    """Every ledger idea with its matured 5-session shadow hold (read-only; an idea without it is left out), and its
    same-day close when matured (``same_day_pct``, None while unknown). Both also beta-adjusted (owner 2026-12-10:
    ``beta_excess_pct``, ``same_day_beta_pct``; None while unknown, and for a table stored before the beta measure).
    ``hold_exit_date``: the last session of the fixed week hold.
    ``class_holds``: the longer classes' holds ({class: {rule: {excess_pct, beta_excess_pct, exit_date}}}).
    ``week_holds``: the week holds of the other exit rules ({rule: {excess_pct, beta_excess_pct, exit_date}}),
    which a hold lesson of that rule is measured on (code review 2026-12-11).
    With ``root``, each idea also carries the market's five sides as learning reads them (``attach_market``)."""
    if not db.exists():
        return []
    try:
        with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(paper_holding_shadows)").fetchall()}
            beta = ("w.beta_excess_pct", "d.beta_excess_pct") if "beta_excess_pct" in columns else ("NULL", "NULL")
            exit_date = "w.exit_date" if "exit_date" in columns else "NULL"
            rows = conn.execute(
                f"SELECT l.record_id, l.session_date, l.record_json, w.excess_pct, d.excess_pct, {beta[0]}, {beta[1]},"
                f" {exit_date}"
                " FROM paper_trade_ledger l "
                "JOIN paper_holding_shadows w ON w.record_id=l.record_id AND w.holding_class=? AND w.rule=? "
                "LEFT JOIN paper_holding_shadows d ON d.record_id=l.record_id AND d.holding_class=? AND d.rule=?",
                (*MEASURE, *SAME_DAY)).fetchall()
            other_beta = "beta_excess_pct" if "beta_excess_pct" in columns else "NULL"
            other_exit = "exit_date" if "exit_date" in columns else "NULL"
            others: dict[str, dict[str, dict[str, Any]]] = {}
            classes: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
            for record_id, cls, rule, excess, beta_excess, ended in conn.execute(
                    f"SELECT record_id, holding_class, rule, excess_pct, {other_beta}, {other_exit}"
                    " FROM paper_holding_shadows WHERE holding_class NOT IN (?, ?) OR (holding_class=? AND rule<>?)",
                    (MEASURE[0], SAME_DAY[0], MEASURE[0], MEASURE[1])).fetchall():
                value = {"excess_pct": None if excess is None else float(excess),
                         "beta_excess_pct": None if beta_excess is None else float(beta_excess),
                         "exit_date": None if ended is None else str(ended)}
                if cls == MEASURE[0]:
                    others.setdefault(str(record_id), {})[str(rule)] = value
                else:
                    classes.setdefault(str(record_id), {}).setdefault(str(cls), {})[str(rule)] = value
    except sqlite3.Error:
        return []
    out = []
    for record_id, session, payload, excess, same_day, beta_excess, same_day_beta, exit_date in rows:
        if excess is None:
            continue
        record = json.loads(payload)
        out.append({**record, "session_date": str(session), "excess_pct": float(excess),
                    "same_day_pct": None if same_day is None else float(same_day),
                    "beta_excess_pct": None if beta_excess is None else float(beta_excess),
                    "same_day_beta_pct": None if same_day_beta is None else float(same_day_beta),
                    "week_holds": others.get(str(record_id), {}),
                    # the longer classes (month, quarter), which a week_vs_<class> lesson is measured against
                    "class_holds": classes.get(str(record_id), {}),
                    # the fixed week hold's last session: the traders' test reads only holds ended before its date
                    # (owner 2026-12-12); unknown for a table without it, and then never read under a date
                    "hold_exit_date": None if exit_date is None else str(exit_date)})
    if root is not None:
        attach_market(root, out)
    return out


def comparable(idea: dict[str, Any], suggestion: dict[str, Any]) -> bool:
    """Whether the idea may stand on either side of an ``avoid`` / ``prefer`` comparison (owner 2026-12-28, RULES_REVIEW
    section 52). A lesson about a company's results ("weak results this week") is compared only with the companies that
    also announced that week: a week with results moves a stock by itself, whatever the results said. A lesson about
    having results at all has no other condition and still reads every idea."""
    wanted = suggestion["condition"].get("results_this_week")
    if wanted is None or len(suggestion["condition"]) == 1:
        return True
    return _value(idea, "results_this_week") == str(wanted)


def fair_days(flagged: list[dict[str, Any]], rest: list[dict[str, Any]]) -> tuple[dict[str, float], int]:
    """({session: flagged minus rest}, how many flagged ideas had something to be compared with). Compared only inside
    the same trader, strategy, side and results-week state (owner 2026-12-28): against everything else, the difference
    was mostly one strategy against another. A session's figure weighs each group by a*b/(a+b)."""
    groups: dict[tuple[Any, ...], tuple[list[float], list[float]]] = {}
    for side, ideas in enumerate((flagged, rest)):
        for idea in ideas:
            key = (idea["session_date"], idea.get("agent"), idea.get("playbook"), idea.get("direction"),
                   _value(idea, "results_this_week"))
            groups.setdefault(key, ([], []))[side].append(idea["excess_pct"])
    days: dict[str, list[tuple[float, float]]] = {}
    compared = 0
    for key, (a, b) in groups.items():
        if a and b:
            compared += len(a)
            days.setdefault(key[0], []).append((statistics.fmean(a) - statistics.fmean(b), len(a) * len(b) / (len(a) + len(b))))
    return {day: sum(d * w for d, w in parts) / sum(w for _, w in parts) for day, parts in sorted(days.items())}, compared


def _daily(flagged: list[dict[str, Any]], rest: list[dict[str, Any]], windows: dict[str, int]) -> dict[str, Any]:
    days, compared = fair_days(flagged, rest)
    diffs = list(days.values())
    by_window: dict[int, list[float]] = {}
    for day, diff in days.items():
        by_window.setdefault(windows[day], []).append(diff)
    means = [statistics.fmean(v) for v in by_window.values()]
    interval = None
    if len(means) >= 3 and (sd := statistics.stdev(means)) > 0:
        from scipy import stats

        half = float(stats.t.ppf(0.975, len(means) - 1)) * sd / len(means) ** 0.5
        interval = [round(statistics.fmean(means) - half, 3), round(statistics.fmean(means) + half, 3)]
    return {"ideas": len(flagged), "ideas_compared": compared, "sessions": len(diffs),
            "mean_daily_difference_pct": round(statistics.fmean(diffs), 3) if diffs else None,
            "sessions_below_rest": sum(1 for d in diffs if d < 0),
            # consecutive 5-session holds overlap, so luck is judged on 5-session windows, not on sessions
            "windows": len(means), "interval_95_pct": interval}


VERDICT_GR = {"luck": "δεν ξεχωρίζει από την τύχη", "small_sample": "λίγο δείγμα ακόμα",
              "unknown": "άγνωστο ακόμα αν ξεχωρίζει από την τύχη"}


def verdict(action: str, cell: dict[str, Any]) -> str:
    """What a measured ``avoid`` / ``prefer`` cell may be called: "luck" while its 95% interval holds zero,
    "small_sample" under the traders' test's own minimum of windows, else "right" or "wrong"; "unknown" without an
    interval."""
    import trader_advice

    interval = cell.get("interval_95_pct")
    if cell.get("mean_daily_difference_pct") is None or not interval:
        return "unknown"
    if interval[0] <= 0 <= interval[1]:
        return "luck"
    if (cell.get("windows") or 0) < trader_advice.TEST["min_windows"]:
        return "small_sample"
    return "right" if (interval[0] > 0) == (action == "prefer") else "wrong"


def measure(suggestions: list[dict[str, Any]], ideas: list[dict[str, Any]], swing: set[str]) -> dict[str, Any]:
    """The suggestions measured on these ideas (out of sample, one observation per session, ``fair_days``)."""
    import trader_advice

    windows = trader_advice.windows_of(ideas)
    flags: dict[str, set[str]] = {"avoid": set(), "prefer": set()}
    hold_gains: dict[str, list[tuple[str, float]]] = {"hold_week": [], "close_same_day": []}
    unknown = 0
    per_lesson: dict[str, list[float]] = {}
    for idea in ideas:
        held: set[str] = set()
        for s in suggestions:
            if idea["session_date"] <= s["created"] or not in_scope(idea, s, swing):
                continue  # out of sample only: a lesson counts on the sessions after it was created
            if s["action"] not in flags and s["action"] not in hold_gains:
                continue
            state = condition_state(idea, s)
            if state == "unknown":
                unknown += 1
                continue
            if state != "met":
                continue
            if s["action"] in flags:
                flags[s["action"]].add(idea["record_id"])
                per_lesson.setdefault(s["lesson_id"], []).append(idea["excess_pct"])
            elif s["action"] not in held and (gain := hold_gain(idea, s)) is not None:
                held.add(s["action"])
                hold_gains[s["action"]].append((idea["session_date"], gain))
    result: dict[str, Any] = {"ideas": len(ideas), "unknown_conditions": unknown}
    for action in ("avoid", "prefer"):
        flagged = [i for i in ideas if i["record_id"] in flags[action]]
        rest = [i for i in ideas if i["record_id"] not in flags[action]]
        result[action] = _daily(flagged, rest, windows)
    for action, pairs in hold_gains.items():
        by: dict[str, list[float]] = {}
        for day, gain in pairs:
            by.setdefault(day, []).append(gain)
        daily = [statistics.fmean(v) for v in by.values()]
        result[action] = {"ideas": len(pairs), "sessions": len(daily),
                          "mean_daily_gain_pct": round(statistics.fmean(daily), 3) if daily else None,
                          "sessions_right": sum(1 for d in daily if d > 0)}
    names = {s["lesson_id"]: s for s in suggestions}
    result["lessons"] = sorted(({"lesson_id": k, "action": names[k]["action"], "text": names[k]["text"],
                                 "ideas": len(v), "mean_excess_pct": round(statistics.fmean(v), 3)}
                                for k, v in per_lesson.items()), key=lambda x: -x["ideas"])
    return result


def evaluate(root: Path) -> dict[str, Any]:
    """The candidates' measurement at the top (as before); the watch ideas' beside it under ``watch`` (owner
    2026-12-01), never mixed: the traders' own test reads the candidates only."""
    import sokratis_watch

    suggestions, _ = load_suggestions(root / "data" / "market_intel.db")
    swing = swing_longs(root)
    result: dict[str, Any] = {"schema": "ecosystem.sokratis_suggestions_eval.v1",
                              "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                              "measure": "excess over SPY of a fixed 5-session hold, one observation per session; avoid / prefer "
                                         "inside the same trader, strategy, side and results-week state",
                              **measure(suggestions, load_ideas(root / "data" / "paper_learning.db", root), swing)}
    try:
        sokratis_watch.fill(root)
        watch = sokratis_watch.load_ideas(root)
        attach_market(root, watch)
        result["watch"] = {**measure(suggestions, watch, swing), **sokratis_watch.status(root)}
    except Exception as exc:  # noqa: BLE001 - the watch store never stops the candidates' measurement
        result["watch"] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    folder = root / OUT
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "evaluation_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sokratis's daily suggestions to the traders (proposal only).")
    parser.add_argument("command", choices=("suggest", "evaluate"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--session-date", default=None)
    args = parser.parse_args(argv)
    if args.command == "suggest":
        session = date.fromisoformat(args.session_date) if args.session_date else datetime.now(NEW_YORK).date()
        result = suggest(args.root, session)
        print(f"SOKRATIS suggestions {result['with_suggestions']}/{result['candidates']} candidates")
    else:
        result = evaluate(args.root)
        print(f"SOKRATIS evaluated {result['ideas']} ideas; avoid {result['avoid']}; prefer {result['prefer']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
