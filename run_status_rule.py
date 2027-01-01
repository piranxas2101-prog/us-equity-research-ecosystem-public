"""Does a finished nightly need a look? The reasons, by name.

Until 2027-01 a run was ``completed`` only with zero open evidence gaps. There are always about 240, so every night read
"needs a look", also the nights when the traders could judge almost no symbol. This rule asks what makes a night worse:
- technical errors, failed checks, the agents' audit, steps that failed after the research, companies whose analysis failed;
- symbols the traders could not judge, because the last session's close was missing;
- open gaps per shortlisted company, against the median of the previous runs.
A figure a run did not record is unknown, and an unknown figure asks for a look: it never counts as good.

It decides only the label of the run. It reads files the run already wrote and changes no score, limit or order.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics
from typing import Any

from jarvis_health import PRICE_STORE_BEHIND_SHARE
import run_performance_log

ROOT = Path(__file__).resolve().parent
OUTPUT = Path("output") / "run_status_latest.json"
POINTER = Path("output") / "full_research_control_plane_background_latest.json"
FINISHED = {"completed", "completed_review_required"}
MISSING_CLOSE_SHARE = PRICE_STORE_BEHIND_SHARE  # the share above which Jarvis reports the price store as failed
GAP_MARGIN = 0.10          # above the median of the previous runs
HISTORY_RUNS, HISTORY_MIN = 14, 5


def _number(value: Any) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def gap_rate(row: dict[str, Any]) -> float | None:
    """Open gaps per shortlisted company, without the partial sector evidence (tracked, never asks for action)."""
    gaps, partial, shortlist = (_number(row.get(k)) for k in ("gaps_open", "gap_sector_evidence_partial", "shortlist"))
    return None if gaps is None or partial is None or not shortlist else (gaps - partial) / shortlist


def judge(row: dict[str, Any], history: list[dict[str, Any]], *, gap_margin: float = GAP_MARGIN) -> dict[str, Any]:
    """The label of one run and why. ``history``: rows of run_performance_history.csv of earlier runs, oldest first."""
    reasons: list[dict[str, str]] = []

    def add(code: str, text: str) -> None:
        reasons.append({"code": code, "text": text})

    for key, label in (("technical_errors", "τεχνικά σφάλματα"), ("failed_error_checks", "έλεγχοι που απέτυχαν"),
                       ("batch_failed", "εταιρείες που απέτυχε η ανάλυσή τους")):
        value = _number(row.get(key))
        if value is None:
            add(f"{key}_unknown", f"δεν ξέρουμε: {label}")
        elif value > 0:
            add(key, f"{label}: {value:g}")
    if row.get("agent_audit") != "pass":
        add("agent_audit", f"ο έλεγχος των agents δεν πέρασε ({row.get('agent_audit') or 'άγνωστο'})")
    warnings = row.get("after_run_warnings")
    if warnings:
        add("after_run_warnings", "βήματα μετά την έρευνα που απέτυχαν: " + " · ".join(str(w) for w in warnings))

    expected, judged = _number(row.get("symbols_expected")), _number(row.get("symbols_judged"))
    if not expected or judged is None:
        add("missing_closes_unknown", "δεν ξέρουμε πόσες μετοχές είχαν το τελευταίο κλείσιμο")
    elif 1 - judged / expected > MISSING_CLOSE_SHARE:
        add("missing_closes", f"ο Yankos δεν μπορούσε να κρίνει {expected - judged:.0f} από {expected:.0f} μετοχές: "
                              "έλειπε το τελευταίο κλείσιμο")

    rate = gap_rate(row)
    earlier = [r for r in history if r.get("status") in FINISHED and r.get("run_id") != row.get("run_id")]
    rates = [value for value in map(gap_rate, earlier) if value is not None][-HISTORY_RUNS:]
    if rate is None or len(rates) < HISTORY_MIN:
        add("gaps_unknown", "δεν ξέρουμε αν τα κενά στοιχείων είναι περισσότερα από το συνηθισμένο")
    elif rate > statistics.median(rates) * (1 + gap_margin):
        add("gaps", f"κενά στοιχείων ανά 100 εταιρείες: {100 * rate:.1f}, συνήθως {100 * statistics.median(rates):.1f}")
    return {"status": "completed_review_required" if reasons else "completed", "reasons": reasons}


def current_row(root: Path, run_id: str) -> dict[str, Any]:
    """The figures of the run that just finished, from its own files. A file of another run is not read."""
    load = run_performance_log._load
    pointer, receipt = load(root / POINTER), load(root / "output" / "research_run_receipt_latest.json")
    pointer = pointer if pointer.get("run_id") == run_id else {}
    receipt = receipt if receipt.get("run_id") == run_id else {}
    art = root / "output" / "runs" / run_id / "artifacts"
    row: dict[str, Any] = {
        "run_id": run_id, "technical_errors": pointer.get("technical_errors"), "agent_audit": pointer.get("agent_audit_status"),
        "after_run_warnings": pointer.get("after_run_warnings"),
        "failed_error_checks": (receipt.get("review_reasons") or {}).get("failed_error_checks"),
        "batch_failed": (load(art / "fundamental_control_plane_batch_latest.json").get("counts") or {}).get("failed"),
        "shortlist": load(art / "babis_shortlist_latest.json").get("shortlist_total")}
    if receipt:
        row["gaps_open"] = receipt.get("gap_total_open")
        row["gap_sector_evidence_partial"] = sum(
            int(gap["count"]) for gap in receipt.get("gap_breakdown") or []
            if gap["status"] == "open" and gap["reason_code"] == "sector_evidence_partial")
    row.update(run_performance_log.judged_symbols(load(art / "yankos_strategy_latest.json").get("results") or []))
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    row = current_row(args.root, args.run_id)
    history = run_performance_log._read(args.root / "output" / run_performance_log.CSV_NAME)
    result = {"schema": "ecosystem.run_status.v1", "run_id": args.run_id, **judge(row, history), "figures": row}
    path = args.root / OUTPUT
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    print(json.dumps({"run_id": args.run_id, "status": result["status"], "reasons": [r["code"] for r in result["reasons"]]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
