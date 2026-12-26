"""Jarvis: the ecosystem's own operator (design: docs/superpowers/specs/2026-11-15-jarvis-design.md).

Called at the end of the existing scheduled work, never on its own:

    python jarvis.py after-nightly    # hibernate_after_run.ps1 / the fallback branch of nightly_research.ps1
    python jarvis.py after-session    # the three endings of start_trader_afternoon_session.ps1

Each pass reads what the run and the session left (health), runs the due checks of jarvis_checks.json, learns loss
rules from the paper ledger (shadow lessons only), turns verdicts into proposals for the owner's yes / no / later, and
writes the day's report (output/jarvis/report_<day>.md|.json). It never starts a run or a session, never talks to the
broker, never starts Ollama, and never changes a score, policy, limit, lesson status or order. Every part is wrapped:
a failing part becomes a line in the report and the pass goes on; the exit code is 0.

The day is New York's date. The afternoon pass reports the session of that day with the latest nightly. The nightly
pass belongs to the New York date its run started (it starts 01:30 Athens, the evening before in New York); it writes
that day's report only when none exists - a weekend, a holiday, or an afternoon pass that never ran.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from typing import Any, Callable
from zoneinfo import ZoneInfo

import jarvis_checks
import jarvis_health
import jarvis_learning
import jarvis_report
import jarvis_decisions
import jarvis_state
import jarvis_tiers

ROOT = Path(__file__).resolve().parent
NEW_YORK = ZoneInfo("America/New_York")
JARVIS_BUDGET_SECONDS = 600
RESULTS_SECONDS = 420  # the results reading before the pass: five minutes of its own, then it is stopped
WEEKEND_BUDGET_SECONDS = 1200  # Saturday and Sunday mornings (owner 2026-12-14), see pass_budget_seconds
KINDS = ("after-nightly", "after-session")


def ny_today(now: datetime | None = None) -> date:
    return (now or datetime.now(NEW_YORK)).astimezone(NEW_YORK).date()


def nightly_day_from_clock(now: datetime | None = None) -> date:
    """The New York date the nightly belongs to: it starts 01:30 Athens (18:30 New York the evening before) and ends
    before the next New York noon, so twelve hours back lands on the evening it started. Taken from the clock, not
    from the run pointer, which still names the previous run when tonight's did not start (review 2026-11-16)."""
    return ny_today((now or datetime.now(NEW_YORK)).astimezone(NEW_YORK) - timedelta(hours=12))


