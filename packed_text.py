"""Long JSON texts of data/market_intel.db stored compressed (owner 2026-12-15): five columns held ~29 of its 57 GB.

``unpack`` reads both forms, so every reader works on an old and on a converted database. ``pack`` compresses only in
a database that carries the marker table, which ``pack_market_intel.py`` writes in the converted copy: an unconverted
database (or the old one put back) keeps plain text. Hashes are always taken from the text, never from the stored form.
"""
from __future__ import annotations

from datetime import datetime, timezone
import sqlite3
from typing import Any
import zlib

MARKER = "packed_text_storage"
MIN_CHARS = 512  # shorter texts gain nothing
# table -> column; the trader signals (written by release files) wait until period P1 ends
COLUMNS = {
    "agent_learning_episodes": "decision_json",
    "ecosystem_information_object": "payload_json",
    "ecosystem_observation_store": "payload_json",
    "trader_experiments": "payload_json",
    "information_observations": "payload_json",
}


class PackedTextError(ValueError):
    """A stored text that cannot be read back."""


def enabled(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (MARKER,)).fetchone() is not None


def enable(conn: sqlite3.Connection) -> None:
    conn.execute(f"CREATE TABLE IF NOT EXISTS {MARKER} (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    conn.execute(f"INSERT OR IGNORE INTO {MARKER} VALUES (1, ?)", (datetime.now(timezone.utc).isoformat(),))


def compress(text: Any) -> Any:
    """The stored form of one text: bytes when that is smaller, else the value as it is."""
    if not isinstance(text, str) or len(text) < MIN_CHARS:
        return text
    raw = text.encode("utf-8")
    packed = zlib.compress(raw, 6)
    return packed if len(packed) < len(raw) else text


def pack(conn: sqlite3.Connection, text: Any) -> Any:
    return compress(text) if enabled(conn) else text


def unpack(value: Any) -> Any:
    if not isinstance(value, bytes):
        return value
    try:
        return zlib.decompress(value).decode("utf-8")
    except (zlib.error, UnicodeDecodeError) as exc:
        raise PackedTextError(f"A stored text cannot be read back: {exc}") from exc
