"""A stand-in for the Alpaca paper account and its market data, only for rehearsals (rehearsal/run.py).

It answers the requests the afternoon session sends, on 127.0.0.1, with made-up prices that move by the clock it is
given. Nothing here knows an Alpaca address or key. Every request is kept, so a rehearsal can be judged afterwards."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import threading
from typing import Any, Callable
from urllib.parse import parse_qsl, unquote, urlsplit
import uuid

import trading_clock

OPEN_STATES = {"accepted", "new"}
DRIFT_PER_MINUTE = 0.0001  # a trending stock moves 1% in 100 minutes, the same way all day


class BrokerError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class Broker:
    """``prices``: last close by symbol. ``trends``: +1 rises all day, -1 falls, absent wobbles. ``positions``: shares
    held at the start (negative: short). ``drops``: symbol -> (New York time, share of the price lost from then on)."""

    def __init__(self, now: Callable[[], datetime], prices: dict[str, float], *, trends: dict[str, int] | None = None,
                 positions: dict[str, float] | None = None, drops: dict[str, tuple[str, float]] | None = None,
                 fail: Callable[[str, str], int | None] | None = None) -> None:
        self.now = now
        self.prices = {"SPY": 600.0, **prices}
        self.trends, self.drops, self.fail = trends or {}, drops or {}, fail
        self.positions = {s: {"qty": q, "entry": self.prices[s]} for s, q in (positions or {}).items()}
        self.orders: dict[str, dict[str, Any]] = {}
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.RLock()

    # ---------------------------------------------------------------- market

    def eastern(self, moment: datetime | None = None) -> datetime:
        return (moment or self.now()).astimezone(trading_clock.EASTERN)

    def is_open(self, moment: datetime | None = None) -> bool:
        at = self.eastern(moment)
        hours = trading_clock.session(at.date())
        return hours is not None and hours[0] <= at < hours[1]

    def price(self, symbol: str, moment: datetime | None = None) -> float:
        at, base = self.eastern(moment), self.prices[symbol]
        if at.date() < self.eastern().date():  # an earlier day: a quiet wobble around the last close
            return round(base * (1 + 0.002 * math.sin(at.timestamp() / 1800)), 4)
        minutes = min(390.0, max(0.0, (at - at.replace(hour=9, minute=30, second=0, microsecond=0)).total_seconds() / 60))
        trend = self.trends.get(symbol, 0)
        value = base * (1 + trend * DRIFT_PER_MINUTE * minutes if trend else 1 + 0.002 * math.sin(minutes / 20))
        when, share = self.drops.get(symbol, ("99", 0.0))
        return round(value * (1 - share if at.strftime("%H:%M") >= when else 1), 4)

    def bars(self, symbol: str, query: dict[str, str]) -> list[dict[str, Any]]:
        start, end = (datetime.fromisoformat(query[k].replace("Z", "+00:00")) if "T" in query.get(k, "") else None
                      for k in ("start", "end"))
        if query.get("timeframe") == "1Day":
            day, out = datetime.fromisoformat(query["start"][:10]).date(), []
            while day <= self.eastern().date():
                hours = trading_clock.session(day)
                if hours is not None and hours[0] <= self.eastern():
                    last = self.price(symbol, min(hours[1].to_pydatetime(), self.eastern()))
                    out.append({"t": f"{day}T05:00:00Z", "o": last, "h": last, "l": last, "c": last, "v": 1e6})
                day += timedelta(days=1)
            return out
        step = timedelta(minutes=int(query["timeframe"].removesuffix("Min")))
        now = self.eastern()
        start, end = start or now - timedelta(days=1), min(end or now, now)
        out, day = [], start.astimezone(trading_clock.EASTERN).date()
        while day <= self.eastern(end).date():
            hours = trading_clock.session(day)
            moment = None if hours is None else hours[0].to_pydatetime()
            while moment is not None and moment < hours[1] and moment <= end:
                if moment >= start:
                    o, c = self.price(symbol, moment), self.price(symbol, moment + step)
                    out.append({"t": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "o": o, "c": c,
                                "h": max(o, c), "l": min(o, c),
                                "v": (3000 if day == now.date() else 1000) * step.total_seconds() / 900})
                moment += step
            day += timedelta(days=1)
        return out

    # ---------------------------------------------------------------- account

    def settle(self) -> None:
        """Fill what is waiting, once the market is open (an order from before the open fills at it)."""
        if not self.is_open():
            return
        for order in self.orders.values():
            if order["status"] not in OPEN_STATES:
                continue
            symbol, price = order["symbol"], self.price(order["symbol"])
            qty = float(order["qty"]) if order["qty"] is not None else round(float(order["notional"]) / price, 9)
            signed = qty if order["side"] == "buy" else -qty
            held = self.positions.get(symbol, {"qty": 0.0, "entry": price})
            total = held["qty"] + signed
            if abs(total) < 1e-9:
                self.positions.pop(symbol, None)
            else:
                self.positions[symbol] = {"qty": total, "entry": price if held["qty"] == 0 else held["entry"]}
            stamp = self.stamp()
            order.update(status="filled", filled_qty=str(qty), filled_avg_price=str(price), filled_at=stamp,
                         updated_at=stamp)

    def stamp(self) -> str:
        return self.now().astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    def order(self, symbol: str, side: str, *, qty: str | None = None, notional: str | None = None,
              client: str | None = None) -> dict[str, Any]:
        if symbol not in self.prices:
            raise BrokerError(422, f"asset {symbol} not found")
        stamp, number = self.stamp(), str(uuid.uuid4())
        self.orders[number] = {
            "id": number, "client_order_id": client or number, "symbol": symbol, "side": side, "type": "market",
            "time_in_force": "day", "status": "new" if self.is_open() else "accepted", "qty": qty, "notional": notional,
            "filled_qty": "0", "filled_avg_price": None, "created_at": stamp, "submitted_at": stamp, "updated_at": stamp,
            "filled_at": None, "canceled_at": None, "expired_at": None, "failed_at": None}
        return dict(self.orders[number])

    def position(self, symbol: str) -> dict[str, Any]:
        held, price = self.positions[symbol], self.price(symbol)
        qty, entry = held["qty"], held["entry"]
        gain = (price / entry - 1) * (1 if qty > 0 else -1)
        return {"symbol": symbol, "side": "long" if qty > 0 else "short", "qty": str(qty),
                "avg_entry_price": str(entry), "current_price": str(price), "market_value": str(round(qty * price, 2)),
                "cost_basis": str(round(qty * entry, 2)), "unrealized_pl": str(round(gain * abs(qty) * entry, 2)),
                "unrealized_plpc": str(round(gain, 6))}

    # ---------------------------------------------------------------- requests

    def handle(self, method: str, path: str, query: dict[str, str], body: dict[str, Any] | None) -> Any:
        with self.lock:
            self.requests.append({"at": self.eastern().isoformat(timespec="seconds"), "method": method, "path": path,
                                  "query": query, "body": body})
            code = self.fail(method, path) if self.fail else None
            if code:
                raise BrokerError(code, "a failure planned by the rehearsal")
            self.settle()
            parts = [unquote(p) for p in path.strip("/").split("/")][1:]
            answer = getattr(self, f"_{method.lower()}", lambda *_: None)(parts, query, body)
            if answer is None:
                raise BrokerError(404, f"the fake broker does not know {method} {path}")
            return answer

    def _get(self, parts: list[str], query: dict[str, str], _body: Any) -> Any:
        if parts == ["account"]:
            worth = sum(p["qty"] * self.price(s) for s, p in self.positions.items())
            return {"id": "rehearsal-account", "status": "ACTIVE", "cash": "100000", "buying_power": "200000",
                    "portfolio_value": str(round(100000 + worth, 2)), "pattern_day_trader": False}
        if parts == ["clock"]:
            return {"timestamp": self.stamp(), "is_open": self.is_open(), "next_open": None, "next_close": None}
        if parts == ["positions"]:
            return [self.position(s) for s in sorted(self.positions)]
        if parts[0] == "positions":
            if parts[1] not in self.positions:
                raise BrokerError(404, "position does not exist")
            return self.position(parts[1])
        if parts == ["orders"]:
            wanted = query.get("status", "open")
            return [dict(o) for o in self.orders.values()
                    if wanted == "all" or (o["status"] in OPEN_STATES) == (wanted == "open")]
        if parts[0] == "orders":
            if parts[1] not in self.orders:
                raise BrokerError(404, "order not found")
            return dict(self.orders[parts[1]])
        if parts[0] == "assets":
            known = [{"id": s, "symbol": s, "status": "active", "tradable": True, "fractionable": True, "shortable": True,
                      "easy_to_borrow": True, "marginable": True, "exchange": "NASDAQ", "class": "us_equity"}
                     for s in sorted(self.prices)]
            return known if len(parts) == 1 else next((a for a in known if a["symbol"] == parts[1]), None)
        if parts == ["stocks", "snapshots"]:
            trade = {"t": self.stamp()}
            return {s: {"latestTrade": {**trade, "p": self.price(s)}, "minuteBar": {**trade, "c": self.price(s)}}
                    for s in query["symbols"].split(",") if s in self.prices}
        if parts == ["stocks", "bars"]:
            return {"bars": {s: self.bars(s, query) for s in query["symbols"].split(",") if s in self.prices}}
        if parts[0] == "stocks" and parts[1] in self.prices:
            if parts[2:] == ["trades", "latest"]:
                return {"symbol": parts[1], "trade": {"t": self.stamp(), "p": self.price(parts[1])}}
            if parts[2:] == ["bars"]:
                return {"symbol": parts[1], "bars": self.bars(parts[1], query), "next_page_token": None}
        return None

    def _post(self, parts: list[str], _query: dict[str, str], body: dict[str, Any] | None) -> Any:
        if parts != ["orders"] or body is None:
            return None
        return self.order(body["symbol"], body["side"], qty=body.get("qty"), notional=body.get("notional"),
                          client=body.get("client_order_id"))

    def _delete(self, parts: list[str], query: dict[str, str], _body: Any) -> Any:
        if parts[0] == "orders" and len(parts) == 2:
            order = self.orders.get(parts[1])
            if order is None or order["status"] not in OPEN_STATES:
                raise BrokerError(422, "order is not cancelable")
            order.update(status="canceled", canceled_at=self.stamp(), updated_at=self.stamp())
            return {}
        if parts[0] != "positions" or len(parts) != 2:
            return None
        symbol = parts[1]
        if symbol not in self.positions:
            raise BrokerError(404, "position does not exist")
        held = self.positions[symbol]["qty"]
        side = "sell" if held > 0 else "buy"
        if any(o["symbol"] == symbol and o["side"] == side and o["status"] in OPEN_STATES for o in self.orders.values()):
            raise BrokerError(403, json.dumps({"code": 40310000, "held_for_orders": str(abs(held)),
                                               "message": "insufficient qty available for order"}))
        return self.order(symbol, side, qty=query.get("qty") or str(abs(held)))


def serve(broker: Broker) -> ThreadingHTTPServer:
    """``broker`` on a free port of 127.0.0.1, in a thread of this process. ``.shutdown()`` ends it."""

    class Handler(BaseHTTPRequestHandler):
        def answer(self) -> None:
            url = urlsplit(self.path)
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            try:
                code, payload = 200, broker.handle(self.command, url.path, dict(parse_qsl(url.query)),
                                                   json.loads(raw) if raw else None)
            except BrokerError as exc:
                code, payload = exc.code, {"message": str(exc)} if exc.code != 403 else json.loads(str(exc))
            except Exception as exc:  # noqa: BLE001 - a fault of the stand-in must be seen, not hang the session
                broker.requests[-1]["fault"] = f"{type(exc).__name__}: {exc}"
                code, payload = 500, {"message": f"fake broker fault: {type(exc).__name__}: {exc}"}
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_DELETE = do_PATCH = do_PUT = answer

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
