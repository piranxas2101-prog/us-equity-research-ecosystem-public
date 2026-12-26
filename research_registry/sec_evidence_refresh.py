"""Small, bounded refresh of the SEC submission evidence the classification desk reads.

The SEC catalogue was read once, on 2026-09-16, so a company listed later has no SEC record and no vote on the desk.
This asks the SEC only for the companies that need it, one request per CIK, in this order:

1. ``open_desk_item``: an open desk item without a record, or with one older than 30 days;
2. ``no_sec_record``: no stored record lists the ticker (a new listing, or one that changed ticker);
3. ``record_of_other_company``: the stored record for the ticker belongs to another CIK;
4. ``old_record``: older than ``--stale-days``, only when that is given.

``plan`` and ``preview`` write nothing. ``run`` writes a new ``sec_evidence.sqlite3`` under ``data/babis_catalog``
and nothing in the registry; the next nightly reassessment reads it and applies what its rules allow, so a run
leads to classification changes. ``--out`` writes elsewhere, for ``preview``.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from .babis_catalog_v2 import normalize_cik
from .babis_sec_catalog import SecSource
from .classification_governance import disposition, latest_snapshot
from .classification_reassessment import CORPORATE, SHELL_HISTORY_MAX_AGE_DAYS, _effective_listings, load_sec, reassess_rows, sec_record
from .core import PROJECT, taxonomy
from .instrument_links import listing_cik, sec_identities

DESK_MAX_AGE_DAYS = SHELL_HISTORY_MAX_AGE_DAYS  # an older filing list no longer proves an open shell
MAX_CONSECUTIVE_FAILURES = 3
STOP_AT_ONCE = {"missing_configuration", "auth_failed", "forbidden_or_plan", "rate_limited"}
ORDER = ("open_desk_item", "no_sec_record", "record_of_other_company", "old_record")


def _older(record: dict[str, Any], now: datetime, days: int) -> bool:
    return datetime.fromisoformat(record["observed_at"]) < now - timedelta(days=days)


def select_targets(listings: list[dict[str, Any]], secs: dict[str, dict[str, Any]], identities: dict[str, Any],
                   desk: set[tuple[str, str]], *, now: datetime,
                   stale_days: int | None = None) -> tuple[list[dict[str, str]], list[str]]:
    """Companies to ask the SEC about, in order, and the tickers without one clear CIK (never guessed)."""
    exact, canonical = sec_identities(identities)
    found: dict[str, tuple[int, str, dict[str, str]]] = {}
    unidentified = []
    for listing in listings:
        if listing["instrument_type"] not in CORPORATE:
            continue
        ticker = listing["ticker"].upper()
        record = sec_record(secs, ticker)
        cik = listing_cik(listing, exact, canonical)
        if not cik:
            if not record:
                unidentified.append(ticker)
            continue
        if (listing["venue_code"], listing["ticker"]) in desk and (not record or _older(record, now, DESK_MAX_AGE_DAYS)):
            reason = "open_desk_item"
        elif not record:
            reason = "no_sec_record"
        elif normalize_cik(record["cik"]) != cik:
            reason = "record_of_other_company"
        elif stale_days is not None and _older(record, now, stale_days):
            reason = "old_record"
        else:
            continue
        age = record["observed_at"] if reason == "old_record" else ""  # the oldest first
        key = (ORDER.index(reason), age, {"ticker": ticker, "venue_code": listing["venue_code"], "cik": cik, "reason": reason})
        if cik not in found or key[:2] < found[cik][:2]:
            found[cik] = key
    ordered = sorted(found.values(), key=lambda item: (item[0], item[1], item[2]["ticker"]))
    return [item[2] for item in ordered], sorted(unidentified)


def fetch(targets: list[dict[str, str]], out: Path, *, max_requests: int, user_agent: str | None = None,
          interval: float = 0.12) -> dict[str, Any]:
    """At most ``max_requests`` requests, no retries. Without network it stops after three failures in a row."""
    folder = out / ("babis-sec-refresh-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    folder.mkdir(parents=True)
    source = SecSource(folder, max_requests, interval=interval, user_agent=user_agent)
    counts: Counter[str] = Counter()
    status, failures = "finished", 0
    try:
        for target in targets[:max_requests]:
            outcome = str(source.submissions(target["cik"]).get("status"))
            counts[outcome] += 1
            failures = failures + 1 if outcome == "timeout_or_network" else 0
            if outcome in STOP_AT_ONCE or failures >= MAX_CONSECUTIVE_FAILURES:
                status = "stopped:" + outcome
                break
        requests = source.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
    finally:
        source.db.close()
    result = {"status": status, "folder": str(folder), "requests": requests, "source_status": dict(counts),
              "left_for_next_run": len(targets) - counts["ok"], "registry_writes": 0}
    (folder / "report.json").write_text(json.dumps({**result, "targets": targets[:max_requests]}, ensure_ascii=False,
                                                   indent=2), encoding="utf-8")
    return result


def _open(root: Path) -> sqlite3.Connection:
    db = sqlite3.connect(f"file:{(root / 'data/research_registry.db').resolve().as_posix()}?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def _desk(db: sqlite3.Connection) -> set[tuple[str, str]]:
    return {(row[0], row[1]) for row in db.execute(
        "SELECT venue_code, ticker FROM classification_review_item WHERE status='open'")}


def plan(root: Path, stale_days: int | None = None) -> tuple[list[dict[str, str]], list[str]]:
    identities = json.loads((root / "cache/sec_company_tickers_exchange.json").read_text(encoding="utf-8-sig"))
    db = _open(root)
    try:
        listings, desk = _effective_listings(db, latest_snapshot(db)), _desk(db)
    finally:
        db.close()
    return select_targets(listings, load_sec(root), identities, desk, now=datetime.now(timezone.utc), stale_days=stale_days)


def refresh(root: Path = PROJECT, *, max_requests: int, stale_days: int | None = None, out: Path | None = None,
            user_agent: str | None = None) -> dict[str, Any]:
    targets, unidentified = plan(root, stale_days)
    summary = {"needed": dict(Counter(t["reason"] for t in targets)), "without_clear_cik": len(unidentified)}
    if not targets:
        return {"status": "nothing_needed", **summary}
    return {**fetch(targets, out or root / "data/babis_catalog", max_requests=max_requests, user_agent=user_agent), **summary}


def preview(root: Path, evidence: list[Path]) -> dict[str, Any]:
    """What the next reassessment would do with ``evidence`` added: the open desk items, and every other change."""
    nodes = taxonomy()[1]
    db = _open(root)
    try:
        rows, _ = reassess_rows(db, latest_snapshot(db), root=root, sec_extra=evidence)
        desk = _desk(db)
    finally:
        db.close()
    items, others, reopened = [], [], []
    for row in rows:
        entry = {"ticker": row["ticker"], "name": row.get("name"), "reason": row["reason"],
                 "from": [row["old_instrument_type"], row["old_node"]],
                 "to": [row["proposed_instrument_type"], row["proposed_node"]],
                 "sic": ((row.get("source_ref") or {}).get("details") or {}).get("sic")}
        if (row["venue_code"], row["ticker"]) in desk:
            items.append({**entry, "closes": row["status"] != "reassessment_review"})
        elif row["status"] == "reassessment_review":
            reopened.append(entry)
        elif disposition(row, nodes)[0] == "approval_candidate":
            others.append(entry)
    return {"desk_items": items, "other_changes": others, "review_rows_outside_desk": reopened}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("plan", "run", "preview"))
    parser.add_argument("--root", type=Path, default=PROJECT, help="project folder with data/ and cache/")
    parser.add_argument("--stale-days", type=int, help="also refresh records older than this")
    parser.add_argument("--max-requests", type=int, default=200)
    parser.add_argument("--out", type=Path, help="write the evidence here, where the nightly does not read it")
    parser.add_argument("--user-agent", help="use this instead of SEC_USER_AGENT; .env is then not read")
    parser.add_argument("--evidence", type=Path, nargs="*", default=[], help="preview: extra sec_evidence.sqlite3 files")
    args = parser.parse_args(argv)
    if not 1 <= args.max_requests <= 1000:
        parser.error("--max-requests must be 1..1000")
    missing = [str(path) for path in args.evidence if not path.is_file()]
    if missing:
        parser.error("no such evidence file: " + ", ".join(missing))
    if args.action == "plan":
        targets, unidentified = plan(args.root, args.stale_days)
        result: dict[str, Any] = {"needed": dict(Counter(t["reason"] for t in targets)), "targets": targets,
                                  "without_clear_cik": unidentified}
    elif args.action == "run":
        result = refresh(args.root, max_requests=args.max_requests, stale_days=args.stale_days, out=args.out,
                         user_agent=args.user_agent)
    else:
        result = preview(args.root, [path.resolve() for path in args.evidence])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if str(result.get("status", "")).startswith("stopped:") else 0


if __name__ == "__main__":
    raise SystemExit(main())
