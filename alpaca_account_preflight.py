from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
from typing import Any
from urllib import parse as urlparse

from alpaca_paper_exit_manager import alpaca_request, load_dotenv, now_athens
from alpaca_paper_trader import current_session_label


CANCELABLE_ORDER_STATUSES = {
    "new",
    "accepted",
    "pending_new",
    "partially_filled",
    "done_for_day",
}


# a close refused because the qty is still held by an order being cancelled (Alpaca cancels asynchronously) is
# tried once more after this wait (code review 2026-12-12)
HELD_RETRY_SECONDS = 3.0
# before closing a position whose order was just cancelled, its cancel is followed up to this long (1 s steps)
CANCEL_WAIT_SECONDS = 10
FINAL_ORDER_STATUSES = {"canceled", "filled", "expired", "rejected"}


def _qty(value: Any) -> float | None:
    try:
        number = abs(float(value))
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # NaN is unknown


def queued_close_symbols(snapshot: dict[str, Any], keep: set[str] | frozenset[str] = frozenset()) -> dict[str, dict[str, Any]]:
    """Symbol -> the open order that already closes the whole position (a market sell for a long, a market buy for a short, its
    qty at least the position's). Since 2026-12-12 the day monitor leaves closes that did not fill at the close for
    the next open; cancelling them and closing again raced Alpaca's asynchronous cancel. An unknown qty is not a
    full close: such orders are cancelled and the position closed as before."""
    held: dict[str, dict[str, Any]] = {}
    for position in snapshot.get("positions", []):
        symbol = str(position.get("symbol") or "").upper().strip()
        if symbol and symbol not in keep:
            held[symbol] = position
    queued: dict[str, dict[str, Any]] = {}
    for order in snapshot.get("open_orders", []):
        symbol = str(order.get("symbol") or "").upper().strip()
        position = held.get(symbol)
        if position is None or symbol in queued:
            continue
        if str(order.get("status") or "").lower().strip() not in CANCELABLE_ORDER_STATUSES:
            continue
        closing_side = "buy" if str(position.get("side") or "").lower().strip() == "short" else "sell"
        if str(order.get("side") or "").lower().strip() != closing_side:
            continue
        # only a market order fills at the open (the day monitor's close); a limit, stop or unknown type is
        # cancelled and the position closed as before (code review 2026-12-12)
        if str(order.get("type") or "").lower().strip() != "market":
            continue
        order_qty, position_qty = _qty(order.get("qty")), _qty(position.get("qty"))
        if order_qty is None or position_qty is None or order_qty < position_qty:
            continue
        queued[symbol] = order
    return queued


def qty_held_by_other_order(error: Exception) -> bool:
    text = str(error)
    return "40310000" in text and "held_for_orders" in text


def compact_position(position: dict[str, Any]) -> dict[str, Any]:
    return {
        "symbol": position.get("symbol"),
        "side": position.get("side"),
        "qty": position.get("qty"),
        "market_value": position.get("market_value"),
        "cost_basis": position.get("cost_basis"),
        "avg_entry_price": position.get("avg_entry_price"),
        "current_price": position.get("current_price"),
        "unrealized_pl": position.get("unrealized_pl"),
        "unrealized_plpc": position.get("unrealized_plpc"),
    }


def compact_order(order: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": order.get("id"),
        "client_order_id": order.get("client_order_id"),
        "symbol": order.get("symbol"),
        "side": order.get("side"),
        "type": order.get("type"),
        "status": order.get("status"),
        "qty": order.get("qty"),
        "filled_qty": order.get("filled_qty"),
        "submitted_at": order.get("submitted_at"),
        "updated_at": order.get("updated_at"),
    }


def fetch_snapshot() -> dict[str, Any]:
    account = alpaca_request("GET", "/v2/account")
    positions = alpaca_request("GET", "/v2/positions")
    open_orders = alpaca_request("GET", "/v2/orders?status=open&limit=100&direction=desc")
    if not isinstance(positions, list):
        positions = []
    if not isinstance(open_orders, list):
        open_orders = []
    return {
        "account": {
            "account_id": account.get("id"),
            "status": account.get("status"),
            "buying_power": account.get("buying_power"),
            "cash": account.get("cash"),
            "portfolio_value": account.get("portfolio_value"),
            "pattern_day_trader": account.get("pattern_day_trader"),
        },
        "positions": [compact_position(item) for item in positions if isinstance(item, dict)],
        "open_orders": [compact_order(item) for item in open_orders if isinstance(item, dict)],
    }


def cancel_order(order_id: str) -> dict[str, Any]:
    return alpaca_request("DELETE", f"/v2/orders/{urlparse.quote(order_id)}")


def fetch_order(order_id: str) -> dict[str, Any]:
    return alpaca_request("GET", f"/v2/orders/{urlparse.quote(order_id)}")


