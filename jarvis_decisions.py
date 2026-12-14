"""The owner's approvals go through Jarvis (owner 2026-11-18): proposals about lessons, and carrying out a "yes".

A proposal may carry an ``action`` in its evidence. The only kind is ``lesson_status``: move one or more lessons
along the learning store's allowed transitions (``agent_learning_control_plane.LESSON_TRANSITIONS``). Jarvis carries
it out on its next pass **only** after the owner answered "yes" on the Control Center page, records the result once
(table ``applied`` in Jarvis's proposal store) and lists it in the daily report. Lessons are REVIEW in
``jarvis_tiers`` - never AUTO - so nothing here moves by itself.

What changes code - making a lesson live, a period's extension, the next period's pre-registration - carries no
action: the "yes" is recorded and done with Claude, with tests.

Proposals from the measurement period (``period_experiments.py``):

* an experiment once judged: ``passed`` (make it live, with Claude), ``failed`` (action: the lessons -> rejected),
  ``insufficient_sample`` (one extension, with Claude);
* every period's result is read, the top-level one and each pre-registered next one (code review 2026-12-10). A
  verdict on a lesson that a later pre-registered period measures again changes no status: that period's test decides;
* once the period is judged: the open lessons outside it (in shadow since 2026-12-07, or waiting), those confirmed
  out of sample first, then the oldest (at most ``NEXT_PERIOD_PROPOSALS``), each "for the next period" - the yes is
  the owner's choice; the pre-registration is written with Claude. The place offered is after the last
  pre-registered period, never inside one already pre-registered.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

import jarvis_health
import jarvis_tiers
from jarvis_state import Proposal

ACTION_KIND = "lesson_status"
# code review 2026-12-13 (X2): the only lesson moves a yes is carried out for here; any other (accepting, making live)
# is code done with Claude, with tests (CLAUDE.md)
APPLY_TARGETS = frozenset({"rejected", "archived"})
NEXT_PERIOD_PROPOSALS = 10
PERIOD_OUTPUT = Path("output") / "paper_learning" / "period_experiments_latest.json"
PERIOD_CONFIG = "period_experiments.json"
VERDICT_TITLE = {"passed": "Πέρασε", "failed": "Δεν πέρασε", "insufficient_sample": "Λίγο δείγμα"}


def lesson_action(lesson_ids: list[str], to: str) -> dict[str, Any]:
    return {"kind": ACTION_KIND, "lesson_ids": sorted(str(i) for i in lesson_ids), "to": to}


def _period_blocks(root: Path) -> list[dict[str, Any]]:
    """The periods of ``period_experiments.json`` in order: the top-level one, then the pre-registered next ones
    (owner 2026-12-10, ``next_periods``). Empty when the registry cannot be read."""
    try:
        config = json.loads((root / PERIOD_CONFIG).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    return [config, *(config.get("next_periods") or [])]


def period_lesson_ids(root: Path) -> set[str]:
    """The lessons the measurement periods judge - the current one and the pre-registered next ones (owner
    2026-12-10, ``next_periods``) - so they are not judged again by the older follow."""
    return {str(i) for block in _period_blocks(root) for e in block.get("experiments") or []
            for i in e.get("lesson_ids") or []}


def period_output(period_id: str | None) -> Path:
    """Where ``period_experiments.py`` writes a period: the top-level one (None) keeps its file, a next period is
    ``period_experiments_<id>_latest.json``."""
    return PERIOD_OUTPUT if period_id is None else PERIOD_OUTPUT.with_name(f"period_experiments_{period_id}_latest.json")


def period_results(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Every period's latest result, in the registry's order (code review 2026-12-10: Jarvis read only P1's file, so
    P2's verdicts would have reached nobody). A missing file is left out."""
    blocks = _period_blocks(root)
    ids = [None, *[str((b.get("period") or {}).get("id")) for b in blocks[1:]]]
    out = []
    for period_id in ids:
        result = jarvis_health.read_json(root / period_output(period_id))
        if isinstance(result, dict) and not result.get("baseline"):
            out.append((period_output(period_id), result))
    return out


def judged_period(root: Path) -> dict[str, Any] | None:
    """The last period (in the registry's order) whose result is judged, or None."""
    judged = [r for _, r in period_results(root) if r.get("verdict") == "judged"]
    return judged[-1] if judged else None


