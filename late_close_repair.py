"""One-time repair: held trades whose closing order ended unfilled and another order closed them later.

On 2026-11-26 (a holiday) and 2026-12-03 the closes of 23 held positions were canceled or rejected; the next session's
preflight closed them, by orders the ledger never saw, so their records stayed at the price of the decision. Newer
cases are settled by the ledger itself (``paper_trade_ledger.attach_closing_orders``, up to ``LATE_CLOSE_DAYS``).

Input: a JSON file, record_id -> the order that really closed the position. Each order is read from the broker by its id
(read-only, no order is sent) and must match the closed position: symbol, closing side, whole quantity, filled after the
close decision and within ``LATE_CLOSE_DAYS``. One that does not match leaves its record as it is and is reported. The
result is computed by the ledger's own ``record_exit_fills`` / ``apply_exit_fills``, never written here;
``result_at_decision_pct`` stays beside it and ``exit_session`` becomes the session of the fill, so SPY is compared over
the window the position was really held.

A dry run (the default) works on a copy in memory. ``--apply`` keeps a copy of the database first. A second run finds
the records at their fill and changes nothing. Eligible are complete held trades measured at the decision, and:

Same-day trades no one closed (owner 2026-12-15: "write them"). On 2026-10-22 the monitors did not start ("No submitted
orders", Miltos entered later), so INCY, ROKU, MIAX and AMD were closed the next morning and their records had no
result. There was no close decision and the registry has no line for them, so the closing order is checked against the
order that opened the position, read from the session's closed orders (read-only): same entry price and time, then
symbol, closing side, whole quantity and a fill in a later session. ``exit_reason`` becomes ``late_close`` - they were
held one night by mistake, it is not an end-of-day close; the ledger writes it, as for any such trade - and ``holding_class`` stays the one they were opened with. The learning
shows them on their own line and judges nothing with them (owner 2026-12-15, ``paper_learning.judged``).
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime
import json
import math
import os
from pathlib import Path
import sqlite3
from typing import Any, Callable

import paper_trade_ledger as ledger

SAME_FILL_SECONDS = 0.001  # the ledger keeps Alpaca's nanoseconds, its order list gives rounded microseconds
NO_LOG = Path(os.devnull)  # not a file: the ledger's steps then look only at the orders given here


def _closed_row(closed_log: Path, record_id: str) -> dict[str, Any] | None:
    """The registry's line of the position (the only one with its id, else unknown)."""
    found = []
    for row in ledger._closed_rows(closed_log):
        try:
            opened = date.fromisoformat(str(row["opened_session"]))
        except (KeyError, ValueError):
            continue
        if ledger.record_id(opened, "trade", str(row.get("agent") or ""), str(row.get("symbol") or "").upper(),
                            str(row.get("playbook") or ""), str(row.get("direction") or "")) == record_id:
            found.append(row)
    return found[0] if len(found) == 1 else None


def _never_closed(record: dict[str, Any]) -> bool:
    """A same-day trade whose session ended without any closing order the ledger knows of."""
    return (record.get("kind") == "trade" and not record.get("complete") and record.get("result_pct") is None
            and not record.get("holding_horizon_sessions") and not record.get("exit_order_id")
            and record.get("exit_reason") == "unknown")


def _same_moment(a: datetime | None, b: datetime | None) -> bool:
    if a is None or b is None or (a.tzinfo is None) != (b.tzinfo is None):
        return False
    return abs((a - b).total_seconds()) <= SAME_FILL_SECONDS