def wait_for_final(order_id: str) -> str | None:
    """The order's status once final (canceled, filled, expired, rejected), or the last one seen after
    CANCEL_WAIT_SECONDS; None when it could not be read."""
    last: str | None = None
    waited = 0
    while True:
        try:
            last = str((fetch_order(order_id) or {}).get("status") or "").lower().strip() or None
        except Exception:
            return last
        if last in FINAL_ORDER_STATUSES or waited >= CANCEL_WAIT_SECONDS:
            return last
        time.sleep(1)
        waited += 1


def close_position(symbol: str) -> dict[str, Any]:
    return alpaca_request("DELETE", f"/v2/positions/{urlparse.quote(symbol)}")


def flatten_snapshot(snapshot: dict[str, Any], dry_run: bool, keep: set[str] | frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """Cancel open orders and close positions, except the symbols in ``keep`` (registered multi-day positions,
    positions_registry.py): those stay open for their own monitor."""
    actions: list[dict[str, Any]] = []
    queued = queued_close_symbols(snapshot, keep)
    for symbol, order in sorted(queued.items()):
        actions.append({"type": "close_already_queued", "symbol": symbol, "order_id": order.get("id"),
                        "side": order.get("side"), "qty": order.get("qty"), "status_before": order.get("status"),
                        "submit_mode": "dry_run" if dry_run else "submitted", "status_after": "queued_for_open"})
    queued_ids = {str(order.get("id") or "") for order in queued.values()}
    to_close = {str(p.get("symbol") or "").upper().strip() for p in snapshot.get("positions", [])} - set(keep) - set(queued)
    cancelled: dict[str, list[dict[str, Any]]] = {}  # symbol -> its cancel actions, for positions about to be closed
    for order in snapshot.get("open_orders", []):
        order_id = str(order.get("id") or "").strip()
        status = str(order.get("status") or "").lower().strip()
        if not order_id or status not in CANCELABLE_ORDER_STATUSES or order_id in queued_ids:
            continue
        if str(order.get("symbol") or "").upper().strip() in keep:
            continue
        action = {
            "type": "cancel_order",
            "symbol": order.get("symbol"),
            "order_id": order_id,
            "status_before": status,
            "submit_mode": "dry_run" if dry_run else "submitted",
        }
        if not dry_run:
            try:
                cancel_order(order_id)
                action["status_after"] = "cancel_requested"
                symbol = str(order.get("symbol") or "").upper().strip()
                if symbol in to_close:
                    cancelled.setdefault(symbol, []).append(action)
            except Exception as exc:
                action["status_after"] = "cancel_failed"
                action["error"] = str(exc)
        actions.append(action)

    for position in snapshot.get("positions", []):
        symbol = str(position.get("symbol") or "").upper().strip()
        if not symbol or symbol in keep or symbol in queued:
            continue
        action = {
            "type": "close_position",
            "symbol": symbol,
            "side": position.get("side"),
            "qty": position.get("qty"),
            "unrealized_pl": position.get("unrealized_pl"),
            "unrealized_plpc": position.get("unrealized_plpc"),
            "submit_mode": "dry_run" if dry_run else "submitted",
        }
        if not dry_run:
            # Alpaca cancels asynchronously: closing before the cancel is final is refused (403 40310000)
            for cancel_action in cancelled.get(symbol, []):
                cancel_action["status_final"] = wait_for_final(str(cancel_action.get("order_id")))
            for attempt in range(2):
                try:
                    response = close_position(symbol)
                    action["status_after"] = str(response.get("status") or "close_requested")
                    action["response"] = compact_order(response) if isinstance(response, dict) else response
                    action.pop("error", None)
                    break
                except Exception as exc:
                    if "HTTP 404" in str(exc) and symbol in cancelled:
                        # the order filled before its cancel and closed the position: not a failure
                        action["status_after"] = "closed_by_pending_order"
                        action.pop("error", None)
                        break
                    action["status_after"] = "close_failed"
                    action["error"] = str(exc)
                    if attempt or not qty_held_by_other_order(exc):
                        break
                    action["retried"] = True  # the qty is still held by an order whose cancel is under way
                    time.sleep(HELD_RETRY_SECONDS)
        actions.append(action)
    return actions


def render_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "# Alpaca Account Preflight",
        "",
        f"- Run timestamp: {payload.get('run_timestamp')}",
        f"- Session: {payload.get('session')}",
        f"- Mode: {payload.get('mode')}",
        f"- Positions before: {payload.get('positions_before_count')}",
        f"- Open orders before: {payload.get('open_orders_before_count')}",
        f"- Actions: {payload.get('actions_count')}",
        f"- Kept (registered multi-day): {', '.join(payload.get('kept_registered') or []) or 'none'}",
        f"- Block trader run: {payload.get('block_trader_run')}",
        "",
        "## Account",
        "",
    ]
    if payload.get("registry_error"):
        lines.insert(2, f"**REGISTRY OF HELD POSITIONS NOT READ: {payload['registry_error']}. No position was closed and no "
                        "new order is sent until data/paper_positions.json is repaired.**\n")
    account = payload.get("snapshot_before", {}).get("account", {})
    lines.extend(
        [
            f"- Status: {account.get('status')}",
            f"- Buying power: {account.get('buying_power')}",
            f"- Cash: {account.get('cash')}",
            f"- Portfolio value: {account.get('portfolio_value')}",
            "",
            "## Existing Positions",
            "",
        ]
    )
    positions = payload.get("snapshot_before", {}).get("positions", [])
    if positions:
        for item in positions:
            lines.append(
                f"- {item.get('symbol')} | side={item.get('side')} | qty={item.get('qty')} | "
                f"value={item.get('market_value')} | pl={item.get('unrealized_pl')} | plpc={item.get('unrealized_plpc')}"
            )
    else:
        lines.append("- None.")
    lines.extend(["", "## Open Orders", ""])
    orders = payload.get("snapshot_before", {}).get("open_orders", [])
    if orders:
        for item in orders:
            lines.append(
                f"- {item.get('symbol')} | side={item.get('side')} | status={item.get('status')} | "
                f"qty={item.get('qty')} | id={item.get('id')}"
            )
    else:
        lines.append("- None.")
    lines.extend(["", "## Actions", ""])
    actions = payload.get("actions", [])
    if actions:
        for item in actions:
            lines.append(
                f"- {item.get('type')} | symbol={item.get('symbol')} | mode={item.get('submit_mode')} | "
                f"status={item.get('status_after', 'preview')}"
            )
            if item.get("error"):
                lines.append(f"  error: {item.get('error')}")
    else:
        lines.append("- No actions.")
    lines.append("")
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    load_dotenv(Path(".env"))
    snapshot_before = fetch_snapshot()
    positions_before_count = len(snapshot_before.get("positions", []))
    open_orders_before_count = len(snapshot_before.get("open_orders", []))
    has_existing_exposure = positions_before_count > 0 or open_orders_before_count > 0

    keep: set[str] = set()
    registry_error = None
    if args.keep_registered:
        import positions_registry

        try:
            keep = set(positions_registry.read(Path(args.keep_registered)))
        except positions_registry.RegistryUnreadable as exc:
            # owner 2026-12-16: which positions are held is unknown, so none is a leftover - nothing is closed
            registry_error = str(exc)
    held = {str(item.get("symbol") or "").upper() for item in snapshot_before.get("positions", [])}
    kept = sorted(keep & held)

    mode = "report_only"
    actions: list[dict[str, Any]] = []
    if registry_error:
        mode = "registry_unreadable"
    elif args.auto_flatten:
        mode = "auto_flatten_dry_run" if args.dry_run else "auto_flatten_submit"
        if args.keep_registered:
            mode += "_keep_registered"
        actions = flatten_snapshot(snapshot_before, dry_run=args.dry_run, keep=set(kept))
    elif args.block_on_existing:
        mode = "block_on_existing"

    action_failures = [item for item in actions if str(item.get("status_after") or "").endswith("_failed")]
    block_trader_run = bool(args.block_on_existing and has_existing_exposure and not args.auto_flatten)
    if registry_error or (args.auto_flatten and action_failures):
        block_trader_run = True

    payload = {
        "run_timestamp": now_athens().isoformat(),
        "session": current_session_label(),
        "mode": mode,
        "positions_before_count": positions_before_count,
        "open_orders_before_count": open_orders_before_count,
        "has_existing_exposure": has_existing_exposure,
        "registry_error": registry_error,
        "kept_registered": kept,
        "kept_positions": [item for item in snapshot_before.get("positions", [])
                           if str(item.get("symbol") or "").upper() in kept],
        "actions_count": len(actions),
        "action_failures_count": len(action_failures),
        "block_trader_run": block_trader_run,
        "snapshot_before": snapshot_before,
        "actions": actions,
    }

    out_prefix = Path(args.out_prefix)
    out_json = Path(f"{out_prefix}_latest.json")
    out_md = Path(f"{out_prefix}_latest.md")
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    out_md.write_text(render_markdown(payload), encoding="utf-8")
    print(f"[OUTPUT] JSON: {out_json}")
    print(f"[OUTPUT] MD: {out_md}")
    if registry_error:
        print(f"[PREFLIGHT] nothing closed: {registry_error}")
    if block_trader_run:
        print("[PREFLIGHT] blocking trader run")
        return 2
    print("[PREFLIGHT] ok")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Preflight Alpaca paper account before autonomous trader runs.")
    parser.add_argument("--out-prefix", default="output/alpaca_preflight", help="Output prefix for preflight reports.")
    parser.add_argument("--report-only", action="store_true", help="Only report current positions/open orders without blocking or flattening.")
    parser.add_argument("--block-on-existing", action="store_true", help="Return non-zero if existing positions/open orders are present.")
    parser.add_argument("--auto-flatten", action="store_true", help="Cancel open orders and close all existing paper positions before trading.")
    parser.add_argument("--dry-run", action="store_true", help="Preview auto-flatten actions without submitting them.")
    parser.add_argument("--keep-registered", help="With --auto-flatten: keep the positions in this multi-day registry "
                        "(data/paper_positions.json) and close only the leftovers.")
    return parser


def main() -> int:
    parser = build_parser()
    return run(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