def _later_lessons(root: Path, period: str) -> dict[str, list[str]]:
    """Lesson -> the pre-registered periods after ``period`` that measure it again (code review 2026-12-10: E1b's
    lesson is P2-A2's too)."""
    blocks = _period_blocks(root)
    ids = [str((b.get("period") or {}).get("id")) for b in blocks]
    if period not in ids:
        return {}
    out: dict[str, list[str]] = {}
    for block, block_id in list(zip(blocks, ids))[ids.index(period) + 1:]:
        for exp in block.get("experiments") or []:
            for i in exp.get("lesson_ids") or []:
                out.setdefault(str(i), []).append(block_id)
    return out


def period_proposals(root: Path) -> list[Proposal]:
    out: list[Proposal] = []
    for path, result in period_results(root):
        out += _experiment_proposals(root, path, result)
    judged = judged_period(root)
    if judged is not None:
        out += _next_period_proposals(root, judged)
    return out


def _experiment_proposals(root: Path, path: Path, result: dict[str, Any]) -> list[Proposal]:
    period = (result.get("period") or {}).get("id") or "?"
    later = _later_lessons(root, period)
    out = []
    for exp in result.get("experiments") or []:
        verdict = exp.get("verdict")
        if not exp.get("final") or verdict not in VERDICT_TITLE:
            continue
        lesson_ids = [str(i) for i in exp.get("lesson_ids") or []]
        evidence = {"verdict": verdict, "run_id": period, "criterion_id": exp.get("id"),
                    "sessions": exp.get("sessions"), "mean_daily_difference_pct": exp.get("mean_daily_difference_pct"),
                    "p_holm": exp.get("p_holm"), "lesson_ids": exp.get("lesson_ids"),
                    "file": str(path).replace("\\", "/")}
        remeasured = sorted({p for i in lesson_ids for p in later.get(i, [])})
        free = [i for i in lesson_ids if i not in later]  # lessons no later period measures again
        again = ""
        if remeasured:  # its pre-registered test there decides; no status changes on this verdict
            evidence["remeasured_in"] = remeasured
            again = (f"Ξαναμετριέται στην προεγγεγραμμένη περίοδο {', '.join(remeasured)}: καμία αλλαγή κατάστασης "
                     "ως την κρίση της")
        if not lesson_ids:  # P2-C measures a rule of the flow, not a stored lesson: no status to change
            change = {"passed": "Συζήτηση για αλλαγή του κανόνα (με tests, μαζί με το Claude)",
                      "failed": "Ο κανόνας μένει όπως είναι"}.get(
                          verdict, "Μία παράταση για μία ακόμα περίοδο (η προεγγραφή με το Claude)")
        elif not free:
            change = again
        elif verdict == "failed":
            evidence["action"] = lesson_action(free, "rejected")
            change = "Αν πεις ναι: ο Jarvis το απορρίπτει στο επόμενο πέρασμα (μένει στο ιστορικό)"
            change += f" ({', '.join(free)}). {again}" if again else ""
        elif verdict == "passed":
            change = "Να γίνει ενεργό (με tests, μαζί με το Claude)" + (f". {again}" if again else "")
        else:
            change = "Μία παράταση για μία ακόμα περίοδο (η προεγγραφή με το Claude)" + (f". {again}" if again else "")
        out.append(Proposal(source="period_experiment", source_key=f"{period}:{exp.get('id')}",
                            title=f"Περίοδος {period}, {exp.get('id')} {exp.get('title')}: {VERDICT_TITLE[verdict]}",
                            evidence=evidence, change=change, rules_review="section 14"))
    return out


