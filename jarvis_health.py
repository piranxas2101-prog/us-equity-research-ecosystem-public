"""Jarvis health: what the nightly run and the afternoon session left behind, read from their own files.

Read-only. A file or field that is not there is reported as ``unknown`` with the reason, never as ok. Failures are
diagnosed by fixed patterns in the launchers' logs (the same ones read by hand so far).
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, datetime
import json
from pathlib import Path
import re
from typing import Any
from zoneinfo import ZoneInfo

POINTER = Path("output") / "full_research_control_plane_background_latest.json"
PERFORMANCE = Path("output") / "run_performance_history.csv"
FALLBACK = Path("output") / "fallback_research_latest.json"
SESSION_REPORT = Path("output") / "paper_session" / "session_report_latest.json"
PRICE_STORE_STATUS = Path("data") / "price_history" / "_status.json"
LEFTOVERS_REPORT = Path("output") / "alpaca_preflight_leftovers_latest.json"
# Code review 2026-12-11: past this share of the updated symbols short of the last closed session, the daily strategies
# of the night were mostly not judged (0/0 on stale prices) - a problem line, never silent.
PRICE_STORE_BEHIND_SHARE = 0.20
OK_RUN = {"completed", "completed_review_required"}
FAILED_RUN = {"failed", "interrupted", "stopped_by_owner"}
NEW_YORK = ZoneInfo("America/New_York")

# first match wins
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("start_failure", re.compile(r"0xC0000142")),
    ("rate_limit", re.compile(r"\b429\b|rate limit|Too Many Requests", re.IGNORECASE)),
    ("traceback", re.compile(r"Traceback \(most recent call last\)")),
    ("not_started", re.compile(r"No run started|Full run did not start")),
    ("interrupted", re.compile(r"INTERRUPTED")),
)


@dataclass
class StepStatus:
    name: str
    state: str  # ok | failed | missing | running | unknown
    detail: str
    diagnosis: str | None = None
    evidence: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "state": self.state, "detail": self.detail, "diagnosis": self.diagnosis,
                "evidence": list(self.evidence)}


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def diagnose(log_text: str) -> tuple[str | None, str | None]:
    """(diagnosis, the relevant line) from a launcher log; (None, None) when no known pattern is there."""
    lines = log_text.splitlines()
    for name, pattern in PATTERNS:
        for index, line in enumerate(lines):
            if not pattern.search(line):
                continue
            if name == "traceback":
                after = [x.strip() for x in lines[index + 1:] if x.strip()]
                return name, after[-1] if after else line.strip()
            return name, line.strip()
    return None, None


def _newest(root: Path, pattern: str) -> Path | None:
    files = sorted((root / "logs").glob(pattern))
    return files[-1] if files else None


def _read(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def _last_step(root: Path, run_id: str) -> str | None:
    try:
        with (root / PERFORMANCE).open(encoding="utf-8-sig", newline="") as handle:
            rows = [r for r in csv.DictReader(handle) if r.get("run_id") == run_id]
    except OSError:
        return None
    return (rows[-1].get("last_step") or None) if rows else None


def _started_day(pointer: dict[str, Any]) -> date | None:
    try:
        return datetime.fromisoformat(str(pointer["started_at"])).astimezone(NEW_YORK).date()
    except (KeyError, ValueError, TypeError):
        return None


def nightly_health(root: Path, expected_day: date | None = None) -> list[StepStatus]:
    """With ``expected_day`` (New York date the nightly should have started), a pointer still naming an older run
    means no run started that night: reported as failed with the log's diagnosis, never as last night's ok."""
    pointer_path = root / POINTER
    pointer = read_json(pointer_path)
    if pointer is None:
        reason = "λείπει το αρχείο κατάστασης του run" if not pointer_path.exists() else "το αρχείο κατάστασης δεν διαβάζεται"
        return [StepStatus("run", "unknown", reason, evidence=[str(POINTER)])]
    run_id, status = str(pointer.get("run_id") or "άγνωστο"), str(pointer.get("status") or "")
    log = _newest(root, "nightly_research_*.log")
    evidence = [str(POINTER)] + ([str(log.relative_to(root))] if log else [])
    if expected_day is not None:
        started = _started_day(pointer)
        if started is None:
            return [StepStatus("run", "unknown", f"το run {run_id} δεν γράφει πότε ξεκίνησε", evidence=evidence)]
        if started < expected_day:
            diagnosis, line = diagnose(_read(log))
            detail = (f"δεν ξεκίνησε run για {expected_day.isoformat()}: το τελευταίο ({run_id}) ξεκίνησε "
                      f"{started.isoformat()}")
            if line:
                detail += f" — {line}"
            return [StepStatus("run", "failed", detail, diagnosis or "not_started", evidence)]
    steps: list[StepStatus] = []
    if status in OK_RUN:
        steps.append(StepStatus("run", "ok", f"το run {run_id} ολοκληρώθηκε ({status})", evidence=evidence))
    elif status in FAILED_RUN:
        diagnosis, line = diagnose(_read(log))
        step = _last_step(root, run_id)
        detail = f"το run {run_id} είναι {status}, στο βήμα {step or 'άγνωστο'}"
        if line:
            detail += f": {line}"
        steps.append(StepStatus("run", "failed", detail, diagnosis, evidence + [str(PERFORMANCE)]))
        fallback = read_json(root / FALLBACK)
        if fallback is None:
            steps.append(StepStatus("fallback", "unknown", "δεν βρέθηκε το αποτέλεσμα της εφεδρικής έρευνας",
                                    evidence=[str(FALLBACK)]))
        else:
            fstate = str(fallback.get("status") or "")
            steps.append(StepStatus("fallback", "ok" if fstate in OK_RUN else "failed",
                                    f"εφεδρική έρευνα: {fstate or 'άγνωστο'}", evidence=[str(FALLBACK)]))
        return steps
    elif not status:
        steps.append(StepStatus("run", "unknown", f"το run {run_id} δεν γράφει κατάσταση", evidence=evidence))
    else:
        steps.append(StepStatus("run", "running", f"το run {run_id} είναι ακόμα {status}", evidence=evidence))

    errors = pointer.get("technical_errors")
    if errors is None:
        steps.append(StepStatus("technical_errors", "unknown", "δεν αναφέρονται τεχνικά σφάλματα", evidence=[str(POINTER)]))
    else:
        steps.append(StepStatus("technical_errors", "ok" if int(errors) == 0 else "failed",
                                f"τεχνικά σφάλματα: {errors}", evidence=[str(POINTER)]))
    audit = pointer.get("agent_audit_status")
    if audit is None:
        steps.append(StepStatus("agent_audit", "unknown", "δεν αναφέρεται ο έλεγχος των agents", evidence=[str(POINTER)]))
    else:
        steps.append(StepStatus("agent_audit", "ok" if audit == "pass" else "failed", f"έλεγχος agents: {audit}",
                                evidence=[str(POINTER)]))
    # steps after the research (learning, outcome checks, reports) that failed without failing the run: the next nightly
    # overwrites the files the episode recorder reads, so that step can only be repeated before it. Never by resuming
    # the run: a refused resume marks it failed, and the afternoon then sends no orders (code review 2026-12-16)
    warnings = pointer.get("after_run_warnings")
    if warnings:
        named = [warnings] if isinstance(warnings, str) else [str(w) for w in warnings]
        detail = f"βήματα μετά την έρευνα που απέτυχαν (η έρευνα ολοκληρώθηκε): {' · '.join(named)}"
        if any(w.startswith("learning_record") for w in named):
            detail += (". Η μάθηση της νύχτας χάνεται αν δεν γραφτεί πριν από το επόμενο nightly: "
                       f".\\run_py.cmd record_agent_learning_run.py --run-id {run_id}")
        steps.append(StepStatus("after_run", "failed", detail, evidence=[str(POINTER)]))
    return steps


def price_store_health(root: Path) -> StepStatus | None:
    """The last price-store update: how many symbols stay short of the last closed session or miss one of the sessions
    before it (the daily strategies judge none of them). None when no store was ever written; ``unknown`` for a status
    written before the count; one written before the missing sessions were counted (2026-12-24) says nothing of them."""
    path = root / PRICE_STORE_STATUS
    if not path.exists():
        return None
    status = read_json(path)
    evidence = [str(PRICE_STORE_STATUS)]
    behind = None if status is None else status.get("behind_last_closed")
    symbols = None if status is None else (status.get("counts") or {}).get("symbols")
    if behind is None or not symbols:
        return StepStatus("price_history", "unknown", "η αποθήκη τιμών δεν λέει πόσα σύμβολα έμειναν πίσω",
                          evidence=evidence)
    holed = status.get("with_missing_session")
    share = (int(behind) + int(holed or 0)) / int(symbols)
    detail = (f"τιμές: {behind} από {symbols} σύμβολα χωρίς το κλείσιμο της {status.get('last_closed_session')} "
              f"({share:.0%}, ενημέρωση {str(status.get('updated_at') or '')[:16]})")
    if holed:
        days = ", ".join(sorted(status.get("missing_sessions") or {}))
        detail += f" · {holed} σύμβολα με συνεδρία που λείπει πιο πριν ({days})"
    if share > PRICE_STORE_BEHIND_SHARE:
        return StepStatus("price_history", "failed", detail + ": οι ημερήσιες στρατηγικές τους δεν κρίνονται",
                          evidence=evidence)
    return StepStatus("price_history", "ok", detail, evidence=evidence)


def leftovers_health(root: Path, session_date: str) -> StepStatus | None:
    """The morning leftover preflight of the day (code review 2026-12-12): which leftovers were closed or left queued
    for the open, and which were not - a failed one is a problem line, never silent. None without that day's report."""
    payload = read_json(root / LEFTOVERS_REPORT)
    if payload is None or str(payload.get("run_timestamp") or "")[:10] != session_date:
        return None
    if payload.get("registry_error"):  # owner 2026-12-16: which positions are held was unknown, so nothing was closed
        return StepStatus("leftovers", "failed", "το μητρώο των θέσεων δεν διαβάστηκε το πρωί, γι' αυτό δεν έκλεισε "
                          f"καμία θέση και δεν στάλθηκαν νέες εντολές: {payload['registry_error']}",
                          evidence=[str(LEFTOVERS_REPORT)])
    groups: dict[str, list[str]] = {}
    for item in payload.get("actions") or []:
        if not isinstance(item, dict) or item.get("type") not in {"close_position", "close_already_queued", "cancel_order"}:
            continue
        status = str(item.get("status_after") or "preview")
        if item.get("type") == "cancel_order" and not status.endswith("_failed"):
            continue
        groups.setdefault(status, []).append(str(item.get("symbol")))
    failed = sorted({s for status, symbols in groups.items() if status.endswith("_failed") for s in symbols})
    parts = [f"{status}: {', '.join(sorted(set(symbols)))}" for status, symbols in sorted(groups.items())
             if not status.endswith("_failed")]
    evidence = [str(LEFTOVERS_REPORT)]
    if failed:
        return StepStatus("leftovers", "failed", "θέσεις που έμειναν ανοιχτές και ΔΕΝ έκλεισαν το πρωί: "
                          + ", ".join(failed) + ("; " + "; ".join(parts) if parts else ""), evidence=evidence)
    return StepStatus("leftovers", "ok", "θέσεις που έμειναν ανοιχτές: " + ("; ".join(parts) if parts else "καμία"),
                      evidence=evidence)


