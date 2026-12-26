"""Repair of the price store: the stored histories that mix two price bases (2026-12-24, RULES_REVIEW section 49).

``price_history_store.py`` no longer stores such a session, but does not touch what it stored before. This command
lists it. Without ``--apply`` it is a dry run: it reads the files, asks nobody and writes nothing in the store.
``--apply`` needs the owner's yes: it reads the listed symbols again from Yahoo (batches of 40), keeps a copy of every
file it replaces, and leaves out what is still on another basis. No price is corrected or filled in. It may be run
again later: histories cut earlier are asked for again and grow back when Yahoo has carried the split all the way.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any, Callable

import pandas as pd

import price_history_store as phs
import trading_clock as tc

# a program that writes the store or reads it for tonight's work
BUSY = re.compile(r"daily_pipeline\.py|price_history_store\.py|macro_environment\.py|us_equity_monitor\.py|"
                  r"fallback_research\.py|jarvis\.py|start_trader_|run_full_research|_lab\.py", re.IGNORECASE)

SHORT_ANSWER_DAYS = 30  # an answer that begins this much later than the stored history does not replace it


def repair(directory: Path = phs.DEFAULT_DIR, *, apply: bool = False, backup: Path | None = None, batch: int = 40,
           pause: float = 1.5, today: date | None = None,
           download: Callable[[list[str], date], dict[str, pd.DataFrame]] = phs._download,
           progress: Callable[[str], None] = print) -> dict[str, Any]:
    """The stored histories with a clear jump: a ``fault``, or one ``to_judge`` (a stored file does not know the split
    events, and a busy split day looks like a real move: GITS 2025-01-27, JTAI 2026-07-15), and the ones already on
    the list of ``_basis_unknown.json``, which Yahoo may have settled since (``left_out``). The dry run
    reads the files, asks nobody and writes nothing. ``apply`` reads those symbols again in full, keeps a copy of every
    file it replaces, and leaves out what is still on another basis; a genuine move leaves its file untouched."""
    today = today or date.today()
    rows: list[dict[str, Any]] = []
    listed = directory / phs.UNKNOWN_FILE
    left_before = json.loads(listed.read_text(encoding="utf-8")) if listed.is_file() else {}
    for path in sorted(directory.glob("*.csv.gz")):
        symbol = path.name[:-7]
        stored = phs.load(symbol, directory)
        if stored is None:
            continue
        jumps = phs.basis_faults(stored)
        if not jumps and symbol not in left_before:
            continue
        faulty = any(f["kind"] in phs.FAULTS for f in jumps)
        kept, left_out, waits = phs._settle(stored)
        status = "fault" if faulty else "left_out" if symbol in left_before else "to_judge"
        rows.append({"symbol": symbol, "status": status, "sessions": len(stored),
                     "unknown_if_not_healed": len(stored) - len(kept), "waits": waits,
                     "jumps": [{**f, "start": str(f["start"]), "end": str(f["end"]), "factor": round(f["factor"], 4)}
                               for f in jumps], "outcome": "would_read_again"})
    if apply:
        if backup is None:
            raise ValueError("apply needs a backup folder")
        closed = tc.last_closed_session(datetime.now(timezone.utc))
        left: dict[str, dict[str, Any] | None] = {}
        start = today - timedelta(days=365 * phs.HISTORY_YEARS + 2)
        for offset in range(0, len(rows), batch):
            chunk = rows[offset:offset + batch]
            try:  # the file name is the symbol with its dot or dash as "_"; Yahoo writes both as "-"
                answers = download([r["symbol"].replace("_", "-") for r in chunk], start)
            except Exception as exc:  # noqa: BLE001 - one failed batch must not stop the rest
                progress(f"[BATCH FAILED] {chunk[0]['symbol']}..{chunk[-1]['symbol']}: {type(exc).__name__}")
                answers = {}
            for row in chunk:
                row["outcome"] = _repair_one(row, answers.get(row["symbol"].replace("_", "-")), bool(answers), closed,
                                             directory, backup, left, pd.Timestamp(start))
            phs._record_unknown(directory, left)
            progress(f"[REPAIR] {min(offset + batch, len(rows))} of {len(rows)}")
            time.sleep(pause)
    counts: dict[str, int] = {}
    for row in rows:
        for key in (row["status"], row["outcome"], *{j["kind"] for j in row["jumps"]}):
            counts[key] = counts.get(key, 0) + 1
    return {"schema": "ecosystem.price_history_repair.v1", "applied": apply, "directory": str(directory),
            "made_at": datetime.now(timezone.utc).isoformat(), "counts": counts, "symbols": rows}


def _repair_one(row: dict[str, Any], fresh: pd.DataFrame | None, yahoo_answers: bool, closed: date | None,
                directory: Path, backup: Path, left: dict[str, dict[str, Any] | None], asked_from: pd.Timestamp) -> str:
    symbol = row["symbol"]
    stored = phs.load(symbol, directory)
    if fresh is not None and closed is not None:
        fresh = fresh[fresh.index.date <= closed]
    if stored is None:
        return "no_answer"
    if fresh is None or fresh.empty:
        if not yahoo_answers or row["status"] != "fault":
            return "no_answer"
        kept, left_out, _ = phs._settle(stored)  # Yahoo no longer knows the symbol: only what is on one basis stays
        outcome = "marked_unknown"
    elif fresh.index.min() > max(stored.index.min(), asked_from) + pd.Timedelta(days=SHORT_ANSWER_DAYS):
        return "short_answer"  # a cut answer, or a ticker another company has taken: years are not replaced by it
    else:
        jumps = [f for f in phs.basis_faults(fresh) if f["kind"] != "move"]
        kept, left_out, waits = phs._settle(fresh.sort_index())
        if row["status"] == "left_out" and len(kept) <= len(stored):
            return "still_left_out"
        if row["status"] == "to_judge" and left_out is None and not waits and phs._consistent(stored, fresh):
            return "unclear" if jumps else "genuine"
        outcome = "waiting" if waits else "replaced" if left_out is None else "replaced_in_part"
    if kept.empty:
        return "no_answer"
    backup.mkdir(parents=True, exist_ok=True)
    path = phs._path(directory, symbol)
    shutil.copy2(path, backup / path.name)
    phs._write(kept, symbol, directory)
    left[symbol] = left_out
    row["sessions_after"] = len(kept)
    return outcome


def busy_programs() -> list[str]:
    from install_release import running_processes

    return [p.command for p in running_processes() if BUSY.search(p.command)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=phs.DEFAULT_DIR)
    parser.add_argument("--apply", action="store_true",
                        help="read the listed symbols again and replace their files (needs the owner's yes)")
    parser.add_argument("--report", type=Path, help="write the full list to this JSON file")
    args = parser.parse_args(argv)
    if args.apply:
        try:
            busy = busy_programs()
        except Exception as exc:  # noqa: BLE001 - unknown is not quiet
            busy = [f"the list of programs cannot be read: {exc}"]
        if busy:
            print("Not now, nothing changed. Running: " + "; ".join(busy), file=sys.stderr)
            return 2
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = args.dir.parent / "backups" / f"price_history_repair_{stamp}"
    report = repair(args.dir, apply=args.apply, backup=backup)
    if args.report:
        args.report.write_text(json.dumps(report, indent=1), encoding="utf-8")
    for row in report["symbols"]:
        jumps = ", ".join(f"{j['start']} x{j['factor']:g} {j['kind']}" for j in row["jumps"])
        print(f"{row['symbol']:<8} {row['status']:<9} {row['outcome']:<17} {row['unknown_if_not_healed']:>5} of "
              f"{row['sessions']} sessions unknown if not healed | {jumps}")
    print(json.dumps({"applied": report["applied"], "backup": str(backup) if args.apply else None,
                      "counts": report["counts"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
