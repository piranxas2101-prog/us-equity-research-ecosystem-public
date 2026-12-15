"""Convert data/market_intel.db to compressed texts (owner 2026-12-15), never working on the live file.

``prepare`` takes a snapshot of the live database, notes a digest of every long text and every table's row count,
compresses the texts on the snapshot (``packed_text.COLUMNS``), writes a compact file with ``VACUUM INTO`` and checks
it: the same digests after reading every text back, the same counts, ``quick_check`` and the same sample searches.
``compact_market_intel.py swap`` then puts it in place: only if the live file did not change since the snapshot and no
program holds it open; the old file stays in ``data/backups/`` until the owner says it can go.

    python pack_market_intel.py               # prepare (needs about twice the database's size free)
    python compact_market_intel.py swap
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any

import compact_market_intel as compact_tool
import packed_text

ROOT = Path(__file__).resolve().parent


def _present(conn: sqlite3.Connection) -> dict[str, str]:
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {table: column for table, column in packed_text.COLUMNS.items() if table in names}


def _digests(conn: sqlite3.Connection) -> dict[str, str]:
    """One digest per column over (rowid, key, text as a reader gets it). The rowid is part of it because the search
    index points to it."""
    out = {}
    for table, column in _present(conn).items():
        key = conn.execute(f'SELECT name FROM pragma_table_info("{table}") WHERE pk=1').fetchone()[0]
        digest = hashlib.sha256()
        for rowid, name, value in conn.execute(f'SELECT rowid,"{key}","{column}" FROM "{table}" ORDER BY rowid'):
            text = packed_text.unpack(value)
            digest.update(f"{rowid}\x00{name}\x00{type(text).__name__}\x00{text}\x01".encode("utf-8"))
        out[f"{table}.{column}"] = digest.hexdigest()
    return out


def _pack_tables(conn: sqlite3.Connection) -> dict[str, int]:
    conn.create_function("pack_text", 1, packed_text.compress, deterministic=True)
    packed = {}
    for table, column in _present(conn).items():
        conn.execute(f'UPDATE "{table}" SET "{column}"=pack_text("{column}") '
                     f"WHERE typeof(\"{column}\")='text' AND length(\"{column}\")>={packed_text.MIN_CHARS}")
        packed[f"{table}.{column}"] = conn.execute(
            f"SELECT COUNT(*) FROM \"{table}\" WHERE typeof(\"{column}\")='blob'").fetchone()[0]
        conn.commit()
        compact_tool._log(f"  {table}: {packed[f'{table}.{column}']} texts compressed")
    return packed


def prepare(root: Path) -> dict[str, Any]:
    work, live = root / compact_tool.WORK, root / compact_tool.LIVE
    work.mkdir(parents=True, exist_ok=True)
    (work / "state.json").unlink(missing_ok=True)  # an older preparation must not be swapped in
    snapshot, compact = work / "snapshot.db", work / "compact.db"
    for path in (snapshot, compact):
        path.unlink(missing_ok=True)
    with closing(sqlite3.connect(live, timeout=60)) as conn:
        if packed_text.enabled(conn):
            return {"status": "nothing_to_do"}
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = compact_tool.live_state(root)
    compact_tool._log(f"snapshot -> {snapshot}")
    with closing(sqlite3.connect(f"file:{live.as_posix()}?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(snapshot)) as dst:
        src.backup(dst, pages=65536)
    with closing(sqlite3.connect(snapshot)) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=OFF")  # a working copy: a crash only means running prepare again
        compact_tool._log("reading every text once (digests, counts, sample searches)")
        tables = compact_tool._tables(conn)
        digests = _digests(conn)
        queries = compact_tool._queries(conn)
        expected = compact_tool._results(conn, queries)
        conn.row_factory = None
        compact_tool._log("compressing the texts on the snapshot")
        packed = _pack_tables(conn)
        packed_text.enable(conn)
        conn.commit()
        compact_tool._log(f"VACUUM INTO {compact}")
        conn.execute("VACUUM INTO ?", (str(compact),))
    compact_tool._log("checking the compact file: every text is read back")
    with closing(sqlite3.connect(compact)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")  # as the live database
        check = conn.execute("PRAGMA quick_check").fetchone()[0]
        got_tables = compact_tool._tables(conn)
        got_tables.pop(packed_text.MARKER, None)
        same_texts = _digests(conn) == digests
        same_results = compact_tool._results(conn, queries) == expected
    live_gb, compact_gb = (round(p.stat().st_size / 2**30, 2) for p in (snapshot, compact))
    snapshot.unlink()
    state = {"prepared_at": datetime.now().astimezone().isoformat(timespec="seconds"), "live_before": before,
             "compact": str(compact), "live_gb": live_gb, "compact_gb": compact_gb, "packed": packed,
             "quick_check": check, "same_table_counts": got_tables == tables, "same_texts": same_texts,
             "queries": len(queries), "same_search_results": same_results}
    state["ready"] = check == "ok" and got_tables == tables and same_texts and same_results
    (work / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    start = time.time()
    result = prepare(args.root)
    print(json.dumps({**result, "seconds": round(time.time() - start)}, ensure_ascii=False, indent=2))
    return 0 if result.get("ready") or result.get("status") == "nothing_to_do" else 1


if __name__ == "__main__":
    sys.exit(main())