def _opened_position(record: dict[str, Any], orders: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The position as its entry order opened it, in the fields ``mismatch`` reads; None unless exactly one order of
    the session is the record's entry (symbol, side, price and time of the fill)."""
    side = {"long": "buy", "short": "sell"}.get(str(record.get("direction")))
    price, at = ledger._float(record.get("entry_price")), ledger._moment(record.get("entry_at"))
    if side is None or price is None or at is None:
        return None
    found = []
    for order in orders:
        paid, filled = ledger._float(order.get("filled_avg_price")), ledger._moment(order.get("filled_at"))
        if (str(order.get("symbol") or "").upper() == str(record.get("ticker") or "").upper() and order.get("side") == side
                and order.get("status") == "filled" and paid is not None and _same_moment(filled, at)
                and math.isclose(paid, price, rel_tol=1e-6)):
            found.append(order)
    if len(found) != 1:
        return None
    return {"symbol": record["ticker"], "direction": record["direction"], "qty": found[0].get("filled_qty"),
            "closed_at": record["entry_at"]}


def mismatch(row: dict[str, Any], answer: dict[str, Any]) -> str | None:
    """Why this order is not the one that closed this position; None when everything matches."""
    if str(answer.get("symbol") or "").upper() != str(row.get("symbol") or "").upper():
        return f"symbol {answer.get('symbol')}"
    if answer.get("side") != {"long": "sell", "short": "buy"}.get(str(row.get("direction"))):
        return f"side {answer.get('side')} for a {row.get('direction')}"
    if answer.get("status") != "filled":
        return f"status {answer.get('status')}"
    if ledger._float(answer.get("filled_avg_price")) is None:
        return "price unknown"
    sold, held = ledger._float(answer.get("filled_qty")), ledger._float(row.get("qty"))
    if sold is None or held is None or not math.isclose(sold, held, rel_tol=1e-6):
        return f"quantity {answer.get('filled_qty')} against {row.get('qty')}"
    filled, decided = ledger._moment(answer.get("filled_at")), ledger._moment(row.get("closed_at"))
    if filled is None or decided is None or not 0 <= (filled - decided).total_seconds() <= ledger.LATE_CLOSE_DAYS * 86400:
        return f"time {answer.get('filled_at')} against the decision at {row.get('closed_at')}"
    return None


def _record(conn: sqlite3.Connection, record_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT record_json FROM paper_trade_ledger WHERE record_id=?", (record_id,)).fetchone()
    return json.loads(row[0]) if row else None


def check(conn: sqlite3.Connection, closed_log: Path, orders: dict[str, str],
          order: Callable[[str], dict[str, Any]],
          session_orders: ledger.Orders | None = None) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """One row per record asked for, ``ready`` / ``already_at_fill`` / ``left`` with its reason, and the orders read."""
    ledger._ensure_fill_table(conn)
    ended = {r[0] for r in conn.execute(
        "SELECT exit_order_id FROM paper_exit_fills WHERE status != 'filled' AND filled_avg_price IS NULL")}
    used: dict[str, set[str]] = {}
    for (payload,) in conn.execute("SELECT record_json FROM paper_trade_ledger WHERE kind='trade'"):
        other = json.loads(payload)
        for order_id in other.get("exit_order_ids") or [other.get("exit_order_id")]:
            used.setdefault(str(order_id), set()).add(other["record_id"])
    for record_id, order_id in orders.items():
        used.setdefault(str(order_id), set()).add(record_id)
    rows, answers = [], {}
    sessions: dict[str, list[dict[str, Any]]] = {}

    def entry_orders(day: str) -> list[dict[str, Any]]:
        if day not in sessions:
            sessions[day] = session_orders(date.fromisoformat(day)) if session_orders else []
        return sessions[day]

    for record_id, order_id in orders.items():
        record, closed = _record(conn, record_id) or {}, _closed_row(closed_log, record_id)
        row = {"record_id": record_id, "order_id": order_id, "ticker": record.get("ticker"),
               "direction": record.get("direction"), "before_pct": record.get("result_pct"),
               "before_session": record.get("exit_session"), "after_pct": None, "after_session": None, "price": None,
               "status": "left", "reason": None}
        rows.append(row)
        if record.get("result_basis") == "fill" and record.get("exit_order_id") == order_id:
            row.update(status="already_at_fill", before_pct=record.get("result_at_decision_pct"),
                       after_pct=record["result_pct"], after_session=record.get("exit_session"),
                       price=record.get("exit_price"))
            continue
        never = _never_closed(record)
        if never:
            try:
                closed = _opened_position(record, entry_orders(record["session_date"]))
            except Exception as exc:  # noqa: BLE001 - not readable: the record stays as it is, tried again on a later run
                row["reason"] = f"entry order not readable: {type(exc).__name__}"
                continue
            if closed is None:
                row["reason"] = "its entry order is not found once among the session's orders"
                continue
        elif not record.get("complete") or record.get("result_basis") != "decision" \
                or not record.get("holding_horizon_sessions"):
            row["reason"] = "not a closed held trade measured at the decision, nor a same-day trade left open"
            continue
        if closed is None:
            row["reason"] = "not once in the closed positions"
        elif not never and str(closed["exit_order_id"]) not in ended:
            row["reason"] = "its own closing order is not known to have ended unfilled"
        elif used[str(order_id)] != {record_id}:
            row["reason"] = "the order belongs to another record too"
        else:
            try:
                answers[order_id] = order(order_id)
                row["reason"] = mismatch(closed, answers[order_id])
            except Exception as exc:  # noqa: BLE001 - not readable: the record stays as it is, tried again on a later run
                row["reason"] = f"order not readable: {type(exc).__name__}"
            if row["reason"] is None and never \
                    and str(ledger._ny_date(answers[order_id].get("filled_at"))) <= record["session_date"]:
                row["reason"] = "closed in its own session, not late"
            if row["reason"] is None:
                row.update(status="ready", closing_order=None if never else str(closed["exit_order_id"]),
                           decided_session=record.get("exit_session"))
    return rows, answers


def settle(conn: sqlite3.Connection, rows: list[dict[str, Any]], answers: dict[str, dict[str, Any]]) -> None:
    """The ids go on the records; the ledger reads the orders and measures the results, as for any other close."""
    ready = [r for r in rows if r["status"] == "ready"]
    for row in ready:
        record = _record(conn, row["record_id"])
        record.update({"exit_order_ids": [i for i in (row["closing_order"], row["order_id"]) if i],
                       "exit_order_id": row["order_id"]})
        ledger._rewrite(conn, record)
    ledger.record_exit_fills(conn, NO_LOG, answers.__getitem__,
                             [{"exit_order_id": r["order_id"], "symbol": r["ticker"]} for r in ready])
    ledger.apply_exit_fills(conn, NO_LOG)
    for row in ready:
        record = _record(conn, row["record_id"])
        done = record.get("result_basis") == "fill"
        row.update(status="repaired" if done else "left", reason=None if done else "not settled by the ledger",
                   after_pct=record["result_pct"] if done else None, price=record.get("exit_price"),
                   after_session=record.get("exit_session"))


def run(root: Path, orders: dict[str, str], order: Callable[[str], dict[str, Any]], *, apply: bool = False,
        session_orders: ledger.Orders | None = None) -> dict[str, Any]:
    db, closed_log = root / "data" / "paper_learning.db", root / "data" / "paper_positions_closed.jsonl"
    copy = sqlite3.connect(":memory:")
    with closing(copy):
        with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as source:
            source.backup(copy)
        rows, answers = check(copy, closed_log, orders, order, session_orders)
        backup = None
        if apply and any(r["status"] == "ready" for r in rows):
            backup = db.with_name(f"{db.stem}_before_late_close_repair_{datetime.now():%Y%m%d_%H%M%S}.bak")
            with closing(sqlite3.connect(db)) as conn:
                with closing(sqlite3.connect(backup)) as target:
                    conn.backup(target)
                settle(conn, rows, answers)
        else:
            settle(copy, rows, answers)
    refreshed = []
    if backup:
        import paper_session_report

        for day in sorted({r["decided_session"] for r in rows if r["status"] == "repaired" and r["decided_session"]}):
            if paper_session_report.refresh_closed(root, date.fromisoformat(day)) is not None:
                refreshed.append(day)
    return {"applied": backup is not None, "backup": str(backup) if backup else None, "rows": rows,
            "reports_refreshed": refreshed}


def render(out: dict[str, Any]) -> str:
    def v(value: Any) -> str:
        return "-" if value is None else str(value)

    def mean(rows: list[dict[str, Any]], key: str) -> str:
        values = [r[key] for r in rows if r[key] is not None]
        return f"{sum(values) / len(values):.2f}" if values else "-"

    lines = [f"# Late close repair ({'applied' if out['applied'] else 'nothing written'})", "",
             "| ticker | direction | record | order | price | at decision % | at fill % | session | status |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(out["rows"], key=lambda r: (v(r["before_session"]), v(r["ticker"]))):
        lines.append(f"| {v(r['ticker'])} | {v(r['direction'])} | {r['record_id']} | {r['order_id']} | {v(r['price'])} | "
                     f"{v(r['before_pct'])} | {v(r['after_pct'])} | {v(r['before_session'])} -> {v(r['after_session'])} | "
                     f"{r['status']}{': ' + r['reason'] if r['reason'] else ''} |")
    known = [r for r in out["rows"] if r["status"] in ("repaired", "already_at_fill")]
    lines.append("")
    for name, rows in (("all", known), ("long", [r for r in known if r["direction"] == "long"]),
                       ("short", [r for r in known if r["direction"] == "short"])):
        lines.append(f"- {name} ({len(rows)}): mean {mean(rows, 'before_pct')} -> {mean(rows, 'after_pct')}")
    if out["backup"]:
        lines += ["", f"Backup: {out['backup']}", f"Session reports refreshed: {', '.join(out['reports_refreshed']) or '-'}"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ledger.ROOT)
    parser.add_argument("--orders", type=Path, required=True, help="JSON: record_id -> the order that closed the position")
    parser.add_argument("--apply", action="store_true", help="write (a copy of the database is kept first)")
    args = parser.parse_args(argv)
    from research_workflow_orchestrator import load_env

    load_env(args.root / ".env")  # Alpaca keys, never printed
    key_id, secret = os.getenv("ALPACA_API_KEY_ID", "").strip(), os.getenv("ALPACA_API_SECRET_KEY", "").strip()
    if not key_id or not secret:
        parser.error("the orders cannot be read: no Alpaca keys")
    orders = {str(k): str(v) for k, v in json.loads(args.orders.read_text(encoding="utf-8-sig")).items()}
    out = run(args.root, orders, ledger.alpaca_order(key_id, secret), apply=args.apply,
              session_orders=ledger.alpaca_closed_orders(key_id, secret))
    print(render(out))
    return 1 if any(r["status"] == "left" for r in out["rows"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