def _parse_moment(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo is not None else None


def nightly_day(root: Path, now: datetime | None = None) -> date:
    """The New York date of the nightly behind this after-nightly pass (code review 2026-12-13, Y1). A run that ended
    (completed or failed) and started after the last after-nightly pass finished is the one this pass follows: the
    evening of its start, however long it ran (full_research_20261206_004405 ran 20.5 h; the clock named the wrong day).
    Otherwise the clock, which keeps the 2026-11-16 case of a pointer still naming an older run."""
    clock_day = nightly_day_from_clock(now)
    pointer = jarvis_health.read_json(root / jarvis_health.POINTER) or {}
    state = jarvis_health.read_json(root / "data" / "jarvis" / "pass_state.json") or {}
    last = state.get("after-nightly")
    started = _parse_moment(pointer.get("started_at"))
    finished = _parse_moment(last.get("finished_at")) if isinstance(last, dict) else None
    final = str(pointer.get("status") or "") in (jarvis_health.OK_RUN | jarvis_health.FAILED_RUN)
    if not final or started is None or finished is None or started <= finished:
        return clock_day
    # the clock's noon rule on the start: one after 07:00 Athens is past midnight in New York (code review 2026-12-14)
    return nightly_day_from_clock(started)


def expected_nightly_day(kind: str, day: date) -> date:
    """The New York date the nightly behind this pass should have started: the same evening for the nightly pass, the
    evening before for the session it feeds (the nightly runs every night)."""
    return day if kind == "after-nightly" else day - timedelta(days=1)


def keep_awake(on: bool) -> None:
    """Hold the computer awake while the pass runs (a wake-timer start is put back to sleep after a few unattended
    minutes); released at the end. Windows only; elsewhere nothing."""
    if sys.platform != "win32":
        return
    import ctypes

    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except (AttributeError, OSError):
        pass


def is_saturday_nightly(kind: str, day: date) -> bool:
    """The weekend's nightly pass: Saturday's, or Sunday's when Saturday's run ended late and the pass took Sunday's
    date (review 2026-12-12). A weekly check runs once: ``jarvis_checks.weekly_done`` skips it when it already ran."""
    return kind == "after-nightly" and day.weekday() in (5, 6)


def pass_budget_seconds(kind: str, day: date) -> int:
    """The time of one pass. Twenty minutes on Saturday and Sunday mornings, when no session follows and the weekly
    checks are due (owner 2026-12-14: exit_lab_horizon and babis alone take about 9 minutes and the every-pass checks
    were cut); ten otherwise. ``day`` is the evening the nightly started, so these are Friday's and Saturday's passes;
    Sunday's runs on Monday morning, before a session, and keeps ten (unlike ``is_saturday_nightly``)."""
    return WEEKEND_BUDGET_SECONDS if kind == "after-nightly" and day.weekday() in (4, 5) else JARVIS_BUDGET_SECONDS


def sessions_since(root: Path) -> Callable[[str], int]:
    db = root / "data" / "paper_learning.db"
    days: list[str] = []
    if db.exists():
        try:
            with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as conn:
                days = [d for (d,) in conn.execute("SELECT DISTINCT session_date FROM paper_trade_ledger")]
        except sqlite3.Error:
            days = []
    return lambda since: sum(1 for d in days if d > since)


def summary_line(data: dict[str, Any]) -> str:
    return f"JARVIS {int(data.get('open_proposals') or 0)} proposals, {int(data.get('problems') or 0)} problems"


def _guard(part: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return part()
    except Exception as exc:  # noqa: BLE001 - one failing part must not stop the pass
        return {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}


def _is_weekly(check: dict[str, Any]) -> bool:
    return (check.get("due") or {}).get("kind") == "weekly"


def _check_order(check: dict[str, Any], *, weekend: bool) -> tuple[int, float]:
    """The due weekly checks first, the shortest first (agents, petros, giannis, exit_lab_horizon, babis), then the
    rest in registry order: the every-pass producers alone use about the whole budget and run again next pass, the
    weekly ones would wait another week (code review 2026-12-13). On a weekday make-up pass a weekly check that may
    need more than the whole budget (babis) runs last: unfinished, it stays overdue and would take the time of every
    other check night after night (code review 2026-12-14). The ``long_pass`` shadows run after the every-pass checks,
    so they only use what time is left."""
    if (check.get("due") or {}).get("kind") == "long_pass":
        return 2, 0.0
    if not _is_weekly(check):
        return 1, 0.0
    seconds = float(check.get("timeout_seconds") or 300)
    return (0 if weekend or seconds <= JARVIS_BUDGET_SECONDS else 2), seconds


def _checks(root: Path, *, kind: str, day: date, python: str, deadline: float,
            since: Callable[[str], int], runner: Callable[..., Any] = subprocess.run,
            clock: Callable[[], float] = time.time) -> tuple[dict[str, Any], list[jarvis_state.Proposal]]:
    proposals: list[jarvis_state.Proposal] = []

    def part() -> dict[str, Any]:
        results = []
        due_checks = []
        for check in jarvis_checks.load_registry(root / "jarvis_checks.json"):
            # a missed week is made up on the next nightly pass, never in the afternoon's (owner 2026-12-13)
            overdue = kind == "after-nightly" and jarvis_checks.weekly_overdue(check, root=root)
            due = jarvis_checks.is_due(check, today=day, is_saturday_nightly=is_saturday_nightly(kind, day),
                                       sessions_since=since, weekly_done=jarvis_checks.weekly_done(check, root=root),
                                       weekly_overdue=overdue,
                                       long_pass=pass_budget_seconds(kind, day) > JARVIS_BUDGET_SECONDS)
            if not due or jarvis_checks.is_done(check, root=root):
                continue
            due_checks.append(check)
        weekend = is_saturday_nightly(kind, day)
        due_checks.sort(key=lambda check: _check_order(check, weekend=weekend))
        for check in due_checks:
            result = jarvis_checks.run_check(check, root=root, python=python, deadline=deadline, runner=runner,
                                             clock=clock)
            results.append(result)
            proposal = jarvis_checks.check_proposal(result, check)
            if proposal is not None:
                proposals.append(proposal)
        return {"results": results}

    return _guard(part), proposals


def _learning(root: Path, day: date) -> tuple[dict[str, Any], list[jarvis_state.Proposal]]:
    proposals: list[jarvis_state.Proposal] = []

    def part() -> dict[str, Any]:
        trades = jarvis_learning.load_trades(root / "data" / "paper_learning.db", as_of=day)
        found = jarvis_learning.find_rules(trades)
        intel = root / "data" / "market_intel.db"
        recorded = jarvis_learning.record_rules(intel, found["rules"])
        follow = jarvis_learning.follow(intel, trades, root=root)
        proposals.extend(p for p in map(jarvis_learning.follow_proposal, follow) if p is not None)
        return {**found, "recorded": recorded, "follow": follow}

    return _guard(part), proposals


def sokratis_section(root: Path, kind: str) -> dict[str, Any]:
    """Owner 2026-11-30: Sokratis proposes to the traders, without approval and changing nothing. The morning pass
    writes the day's suggestions; every pass measures the earlier ones (out of sample, one yardstick)."""
    import sokratis_suggestions
    import trader_advice

    out: dict[str, Any] = {}
    if kind == "after-nightly":
        day = morning_session_day()
        made = sokratis_suggestions.suggest(root, day)
        out["today"] = {k: made.get(k) for k in ("session_date", "candidates", "with_suggestions",
                                                 "pending_on_later_data", "lessons_never_applicable",
                                                 "watch", "watch_with_suggestions")}
        # owner 2026-11-30: each trader reads the proposals and decides for himself (rehearsal until 2026-12-18)
        decided = trader_advice.decide(root, day)
        out["traders_today"] = {"mode": decided["mode"], "followed": decided["followed"],
                                "proven": {t: len(v) for t, v in decided["proven"].items()}}
    result = sokratis_suggestions.evaluate(root)
    out["measured"] = {k: result.get(k) for k in ("avoid", "prefer", "hold_week", "close_same_day")}
    out["measured_watch"] = result.get("watch")  # owner 2026-12-01: the watch ideas, measured apart
    out["traders_measured"] = trader_advice.evaluate(root)["traders"]
    return out


def release_section(root: Path, kind: str) -> dict[str, Any]:
    """Owner 2026-11-18 (ADR-002): the fingerprint of what reaches orders, taken on every pass, and every change of it
    inside the measurement period (each splits the period's measurements before / after). Read and logged only."""
    import release_guard

    current = release_guard.snapshot(root, kind)
    changes = release_guard.period_changes(release_guard.read_log(root), release_guard.load_manifest(root))
    return {"release_id": current["release_id"], **changes}


def _guard_list(fn: Callable[[], list[Any]]) -> list[Any]:
    """A part that only adds proposals: on failure it adds none (the pass and its report go on)."""
    try:
        return fn()
    except Exception:  # noqa: BLE001 - one part never stops the pass
        return []


def resume_proposal(root: Path, nightly: dict[str, Any]) -> jarvis_state.Proposal | None:
    """A failed or interrupted run: the owner may resume it from the failed step (Jarvis never starts it)."""
    pointer = jarvis_health.read_json(root / jarvis_health.POINTER) or {}
    run_id, status = pointer.get("run_id"), pointer.get("status")
    steps = {s["name"]: s for s in nightly.get("steps") or []}
    if not run_id or status not in jarvis_health.FAILED_RUN or steps.get("run", {}).get("state") != "failed":
        return None
    step = steps["run"]
    return jarvis_state.Proposal(
        source="run", source_key=f"resume:{run_id}", title=f"Το run {run_id} σταμάτησε ({status}): συνέχεια;",
        evidence={"verdict": status, "run_id": run_id, "diagnosis": step.get("diagnosis"), "detail": step.get("detail")},
        # through the nightly launcher (code review 2026-11-20): the run's own options, the full-universe guards, the
        # after-run steps and the run pointer, which otherwise stays "failed" and lets the afternoon's fallback
        # research overwrite the resumed outputs
        change=(f"Συνέχεια από το βήμα που απέτυχε: powershell -ExecutionPolicy Bypass -File "
                f".\\run_full_research_control_plane.ps1 -ResumeRunId {run_id} "
                "(το ξεκινάς εσύ· ο Jarvis δεν ξεκινά run)"))


LESSON_GROUP_OVER = 5  # more lessons than this with the same verdict become one proposal (owner 2026-12-07)
LESSON_GROUP_SOURCE = "paper_learning_group"


def _lesson_group(verdict: str, items: list[jarvis_state.Proposal], source_key: str | None = None) -> jarvis_state.Proposal:
    """One question for many lessons. ``source_key`` keeps a postponed group's identity when some verdicts left it."""
    lesson_ids = sorted(p.source_key for p in items)
    key = f"{verdict}:{hashlib.sha256('|'.join(lesson_ids).encode('utf-8')).hexdigest()[:16]}"
    evidence = {"verdict": verdict, "criterion_id": key, "lessons": len(items), "lesson_ids": lesson_ids,
                "texts": [p.title for p in items], "file": "output/paper_learning/evaluation_latest.json"}
    if verdict == "not_confirmed":
        evidence["action"] = jarvis_decisions.lesson_action(lesson_ids, "archived")
        title = f"{len(items)} διδάγματα δεν επιβεβαιώθηκαν στο shadow"
        limit = sum(p.evidence.get("why") == "time_limit" for p in items)
        evidence.update(time_limit=limit, texts=[p.title + (
            (" (έφτασε στο όριο χρόνου, άγνωστη κλίση)" if p.evidence.get("lean_unknown") else " (έφτασε στο όριο χρόνου)")
            if p.evidence.get("why") == "time_limit" else "") for p in items])
        reasons = ([f"{len(items) - limit} δεν δείχνουν πια προς την κατεύθυνσή τους"] if limit < len(items) else []) + (
            [f"{limit} έφτασαν στο όριο χρόνου χωρίς να βγουν καθαρά"] if limit else [])
        change = (" και ".join(reasons) + ". Αν πεις ναι: ο Jarvis τα αποσύρει όλα από το shadow στο επόμενο πέρασμα, "
                  "οριστικά (μένουν στο ιστορικό)")
    else:
        title = f"{len(items)} διδάγματα επιβεβαιώθηκαν στο shadow"
        change = "Αν πεις ναι: διαλέγουμε με το Claude ποια μπαίνουν σε περίοδο μέτρησης ή γίνονται ενεργά (με tests)"
    return jarvis_state.Proposal(source=LESSON_GROUP_SOURCE, source_key=source_key or key, title=title, evidence=evidence,
                                 change=change)


def _group_lessons(root: Path, single: list[jarvis_state.Proposal]) -> list[jarvis_state.Proposal]:
    """Every new lesson is in shadow (owner 2026-12-07), so dozens can reach a verdict on one day: more than
    ``LESSON_GROUP_OVER`` with the same verdict are one question, not dozens. A lesson the owner already answered, alone
    or in a group, is not asked again in a new group; a postponed group keeps waiting with the verdicts that still
    stand (one lesson leaving it must not bring the question back the next day)."""
    path = root / "data" / "jarvis" / "proposals.sqlite3"
    rows: list[dict[str, Any]] = []
    if path.exists():
        with closing(jarvis_state.connect(path)) as conn:
            rows = [r for r in jarvis_state.all_proposals(conn) if r["state"] in {"declined", "later", "approved"}]
    out = []
    for verdict in ("confirmed", "not_confirmed"):
        items = [p for p in single if p.evidence["verdict"] == verdict]
        ids = {p.source_key for p in items}
        same = [r for r in rows if r["evidence"].get("verdict") == verdict]
        alone = {r["source_key"] for r in same if r["source"] == "paper_learning"} & ids
        in_group: set[str] = set()
        for row in (r for r in same if r["source"] == LESSON_GROUP_SOURCE):
            members = set(row["evidence"].get("lesson_ids") or [])
            if row["state"] == "later":
                members &= ids
                if not members:
                    continue  # no verdict in it stands any more: it is withdrawn
                out.append(_lesson_group(verdict, [p for p in items if p.source_key in members], row["source_key"]))
            in_group |= members
        fresh = [p for p in items if p.source_key not in alone | in_group]
        out += [p for p in items if p.source_key in alone]  # still reported, so a postponed one is not withdrawn
        if len(fresh) <= LESSON_GROUP_OVER:
            out += fresh
            continue
        out.append(_lesson_group(verdict, fresh))
    return out


def paper_learning_proposals(root: Path) -> list[jarvis_state.Proposal]:
    """The paper-learning lessons whose out-of-sample follow reached a verdict (read from its JSON, not imported);
    many with the same verdict as one proposal (``_group_lessons``)."""
    evaluation = jarvis_health.read_json(root / "output" / "paper_learning" / "evaluation_latest.json") or {}
    in_period = jarvis_decisions.period_lesson_ids(root)  # judged by the period's pre-registered test instead
    out = []
    for item in evaluation.get("shadow_follow") or []:
        if item.get("verdict") not in {"confirmed", "not_confirmed"} or not item.get("lesson_id"):
            continue
        if str(item["lesson_id"]) in in_period:
            continue
        confirmed = item["verdict"] == "confirmed"
        evidence = {"verdict": item["verdict"], "sessions_after": item.get("sessions_after"),
                    "minimum_sessions": item.get("minimum_sessions"), "criterion_id": item.get("criterion_id"),
                    "file": "output/paper_learning/evaluation_latest.json"}
        if not confirmed:  # owner 2026-11-18: the yes is carried out by Jarvis
            evidence["action"] = jarvis_decisions.lesson_action([str(item["lesson_id"])], "archived")
            evidence["why"] = item.get("not_confirmed_why")
            evidence["lean_unknown"] = bool(item.get("lean_unknown"))
        out.append(jarvis_state.Proposal(
            source="paper_learning", source_key=str(item["lesson_id"]), title=str(item.get("proposed_change") or ""),
            evidence=evidence,
            change=("Να γίνει ενεργό (με tests, μαζί με το Claude)" if confirmed
                    else ("Έφτασε στο όριο χρόνου χωρίς να βγει καθαρά"
                          + (" (η κλίση του έμεινε άγνωστη, π.χ. χωρίς beta). " if evidence["lean_unknown"] else ". ")
                          if evidence["why"] == "time_limit" else "")
                    + "Αν πεις ναι: ο Jarvis το αποσύρει από το shadow στο επόμενο πέρασμα")))
    return _group_lessons(root, out)


def _withdrawals(root: Path, sections: dict[str, Any],
                 proposals: list[jarvis_state.Proposal]) -> list[tuple[str, set[str] | None, set[str]]]:
    """(source, keys the source reported on this pass, keys still ready) for every source that reported: an open
    proposal it reported on but no longer finds ready is withdrawn (review 2026-11-16)."""
    ready: dict[str, set[str]] = {}
    for p in proposals:
        ready.setdefault(p.source, set()).add(p.source_key)
    out: list[tuple[str, set[str] | None, set[str]]] = []
    checks = sections.get("checks") or {}
    if "results" in checks:
        seen = {r["id"] for r in checks["results"] if r["state"] in {"ready", "waiting"}}
        out.append(("check", seen, ready.get("check", set())))
    learning = sections.get("learning") or {}
    if "follow" in learning:
        out.append(("jarvis_learning", {f["lesson_id"] for f in learning["follow"]}, ready.get("jarvis_learning", set())))
    evaluation = jarvis_health.read_json(root / "output" / "paper_learning" / "evaluation_latest.json")
    if evaluation is not None:
        seen = {str(i["lesson_id"]) for i in evaluation.get("shadow_follow") or [] if i.get("lesson_id")}
        out.append(("paper_learning", seen, ready.get("paper_learning", set())))
        out.append((LESSON_GROUP_SOURCE, None, ready.get(LESSON_GROUP_SOURCE, set())))
    if jarvis_decisions.judged_period(root) is not None:  # its ten places change with the verdicts
        out.append(("next_period", None, ready.get("next_period", set())))
    if "steps" in (sections.get("nightly") or {}):
        out.append(("run", None, ready.get("run", set())))
    if "attempts" in (sections.get("coder") or {}):  # a merged, declined or rejected attempt leaves the page
        out.append(("coder", None, ready.get("coder", set())))
    return out


CLOSEST_LESSONS = 3


def ecosystem(root: Path) -> dict[str, Any]:
    """How the market reads and what the ecosystem is learning (owner 2026-11-16: Jarvis is told about everything in
    its work). None for a part whose file is missing - shown as unknown."""
    state = jarvis_health.read_json(root / "output" / "market_state_latest.json")
    market = None if state is None else {k: state.get(k) for k in ("session", "trend", "mood", "paragraph")}
    evaluation = jarvis_health.read_json(root / "output" / "paper_learning" / "evaluation_latest.json")
    lessons = None
    if evaluation is not None:
        follow = [i for i in evaluation.get("shadow_follow") or [] if isinstance(i, dict)]
        counts: dict[str, int] = {}
        for item in follow:
            counts[str(item.get("verdict"))] = counts.get(str(item.get("verdict")), 0) + 1

        def progress(item: dict[str, Any]) -> float:
            parts = [(item.get(done) or 0) / item[need] for done, need in (
                ("sessions_after", "minimum_sessions"), ("records_after", "minimum_records")) if item.get(need)]
            return min(parts, default=0.0)

        waiting = sorted((i for i in follow if i.get("verdict") == "collecting"), key=progress, reverse=True)
        lessons = {"by_verdict": counts, "closest": [{k: i.get(k) for k in (
            "lesson_id", "proposed_change", "sessions_after", "minimum_sessions", "records_after",
            "minimum_records")} for i in waiting[:CLOSEST_LESSONS]]}
    import agent_learning_control_plane

    # owner 2026-12-07: new lessons go straight to shadow; waiting only if the owner moved one back
    db = root / "data" / "market_intel.db"
    return {"market": market, "lessons": lessons, "waiting_lessons": agent_learning_control_plane.waiting_lessons(db),
            "in_shadow": agent_learning_control_plane.waiting_lessons(db, "shadow")}


def refresh_search_index(root: Path, embedder: Any = None) -> dict[str, Any]:
    """Bring the chat's search index up to date after the session (owner 2026-11-17), only if Ollama already runs:
    the scheduled passes never start it. Changed files only, within five minutes."""
    import jarvis_search

    embedder = embedder or jarvis_search.OllamaEmbedder(num_thread=8)
    if not embedder.available():
        return {"available": False, "reason": "το Ollama ή το bge-m3 δεν τρέχει· το ευρετήριο ενημερώνεται στην επόμενη ερώτηση"}
    return jarvis_search.build(root, embedder, budget_seconds=300)


def morning_session_day(now: datetime | None = None) -> date:
    """The date of the session the morning prepares: today's in Athens, where it starts at 16:30. Not New York's
    date - the nightly ends around 06:30 Athens, when New York still has the day before."""
    athens = ZoneInfo("Europe/Athens")
    return (now or datetime.now(athens)).astimezone(athens).date()


def session_expected(day: date) -> bool:
    """Whether New York has a session on ``day``; when the calendar cannot answer, every weekday counts."""
    if day.weekday() >= 5:
        return False
    import trading_clock

    try:
        return trading_clock.session(day) is not None
    except Exception:  # noqa: BLE001 - e.g. outside the calendar's range
        return True


def run_results_morning(root: Path, runner: Callable[..., Any] = subprocess.run) -> None:
    """The results of the held and proposed companies that came out the evening before (owner 2026-12-23), before the
    pass and outside its budget: about five minutes, seven at most. A process of its own: its failure stays its own and
    what it loads from the settings never reaches this one, nor the Ollama server started from here."""
    args = [sys.executable, "-W", "ignore", str(ROOT / "results_today.py"), "morning", "--root", str(root)]
    try:
        done = runner(args, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
                      timeout=RESULTS_SECONDS)
        said = ((done.stdout if done.returncode == 0 else done.stderr) or "").strip().splitlines()[-1:] or [""]
        print(f"RESULTS {'' if done.returncode == 0 else 'failed: '}{said[0][:200].encode('ascii', 'replace').decode()}")
    except (OSError, subprocess.SubprocessError) as exc:  # the pass still runs and shows the reading before
        print(f"RESULTS failed: {type(exc).__name__}")


def results_section(root: Path, kind: str, day: date) -> dict[str, Any]:
    """The last reading of the companies' results, and how right the reader is by now. Only reads files."""
    import results_today

    summary, right = results_today.latest(root), results_today.accuracy(root)
    stopped = results_today.below_bar(right)
    lines = []
    if kind == "after-session" and session_expected(day) and not (
            summary and summary["label"] == "preopen" and summary["session_date"] == day.isoformat()):
        lines.append("- Η ανάγνωση πριν το σημερινό άνοιγμα δεν έγινε.")
    morning = morning_session_day()
    if kind == "after-nightly" and session_expected(morning) and not (
            summary and summary["session_date"] == morning.isoformat()):
        lines.append("- Η σημερινή πρωινή ανάγνωση δεν έγινε" + ("· δείχνω την προηγούμενη." if summary else "."))
    if summary:
        summary = {**summary, "accuracy": right, "explanations_stopped": stopped or summary["explanations_stopped"]}
        lines += [f"- {results_today.when_read(summary)}", *results_today.section_lines(summary)]
    else:
        lines.append("- Δεν υπάρχει ακόμα καμία ανάγνωση.")
    return {"lines": lines, "accuracy": right, "below_bar": stopped, "bar_pct": results_today.RIGHT_PCT}


def run_debate_morning(root: Path, day: date, now: datetime | None = None) -> None:
    """The debate on every trade the traders proposed for today, after the nightly run (owner 2026-11-18: prepare
    the day in the morning, never during the session). Its own failure stays its own. Past the morning stop it is not
    called at all (code review 2026-12-13, Y3: it would start Ollama during the session)."""
    import debate_shadow

    if debate_shadow.past_morning_stop(now or datetime.now(NEW_YORK)):
        print("DEBATE past morning stop; nothing judged")
        return
    try:
        debate_shadow.main(["run", "--root", str(root), "--session-date", day.isoformat(), "--morning"])
    except Exception as exc:  # noqa: BLE001 - the Jarvis pass is already written
        print(f"DEBATE failed: {type(exc).__name__}")


def run_coder_morning(root: Path) -> None:
    """The coder pilot (owner 2026-12-03): one small task in its own branch, only if Ollama already runs and before
    its stop time; its own failure stays its own."""
    import jarvis_coder

    try:
        result = jarvis_coder.run_morning(root)
        print(f"CODER {result.get('status') or result.get('skipped')}")
    except Exception as exc:  # noqa: BLE001 - the Jarvis pass is already written
        print(f"CODER failed: {type(exc).__name__}")


def _chat_budget() -> int:
    try:
        return int(json.loads((ROOT / "jarvis_config.json").read_text(encoding="utf-8-sig"))["max_total_chars"])
    except (OSError, ValueError, KeyError):
        return 1800


def _latest_report_is_newer(folder: Path, day: str) -> bool:
    """Whether report_latest already holds a later day: a late pass for an older day (2026-12-22 00:06 wrote Sunday's
    report after Monday's) must not take its place. A file without a readable day is replaced."""
    latest = jarvis_health.read_json(folder / "report_latest.json")
    try:
        return date.fromisoformat(latest["day"]) > date.fromisoformat(day)
    except (KeyError, TypeError, ValueError):
        return False


def _write_report(root: Path, record: dict[str, Any]) -> dict[str, Any]:
    markdown, data = jarvis_report.render(record)
    folder = root / "output" / "jarvis"
    folder.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    names = [f"report_{record['day']}"]
    if not _latest_report_is_newer(folder, record["day"]):
        names.append("report_latest")
    for name in names:
        (folder / f"{name}.md").write_text(markdown, encoding="utf-8")
        (folder / f"{name}.json").write_text(payload, encoding="utf-8")
    return data


def _save_state(root: Path, record: dict[str, Any]) -> None:
    path = root / "data" / "jarvis" / "pass_state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    state = jarvis_health.read_json(path) or {}
    state[record["kind"]] = {"day": record["day"], "finished_at": record["finished_at"],
                             "report_written": record["report_written"]}
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def run_pass(kind: str, *, root: Path, today: date, python: str, clock: Callable[[], float] = time.time,
             refresh: Callable[[Path], dict[str, Any]] | None = None) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    start = clock()
    deadline = start + pass_budget_seconds(kind, today)
    day = today
    since = sessions_since(root)
    report_path = root / "output" / "jarvis" / f"report_{day.isoformat()}.md"
    write_report = kind == "after-session" or not report_path.exists()
    weekend = day.weekday() >= 5
    record: dict[str, Any] = {"schema": "ecosystem.jarvis_pass.v1", "kind": kind, "day": day.isoformat(),
                              "started_at": datetime.now().astimezone().isoformat(timespec="seconds"), "sections": {}}
    sections = record["sections"]
    # owner 2026-11-18: the owner's approvals go through Jarvis - a "yes" on a lesson is carried out here, once
    sections["applied"] = _guard(lambda: {"items": jarvis_decisions.apply_approved(root)})
    sections["release"] = _guard(lambda: release_section(root, kind))
    sections["handoff"] = _guard(lambda: __import__("run_handoff_check").check(root))  # owner 2026-11-18 (ADR-002)
    sections["sokratis"] = _guard(lambda: sokratis_section(root, kind))  # owner 2026-11-30: proposals only
    sections["coder"] = _guard(lambda: __import__("jarvis_coder").summary(root))  # owner 2026-12-03: pilot
    expected = expected_nightly_day(kind, day)
    sections["nightly"] = _guard(lambda: {"steps": [s.as_dict() for s in
                                                    jarvis_health.nightly_health(root, expected_day=expected)
                                                    + [p for p in [jarvis_health.price_store_health(root)] if p]]})
    if weekend:
        sections["session"] = {"weekend": True, "steps": []}
    else:
        sections["session"] = _guard(lambda: {"steps": [s.as_dict() for s in
                                                        jarvis_health.session_health(root, day.isoformat())]})
    sections["results"] = _guard(lambda: results_section(root, kind, day))  # owner 2026-12-23: shown, no decision reads it
    sections["checks"], proposals = _checks(root, kind=kind, day=day, python=python, deadline=deadline, since=since)
    sections["ecosystem"] = _guard(lambda: ecosystem(root))
    if kind == "after-session" and refresh is not None:  # the chat's search index (owner 2026-11-17)
        sections["search_index"] = _guard(lambda: refresh(root))
    if kind == "after-nightly":  # the AUTO tier: Jarvis's own chat settings (owner 2026-11-17)
        sections["tuning"] = _guard(lambda: {"changes": jarvis_tiers.tune(root, base=_chat_budget())})
    if write_report:  # learning once a day: after the session, or by the nightly on a day without one
        sections["learning"], learned = _learning(root, day)
        proposals += learned
    resume = _guard(lambda: {"proposal": resume_proposal(root, sections["nightly"])})
    if resume.get("proposal") is not None:
        proposals.append(resume["proposal"])
    proposals += _guard_list(lambda: paper_learning_proposals(root))  # it reads the proposal store since 2026-12-07
    proposals += _guard_list(lambda: jarvis_decisions.period_proposals(root))
    proposals += _guard_list(lambda: jarvis_decisions.conflict_proposals(root))
    # owner 2026-12-03: code Jarvis wrote, only once Claude reviewed it (REVIEW: the owner says yes or no)
    proposals += _guard_list(lambda: __import__("jarvis_coder").proposals(root))
    withdrawals = _withdrawals(root, sections, proposals)

    def store() -> dict[str, Any]:
        with closing(jarvis_state.connect(root / "data" / "jarvis" / "proposals.sqlite3")) as conn:
            actions = {}
            for proposal in proposals:
                pid, action = jarvis_state.upsert_proposal(conn, proposal, session_date=day.isoformat())
                actions[pid] = action
            for source, seen, ready in withdrawals:
                for pid in jarvis_state.withdraw_stale(conn, source=source, seen=seen, ready=ready,
                                                       session_date=day.isoformat()):
                    actions[pid] = "withdrawn"
            return {"actions": actions,
                    "open": jarvis_state.open_proposals(conn, session_date=day.isoformat(), sessions_since=since)}

    sections["proposals"] = _guard(store)

    def owner() -> dict[str, Any]:  # what waits for the owner, after the proposals are stored (owner 2026-11-17)
        import jarvis_owner

        result = jarvis_owner.pending(root)
        return {**result, "story": jarvis_owner.story(result)}

    sections["owner"] = _guard(owner)
    record["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    record["seconds"] = round(clock() - start, 1)
    record["report_written"] = write_report
    if write_report:
        data = _write_report(root, record)
        record["problems"], record["open_proposals"] = data["problems"], data["open_proposals"]
    else:
        _, data = jarvis_report.render(record)
        record["problems"], record["open_proposals"] = data["problems"], data["open_proposals"]
    _save_state(root, record)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jarvis: health, due checks, learning, proposals, daily report.")
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--today", type=date.fromisoformat, default=None, help="New York date (default: from the clock)")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.today is not None:
        day = args.today
    elif args.kind == "after-nightly":
        day = nightly_day(root)
    else:
        day = ny_today()
    keep_awake(True)
    try:
        if args.kind == "after-nightly":
            run_results_morning(root)
        record = run_pass(args.kind, root=root, today=day, python=sys.executable, refresh=refresh_search_index)
        if args.kind == "after-nightly":
            session_day = morning_session_day()
            if session_expected(session_day):  # a session is coming today (not on an exchange holiday)
                run_debate_morning(root, session_day)
            run_coder_morning(root)  # owner 2026-12-03: the coder pilot, after the debate, only if Ollama runs
    except Exception as exc:  # noqa: BLE001 - never stop the launcher's rest step
        print(f"JARVIS failed: {type(exc).__name__}")
        return 0
    finally:
        keep_awake(False)
    print(summary_line(record))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