def _next_period_proposals(root: Path, result: dict[str, Any]) -> list[Proposal]:
    """Once a period is judged: open lessons outside every period, for the first period not pre-registered yet (code
    review 2026-12-10: after P1 the next one, P2, was already pre-registered and running, so a yes would have changed
    it inside its window)."""
    out: list[Proposal] = []
    period = (result.get("period") or {}).get("id") or "?"
    ids = [str((b.get("period") or {}).get("id")) for b in _period_blocks(root)]
    last = ids[-1] if ids else period
    target = ("την επόμενη περίοδο μέτρησης" if last == period
              else f"την περίοδο μετά το {last} (το {last} είναι ήδη προεγγεγραμμένο)")
    import agent_learning_control_plane

    in_period = period_lesson_ids(root) | {str(i) for e in result.get("experiments") or []
                                           for i in e.get("lesson_ids") or []}
    evaluation = jarvis_health.read_json(root / "output" / "paper_learning" / "evaluation_latest.json") or {}
    follow = {str(i.get("lesson_id")): i.get("verdict") for i in evaluation.get("shadow_follow") or []}
    items = [i for i in agent_learning_control_plane.waiting_lesson_items(
        root / "data" / "market_intel.db", ("paper_trading", "jarvis_learning", "earnings_journal"),
        ("candidate", "shadow")) if str(i["lesson_id"]) not in in_period
        and follow.get(str(i["lesson_id"])) not in {"not_confirmed", "own_test"}]
    items.sort(key=lambda i: follow.get(str(i["lesson_id"])) != "confirmed")  # stable: the oldest first in each
    for item in items[:NEXT_PERIOD_PROPOSALS]:
        out.append(Proposal(
            source="next_period", source_key=f"{period}:{item['lesson_id']}",
            title=f"Για την επόμενη περίοδο: {item.get('proposed_change') or item['criterion_id']}",
            evidence={"verdict": "waiting", "run_id": period, "criterion_id": item["criterion_id"],
                      "waiting_since": item.get("waiting_since"), "task_id": item.get("task_id"),
                      "for_period_after": last},
            change=f"Αν πεις ναι: μπαίνει στην {target} (έως 5· η προεγγραφή με το Claude)",
            rules_review="section 14"))
    return out


def conflict_proposals(root: Path) -> list[Proposal]:
    """A finding that flipped sign leaves two open lessons saying opposite things (owner 2026-11-18): Jarvis proposes
    archiving the older one; the owner's yes is carried out on the next pass."""
    import agent_learning_control_plane

    out = []
    period = period_lesson_ids(root)
    for item in agent_learning_control_plane.conflicting_lessons(root / "data" / "market_intel.db"):
        in_period = str(item["lesson_id"]) in period
        out.append(Proposal(
            source="lesson_conflict", source_key=item["lesson_id"],
            title=f"Το εύρημα άλλαξε πρόσημο: «{item.get('proposed_change') or item['criterion_id']}» "
                  f"έναντι του νεότερου «{item.get('newer_proposed_change') or item['newer_criterion_id']}»",
            evidence={"verdict": "sign_flipped", "criterion_id": item["criterion_id"],
                      "newer_criterion_id": item["newer_criterion_id"], "status": item["status"],
                      "action": lesson_action([item["lesson_id"]], "archived")},
            change=("Αν πεις ναι: ο Jarvis αρχειοθετεί το παλιό στο επόμενο πέρασμα"
                    + (" (είναι πείραμα της περιόδου: βγαίνει από αυτήν)" if in_period else ""))))
    return out


FOLLOWED_SOURCES = {"paper_learning", "paper_learning_group"}


def _verdict_moved(root: Path, source: str, evidence: dict[str, Any], lesson_ids: list[str]) -> dict[str, str]:
    """Lessons of an approved "not confirmed" question whose verdict is another one by now (an evaluation ran between
    the page and this pass). A lesson or an evaluation that cannot be read keeps the owner's yes."""
    if source not in FOLLOWED_SOURCES or evidence.get("verdict") != "not_confirmed":
        return {}
    evaluation = jarvis_health.read_json(root / "output" / "paper_learning" / "evaluation_latest.json") or {}
    now = {str(i.get("lesson_id")): str(i.get("verdict")) for i in evaluation.get("shadow_follow") or []}
    return {i: now[i] for i in lesson_ids if i in now and now[i] != "not_confirmed"}


