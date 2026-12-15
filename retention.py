"""Disk retention for the runtime state (owner 2026-11-18, ADR-002): a report first, deletion only on the owner's yes.

Runtime state had reached ~73 GB. Each rule below says what it may remove and why that is safe; ``report`` (the
default) only lists the candidates with their size. ``apply --rule <name> --yes`` deletes one rule's candidates and
prints what it removed. The one thing that deletes by itself is ``auto`` (owner 2026-12-15), and only copies. A rule never touches the audit record (``output/runs/<run_id>/``,
read by the results journal and the holding shadows), the databases or anything newer than its age limit.

* ``baseline_compare`` - ``output/baseline_compare_<timestamp>/``: the previous night's ``*_latest`` files, copied
  only for that run's compare step (and the newest one by the follow-up rerun). The newest ``KEEP_BASELINES`` stay.
* ``test_reports`` - ``output/ecosystem_test_reports/<run_id>/``: each run's agent-audit report, written once and read
  by no step afterwards; older than ``REPORT_DAYS`` days.
* ``logs`` - files in ``logs/`` older than ``LOG_DAYS`` days.

``auto`` (run by ``hibernate_after_run.ps1`` after a finished nightly) removes the dated copies of the research packet,
the Babis shortlist and the instrument observations in ``output/`` (the newest ``KEEP_COPIES`` of each stay: the pre-open
check reads the current one) and the files of the older ``baseline_compare`` folders - each one only when a file with the
same size and sha256 is in ``output/runs/<run_id>/artifacts/`` at that moment. Anything without such a copy stays.

Reported only (no rule deletes them): ``output/runs`` (the audit record) and the SQLite stores in ``data/``; the
largest, ``data/market_intel.db``, needs its own plan (what it keeps and for how long) decided with the owner.

    python retention.py                      # report
    python retention.py apply --rule logs --yes
    python retention.py auto --dry-run       # what the nightly's cleanup would remove
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import time
from typing import Any

ROOT = Path(__file__).resolve().parent
KEEP_BASELINES = 3
KEEP_COPIES = 7
COPIES = ("fundamental_research_packet", "babis_shortlist", "all_listed_instrument_observations")
REPORT_DAYS = 60
LOG_DAYS = 60
RULES = ("baseline_compare", "test_reports", "logs")


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _older(path: Path, days: int, now: float) -> bool:
    return path.stat().st_mtime < now - days * 86400


def candidates(root: Path, rule: str, *, now: float | None = None) -> list[Path]:
    now = now or time.time()
    out = root / "output"
    if rule == "baseline_compare":
        folders = sorted((p for p in out.glob("baseline_compare_*") if p.is_dir()), key=lambda p: p.name)
        return folders[:-KEEP_BASELINES] if len(folders) > KEEP_BASELINES else []
    if rule == "test_reports":
        base = out / "ecosystem_test_reports"
        return sorted(p for p in base.iterdir() if p.is_dir() and _older(p, REPORT_DAYS, now)) if base.is_dir() else []
    if rule == "logs":
        base = root / "logs"
        return sorted(p for p in base.rglob("*") if p.is_file() and _older(p, LOG_DAYS, now)) if base.is_dir() else []
    raise ValueError(f"unknown rule {rule!r}")


def report(root: Path, *, now: float | None = None) -> dict[str, Any]:
    rules = {}
    for rule in RULES:
        found = candidates(root, rule, now=now)
        rules[rule] = {"items": len(found), "gb": round(sum(_size(p) for p in found) / 2**30, 2),
                       "oldest": found[0].name if found else None, "newest": found[-1].name if found else None}
    kept = {}
    for rel in ("output/runs", "data/market_intel.db", "data/research_registry.db", "data/paper_learning.db"):
        path = root / rel
        kept[rel] = round(_size(path) / 2**30, 2) if path.exists() else None
    return {"rules": rules, "kept_reported_only": kept,
            "would_free_gb": round(sum(r["gb"] for r in rules.values()), 2)}


def apply(root: Path, rule: str, *, now: float | None = None) -> dict[str, Any]:
    found = candidates(root, rule, now=now)
    freed = 0
    for path in found:
        freed += _size(path)
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    return {"rule": rule, "removed": len(found), "freed_gb": round(freed / 2**30, 2),
            "at": datetime.now().astimezone().isoformat(timespec="seconds")}


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _old_copies(root: Path) -> list[Path]:
    """The files ``auto`` may remove, if the archive holds the same bytes."""
    out, found = root / "output", []
    for name in COPIES:
        dated = re.compile(rf"{name}_(?:full_research_|run_)?(\d{{8}}_\d{{6}})\.json")
        stamps = {path: match[1] for path in out.glob(f"{name}_*.json") if (match := dated.fullmatch(path.name))}
        found += sorted(stamps, key=lambda path: stamps[path])[:-KEEP_COPIES]
    for folder in candidates(root, "baseline_compare"):
        found += sorted(p for p in folder.iterdir() if p.is_file())
    return found


def auto(root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Remove the old copies whose bytes are archived under ``output/runs``; everything else stays."""
    archived: dict[int, list[Path]] = {}
    for path in (root / "output" / "runs").glob("*/artifacts/*"):
        if path.is_file():
            archived.setdefault(path.stat().st_size, []).append(path)
    removed = freed = without_copy = errors = 0
    for path in _old_copies(root):
        try:
            size = path.stat().st_size
            same_size = archived.get(size) or []
            digest = _sha256(path) if same_size else None
            if not any(_sha256(kept) == digest for kept in same_size):
                without_copy += 1
                continue
            if not dry_run:
                path.unlink()
                if path.parent.name.startswith("baseline_compare_") and not any(path.parent.iterdir()):
                    path.parent.rmdir()
        except OSError:  # held open by another program: the next night tries again
            errors += 1
            continue
        removed += 1
        freed += size
    return {"rule": "auto_duplicates", "removed": removed, "freed_gb": round(freed / 2**30, 2),
            "kept_without_copy": without_copy, "errors": errors, "dry_run": dry_run,
            "at": datetime.now().astimezone().isoformat(timespec="seconds")}


def _log(root: Path, result: dict[str, Any]) -> None:
    log = root / "data" / "retention_log.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(result, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Runtime-state retention: report, or apply one rule on the owner's yes.")
    parser.add_argument("command", nargs="?", default="report", choices=("report", "apply", "auto"))
    parser.add_argument("--rule", choices=RULES)
    parser.add_argument("--yes", action="store_true", help="the owner approved deleting this rule's candidates")
    parser.add_argument("--dry-run", action="store_true", help="auto: count only, delete nothing")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    if args.command == "apply":
        if not args.rule or not args.yes:
            parser.error("apply needs --rule and --yes (the owner's approval)")
        result = apply(args.root, args.rule)
        _log(args.root, result)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "auto":
        result = auto(args.root, dry_run=args.dry_run)
        if not args.dry_run:
            _log(args.root, result)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    print(json.dumps(report(args.root), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
