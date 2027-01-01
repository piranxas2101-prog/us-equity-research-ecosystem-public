"""How the night's research went, for the Control Center page Run (owner 2027-01-01).

Pure and read-only: it names what the run wrote itself (its pointer, its pipeline state, the performance history).
Design: ``docs/superpowers/specs/2027-01-01-control-center-run-page-design.md``.
"""
from __future__ import annotations

from typing import Any

NIGHTS = 14
NOT_FINISHED = {"failed", "interrupted", "stopped_by_owner"}


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def steps(pipeline: dict[str, Any] | None, table: dict[str, Any], blocks: dict[str, str]) -> dict[str, Any] | None:
    """Every step of the night with its own words. The runner writes a step when it ends, so the step running now is
    the first of the table that is not written yet."""
    if not pipeline:
        return None
    done = {stage.get("name"): stage for stage in pipeline.get("stages") or []}
    rows = []
    for key, step in table.items():
        stage = done.get(key) or {}
        rows.append({"key": key, "block": blocks.get(step.block, step.block), "does": step.does, "status": stage.get("status"),
                     **{k: stage.get(k) for k in ("started_at", "finished_at", "seconds")}})
    waiting = [row["key"] for row in rows if row["status"] is None]
    return {"current_step": waiting[0] if waiting and pipeline.get("status") == "running" else None, "steps": rows}


def nights(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last full runs, oldest first; hours stay None when the run did not write them."""
    full = [row for row in history if str(row.get("run_id") or "").startswith("full_research_")]
    return [{"run_id": row["run_id"], "started_at": row.get("started_at") or None, "hours": _number(row.get("wall_hours")),
             "failed": row.get("status") in NOT_FINISHED} for row in full[-NIGHTS:]]


def figures(row: dict[str, Any] | None) -> dict[str, float | None]:
    return {key: _number((row or {}).get(key)) for key in ("shortlist", "petros_candidate", "petros_verdict_changes")}


def problems(run: dict[str, Any], step_rows: list[dict[str, Any]], row: dict[str, Any] | None) -> list[str]:
    """What went wrong, in words; an empty list only when the run itself says that nothing did."""
    found = []
    errors = _number(run.get("technical_errors"))
    if errors is None:
        found.append("Άγνωστο αν είχε τεχνικά σφάλματα")
    elif errors:
        found.append("Ένα τεχνικό σφάλμα" if errors == 1 else f"{errors:.0f} τεχνικά σφάλματα")
    if run.get("agent_audit_status") != "pass":
        found.append("Ο έλεγχος των agents δεν πέρασε" if run.get("agent_audit_status") else "Άγνωστο αν πέρασε ο έλεγχος των agents")
    for step in step_rows:
        if step["status"] == "failed":
            found.append(f"Σταμάτησε στο βήμα: {step['does']}")
        elif step["status"] == "warning":
            failed = _number((row or {}).get("batch_failed")) if step["key"] == "control_plane_batch" else None
            found.append(("Σε μία εταιρεία δεν φτιάχτηκε" if failed == 1 else f"Σε {failed:.0f} εταιρείες δεν φτιάχτηκε")
                         + " ο φάκελος στοιχείων" if failed else f"Δεν έκλεισε καθαρά το βήμα: {step['does']}")
    return found
