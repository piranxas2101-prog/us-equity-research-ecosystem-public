"""Jarvis due checks: the recurring re-judgements of docs/RULES_REVIEW.md, run when they come due.

The registry ``jarvis_checks.json`` lists each check: when it is due, which producer (if any) refreshes its output,
and where its verdict is read. Only producers in ``PRODUCERS`` can ever run (read-only labs); a registry naming
anything else is refused at load time. A check with neither producer nor output has no measurement yet
(``needs_lab``): the report says it is due, and the lab is built with Claude and the owner.
"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import subprocess
import time
from typing import Any, Callable

from jarvis_state import Proposal

PRODUCERS: dict[str, list[str]] = {
    # owner 2026-12-22 ("Ναι, μόνος του"): each month's company list for the FINRA confirmatory test, written once a month
    # and then only read (reads the registry and the SEC ticker files; no outcome, no verdict)
    "finra_confirm_freeze": ["finra_confirm_test.py", "freeze"],
    # owner 2026-12-29: the same lists for the insider-buying test, which needs them until 2028-12 (writes no outcome)
    "insider_confirm_freeze": ["insider_confirm_test.py", "freeze"],
    "exit_lab_horizon": ["exit_lab.py", "--horizon-curve"],
    # owner 2026-11-16: the debate shadow's nightly measure (reads the ledger and its own opinions, writes a report)
    "debate_shadow_evaluate": ["debate_shadow.py", "evaluate"],
    # shock_exits_lab (RULES_REVIEW section 7) was judged "no clear difference" and closed on 2026-11-18 (section 14)
    # owner 2026-11-18 (ADR-002, RULES_REVIEW section 14): the period's five pre-registered experiments, read-only
    "period_experiments": ["period_experiments.py"],
    # owner 2026-12-02 (F4 yes, his note): buying back after a held position's stop, in shadow (read-only lab)
    "reentry_shadow": ["reentry_shadow.py"],
    # owner 2026-12-04: the direction change as a second guard of a held position's profit, in shadow (read-only lab)
    "profit_lock_shadow": ["profit_lock_shadow.py"],
    # owner 2026-12-04: Giannis v2 (proven parts only) against the live score, pre-registered test (read-only)
    "giannis_v2": ["giannis_v2.py"],
    # owner 2026-12-04: Giannis's weekend self-review of his record and his shadows (read-only, writes his report)
    "giannis_review": ["giannis_review.py"],
    # owner 2026-12-04: Petros's gate from Giannis v2 against today's gate, pre-registered test (read-only lab)
    "petros_gate_v2": ["petros_gate_v2.py"],
    # owner 2026-12-14: Petros's gate with candidates only, pre-registered test (read-only lab)
    "petros_gate_candidate": ["petros_gate_candidate.py"],
    # owner 2026-12-14: two other orderings of the shortlist next to today's, pre-registered tests (read-only lab)
    # (one run writes both outputs; the check sector_kpis_v2_shadow reads its own right after)
    "ordering_shadows": ["ordering_shadows.py"],
    # owner 2026-12-14: three portfolio limits Koulis does not have, on his own approvals (reads saved files only)
    "koulis_limits_shadow": ["koulis_limits_shadow.py"],
    # owner 2026-12-04: Petros's weekend self-review of his verdicts, his gate and his shadows (writes his report)
    "petros_review": ["petros_review.py"],
    # owner 2026-12-04: Babis's weekend self-review (membership, risk level, classification desk; writes his report)
    "babis_review": ["babis_review.py"],
    # owner 2026-12-04: the traders' candidates split by Giannis v2, pre-registered test (read-only lab)
    "trader_v2_shadow": ["trader_v2_shadow.py"],
    # owner 2026-12-04: the weekend self-reviews of every remaining agent (writes their reports; reads records only)
    "agent_reviews": ["agent_reviews.py"],
    # owner 2026-12-11 (RULES_REVIEW section 33): the week exit setup_gone without the "extended" rejects (read-only)
    "setup_gone_shadow": ["setup_gone_shadow.py"],
    # Periklis review 2026-12-12 (owner's yes): the fundamental filter's blocked shorts against the passed ones (read-only)
    "filter_shadow": ["filter_shadow.py"],
    # owner 2026-12-23 (RULES_REVIEW section 46): the overextension short's way back, counts only until its one reading
    "overextension_return_shadow": ["overextension_return_shadow.py"],
}
DEFAULT_WAITING = ("insufficient_sample", "collecting")
MIN_PRODUCER_SECONDS = 30
DUE_KINDS = {"every_pass", "weekly", "long_pass", "after_date", "sessions_since"}


def load_registry(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    checks = list(payload.get("checks") or [])
    seen: set[str] = set()
    for check in checks:
        cid = str(check.get("id") or "")
        if not cid or cid in seen:
            raise ValueError(f"check id missing or repeated: {cid!r}")
        seen.add(cid)
        producer = check.get("producer")
        if producer is not None and producer not in PRODUCERS:
            raise ValueError(f"check {cid}: producer {producer!r} is not in the allow-list")
        if (check.get("due") or {}).get("kind") not in DUE_KINDS:
            raise ValueError(f"check {cid}: unknown due kind")
        done = check.get("done_when")
        if done is not None and not (isinstance(done, dict) and done.get("file") and done.get("path")
                                     and done.get("contains")):
            raise ValueError(f"check {cid}: done_when needs file, path and contains")
    return checks


def is_done(check: dict[str, Any], *, root: Path) -> bool:
    """A reminder whose work is already in place (code review 2026-12-10: ``momentum_long_pause`` stayed due after the
    pause was merged): ``done_when`` names a JSON file of the repo, a dotted path in it and a value the list there
    contains. A file or a path that cannot be read is unknown: the reminder stays."""
    done = check.get("done_when")
    if not done:
        return False
    try:
        payload = json.loads((root / str(done["file"])).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    value = _dig(payload, str(done["path"]))
    return isinstance(value, list) and done["contains"] in value


WEEKLY_FRESH_DAYS = 4


def weekly_done(check: dict[str, Any], *, root: Path, now: float | None = None) -> bool:
    """A weekly check already ran this weekend: its output was written within ``WEEKLY_FRESH_DAYS`` days (review
    2026-12-12: the Saturday nightly of 12-05 ended on Sunday evening, the pass took Sunday's date and no weekly check
    ever ran). A check without an output, or an output that cannot be read, is not done."""
    output = check.get("output")
    if not output:
        return False
    try:
        written = (root / str(output)).stat().st_mtime
    except OSError:
        return False
    return ((now if now is not None else time.time()) - written) < WEEKLY_FRESH_DAYS * 86400


WEEKLY_OVERDUE_DAYS = 8


def weekly_overdue(check: dict[str, Any], *, root: Path, now: float | None = None) -> bool:
    """A weekly check missed its weekend (owner 2026-12-13, "make up the lost week"): its output was never written or
    is ``WEEKLY_OVERDUE_DAYS`` days old or more, so the next nightly pass runs it whatever the weekday. Eight days
    keep an on-time week (Saturday -> Friday, six days) from running twice. A check without an output is never
    overdue (nothing tells when it last ran)."""
    if (check.get("due") or {}).get("kind") != "weekly" or not check.get("output"):
        return False
    try:
        written = (root / str(check["output"])).stat().st_mtime
    except OSError:
        return True
    return ((now if now is not None else time.time()) - written) >= WEEKLY_OVERDUE_DAYS * 86400


def is_due(check: dict[str, Any], *, today: date, is_saturday_nightly: bool,
           sessions_since: Callable[[str], int], weekly_done: bool = False, weekly_overdue: bool = False,
           long_pass: bool = False) -> bool:
    """``is_saturday_nightly``: the after-nightly pass of a weekend night (Saturday or Sunday, so a late Saturday run
    still counts); ``weekly_done``: the weekly check already ran this weekend (``weekly_done()``);
    ``weekly_overdue``: a nightly pass on any day finds the weekly check's week missed (``weekly_overdue()``).
    Due kind ``long_pass``: a long shadow judged once, after weeks, that does not fit a ten-minute pass (code review
    2026-12-14, finding P1). It runs once a weekend, only in a pass with the long budget (``long_pass``): Friday's
    nightly pass, or Saturday's when Friday's was missed or did not finish it. No weekday make-up: it would be cut."""
    due = check.get("due") or {}
    kind = due.get("kind")
    if kind == "every_pass":
        return True
    if kind == "weekly":
        return (is_saturday_nightly and not weekly_done) or weekly_overdue
    if kind == "long_pass":
        return long_pass and not weekly_done
    if kind == "after_date":
        return today.isoformat() >= str(due["date"])
    if kind == "sessions_since":
        return sessions_since(str(due["date"])) >= int(due["sessions"])
    return False


def _dig(value: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _result(check: dict[str, Any], state: str, verdict: Any = None, detail: str = "",
            evidence: list[str] | None = None) -> dict[str, Any]:
    return {"id": check["id"], "title": check.get("title") or check["id"], "rules_review": check.get("rules_review"),
            "state": state, "verdict": verdict, "detail": detail, "evidence": evidence or []}


def run_check(check: dict[str, Any], *, root: Path, python: str, deadline: float,
              runner: Callable[..., Any] = subprocess.run, clock: Callable[[], float] = time.time) -> dict[str, Any]:
    producer, output = check.get("producer"), check.get("output")
    if producer is None and output is None:
        return _result(check, "needs_lab", detail="δεν υπάρχει ακόμα εργαστήριο που να το μετρά")
    if producer is not None:
        remaining = deadline - clock()
        if remaining < MIN_PRODUCER_SECONDS:
            return _result(check, "skipped_budget", detail="δεν έφτανε ο χρόνος· περιμένει το επόμενο πέρασμα")
        args = [python, *PRODUCERS[producer]]
        try:
            done = runner(args, cwd=str(root), capture_output=True, text=True,
                          timeout=min(float(check.get("timeout_seconds") or 300), remaining))
        except subprocess.TimeoutExpired:
            return _result(check, "timeout", detail="το εργαστήριο ξεπέρασε τον χρόνο του και σταμάτησε")
        except OSError as exc:
            return _result(check, "failed", detail=f"δεν ξεκίνησε: {exc}")
        if done.returncode != 0:
            tail = (done.stderr or done.stdout or "").strip().splitlines()[-1:] or [""]
            return _result(check, "failed", detail=f"κωδικός εξόδου {done.returncode}: {tail[0][:200]}")
    path = root / str(output)
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return _result(check, "unknown", detail=f"δεν διαβάζεται το {output}", evidence=[str(output)])
    if check.get("report_only"):
        return _result(check, "ready", "refreshed", "ανανεώθηκε", [str(output)])
    verdict = _dig(payload, str(check.get("verdict_path") or "verdict"))
    if verdict is None:
        return _result(check, "unknown", detail="το αρχείο δεν γράφει ετυμηγορία", evidence=[str(output)])
    if verdict in (check.get("waiting_values") or DEFAULT_WAITING):
        return _result(check, "waiting", verdict, "μαζεύει ακόμα δείγμα", [str(output)])
    if check.get("ready_values") is not None and verdict not in check["ready_values"]:
        return _result(check, "waiting", verdict, "χωρίς εύρημα που να ζητά απόφαση", [str(output)])
    return _result(check, "ready", verdict, "έτοιμο για κρίση", [str(output)])


def check_proposal(result: dict[str, Any], check: dict[str, Any]) -> Proposal | None:
    if result.get("state") != "ready" or check.get("report_only"):
        return None
    return Proposal(source="check", source_key=check["id"],
                    title=f"{check.get('title') or check['id']}: ετυμηγορία «{result.get('verdict')}»",
                    evidence={"verdict": result.get("verdict"), "files": result.get("evidence") or []},
                    change=str(check.get("change") or "Απόφαση για το επόμενο βήμα του κανόνα"),
                    rules_review=check.get("rules_review"))