def exchange_closed(session_date: str) -> bool:
    """True only when the exchange calendar says there was no session; unknown (no calendar, outside its range) is
    False, so a missing report is never hidden."""
    try:
        import trading_clock

        return trading_clock._calendar() is not None and trading_clock.session(date.fromisoformat(session_date)) is None
    except Exception:  # noqa: BLE001 - unknown: judged as a normal day
        return False


def session_health(root: Path, session_date: str) -> list[StepStatus]:
    """The afternoon session's log and report. On an exchange holiday nothing runs (owner 2026-12-16), so neither is
    expected; what did run that day is still shown."""
    steps: list[StepStatus] = []
    holiday = exchange_closed(session_date)
    log = _newest(root, f"afternoon_session_{session_date.replace('-', '')}_*.log")
    if log is None and holiday:
        steps.append(StepStatus("session", "ok", "αργία στη Νέα Υόρκη: δεν υπάρχει συνεδρία"))
    elif log is None:
        steps.append(StepStatus("session", "unknown", f"δεν βρέθηκε log απογευματινής συνεδρίας για {session_date}"))
    else:
        text = _read(log)
        rel = str(log.relative_to(root))
        stopped = re.search(r"Afternoon session stopped by an error: (.*)", text)
        no_orders = re.search(r"No paper orders today: (.*)", text)
        if stopped:
            diagnosis, line = diagnose(text)
            steps.append(StepStatus("session", "failed", f"η συνεδρία σταμάτησε από σφάλμα: {stopped.group(1).strip()}",
                                    diagnosis, [rel]))
        elif no_orders:
            steps.append(StepStatus("session", "ok", f"χωρίς εντολές σήμερα: {no_orders.group(1).strip()}",
                                    evidence=[rel]))
        else:
            steps.append(StepStatus("session", "ok", "η συνεδρία έτρεξε", evidence=[rel]))

    report = read_json(root / SESSION_REPORT)
    written = report is not None and str(report.get("session_date")) == session_date
    if not written and holiday:
        steps.append(StepStatus("session_report", "ok", "αργία στη Νέα Υόρκη: δεν γράφεται αναφορά"))
    elif not written:
        steps.append(StepStatus("session_report", "missing", f"δεν υπάρχει αναφορά συνεδρίας για {session_date}",
                                evidence=[str(SESSION_REPORT)]))
    else:
        day = report.get("day_result") or {}
        average = day.get("average_result_pct")
        steps.append(StepStatus("session_report", "ok",
                                f"θέσεις {day.get('positions', 'άγνωστο')}, μέσο αποτέλεσμα "
                                f"{'άγνωστο' if average is None else f'{average}%'}", evidence=[str(SESSION_REPORT)]))
    leftovers = leftovers_health(root, session_date)
    if leftovers is not None:
        steps.append(leftovers)
    return steps