def _ensure(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS applied (proposal_id TEXT PRIMARY KEY, at TEXT NOT NULL,"
                 " result TEXT NOT NULL, detail_json TEXT NOT NULL)")
    conn.commit()


def apply_approved(root: Path, *, proposals_db: Path | None = None) -> list[dict[str, Any]]:
    """Carry out every approved proposal with a lesson action that was not carried out yet; one row per proposal.
    A transition the learning store refuses is recorded as refused (never forced) and shown in the report. A lesson
    whose verdict changed since the question is left in shadow and may be asked again (code review 2026-12-07)."""
    db = proposals_db or root / "data" / "jarvis" / "proposals.sqlite3"
    if not db.exists():
        return []
    if jarvis_tiers.tier_for("lesson") != "REVIEW":  # lessons are the owner's decision, never AUTO
        raise RuntimeError("lesson changes must be REVIEW")
    import agent_learning_control_plane as learning
    import market_intel_db

    done: list[dict[str, Any]] = []
    with closing(sqlite3.connect(db)) as conn:
        _ensure(conn)
        rows = conn.execute(
            "SELECT p.proposal_id, p.title, p.evidence_json, p.decided_session, p.source FROM proposals p"
            " LEFT JOIN applied a USING(proposal_id) WHERE p.state='approved' AND (a.proposal_id IS NULL OR a.at <"
            " (SELECT MAX(d.at) FROM decisions d WHERE d.proposal_id=p.proposal_id))"  # asked and answered again
            " ORDER BY p.proposal_id").fetchall()
        for pid, title, evidence_json, decided, source in rows:
            evidence = json.loads(evidence_json or "{}") or {}
            action = evidence.get("action")
            if not isinstance(action, dict) or action.get("kind") != ACTION_KIND:
                continue
            reason = f"owner via Jarvis ({decided}): {title}"
            lesson_ids = [str(i) for i in action.get("lesson_ids") or []]
            if action.get("to") not in APPLY_TARGETS:  # code review 2026-12-13 (X2): accepting is code, with Claude
                results = [{"lesson_id": i, "to": action.get("to"), "result": "refused",
                            "why": "ο Jarvis μόνο απορρίπτει ή αρχειοθετεί· αυτό γίνεται με το Claude, με tests"}
                           for i in lesson_ids]
                conn.execute("INSERT OR REPLACE INTO applied VALUES (?,?,?,?)",
                             (pid, datetime.now(timezone.utc).isoformat(), "refused",
                              json.dumps(results, ensure_ascii=False)))
                conn.commit()
                done.append({"proposal_id": pid, "title": title, "result": "refused", "lessons": results})
                continue
            moved =_verdict_moved(root, source, evidence, lesson_ids)
            results = [{"lesson_id": i, "to": action.get("to"), "result": "refused",
                        "why": f"η ετυμηγορία άλλαξε από τότε ({verdict})"} for i, verdict in moved.items()]
            kept = [i for i in lesson_ids if i not in moved]
            if moved and not kept:  # nothing of the question stands: it leaves, and returns if the verdict does
                conn.execute("UPDATE proposals SET state='withdrawn', updated_at=? WHERE proposal_id=?",
                             (datetime.now(timezone.utc).isoformat(timespec="seconds"), pid))
                conn.commit()
                done.append({"proposal_id": pid, "title": title, "result": "refused", "lessons": results})
                continue
            if moved:  # the yes covers only the lessons it is carried out for
                evidence = {**evidence, "lesson_ids": kept, "action": lesson_action(kept, str(action.get("to")))}
                conn.execute("UPDATE proposals SET evidence_json=? WHERE proposal_id=?",
                             (json.dumps(evidence, ensure_ascii=False, sort_keys=True), pid))
            with closing(market_intel_db.connect(root / "data" / "market_intel.db")) as intel:
                learning.init_schema(intel)
                for lesson_id in kept:
                    try:
                        learning.set_lesson_status(intel, lesson_id, str(action.get("to")), reason=reason)
                        results.append({"lesson_id": lesson_id, "to": action.get("to"), "result": "applied"})
                    except (KeyError, ValueError) as exc:
                        results.append({"lesson_id": lesson_id, "to": action.get("to"), "result": "refused",
                                        "why": str(exc)})
            applied = sum(r["result"] == "applied" for r in results)
            outcome = "refused" if not applied else "applied" if applied == len(results) else "partly"
            conn.execute("INSERT OR REPLACE INTO applied VALUES (?,?,?,?)", (pid, datetime.now(timezone.utc).isoformat(),
                                                                 outcome, json.dumps(results, ensure_ascii=False)))
            conn.commit()
            done.append({"proposal_id": pid, "title": title, "result": outcome, "lessons": results})
    return done
