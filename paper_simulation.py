"""What would have happened had we opened this position: our own rules, replayed on the session's 15-minute bars.

Owner's decision 2026-10-16: the counterfactual of a candidate is not the stock's open-to-close move but the trade
we would have made. Replayed with the paper workflow's rules:

* Entry as Miltos confirms it (``alpaca_paper_trader.entry_confirmation``): a long enters when a 15-minute bar of
  the session closes above the previous bar's high with a green body (a short: below the previous low, red body),
  at that bar's close, only for bars starting before 15:00 New York. No confirmation: the position would not have
  been opened, and that is recorded as such (``entered`` false), not as a zero result.
* Exit as the monitors manage it: stop-loss and take-profit at the session's limits (3% / 6% by default) checked
  on each later bar's low and high - a bar touching both counts as the stop (no flattering) - otherwise flat at the
  last bar of the session.
* ``forced_result_pct``: the same trade entered at the close of the first bar regardless of confirmation, to judge
  Miltos's filter.

Bars are read from Alpaca market data (read-only, IEX feed, owner's approval 2026-10-15/16). A symbol without
bars stays unknown.

Owner 2026-12-10 (PRE_RUN_BREAKOUT_CONFIRMATION_REVIEW s.5 C): the entry above checks Miltos's *trigger* only, while
the live Miltos also asks participation, momentum and a price still holding (``entry_confirmation_rules.py``), so
it entered earlier than he does. Its results stay as they were, and every simulation now says so
(``entry_rule = "trigger_only"``). Beside it ``miltos_checks`` replays trigger, participation and momentum with
Miltos's own rules on SIP 15-minute bars of the session and the days before it (the volume average and RSI need
them): when it would have entered, its result, the first triggered bar, and which checks held triggered bars back
(``waited_on``; ``<check>_unknown`` when a check could not be judged, which also waits). The real-time "still
holding" check needs IEX minute bars and is not replayed (``holding_now = "not_replayed"``). The entry is at the
confirming bar's close, as above, so the two differ by the rules only (live, SIP is seen 16 minutes late). No SIP
bars: ``miltos_checks`` is None (unknown), never "not entered".
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time as dtime, timedelta, timezone
import json
from typing import Any, Callable
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
ENTRY_UNTIL = dtime(15, 0)

Bars = Callable[[list[str], date], dict[str, list[dict[str, Any]]]]


def _moment(stamp: Any) -> datetime | None:
    import re

    text = re.sub(r"(\.\d{6})\d+", r"\1", str(stamp or "").strip()).replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text) if text else None
    except ValueError:
        return None
    return None if moment is None else (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc))


def session_bars(bars: list[dict[str, Any]], session: date) -> list[dict[str, Any]]:
    """Regular-session bars of ``session`` (09:30-16:00 New York), in time order, with numeric fields."""
    out = []
    for bar in bars:
        if bar.get("feed") == "sip":  # the SIP bars are for miltos_replay only; the old rule keeps its own bars
            continue
        moment = _moment(bar.get("t"))
        if moment is None:
            continue
        local = moment.astimezone(NEW_YORK)
        if local.date() != session or not (dtime(9, 30) <= local.time() < dtime(16, 0)):
            continue
        try:
            out.append({"t": local, "o": float(bar["o"]), "h": float(bar["h"]), "l": float(bar["l"]), "c": float(bar["c"])})
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out, key=lambda b: b["t"])


def sip_bars(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The regular-session SIP bars of every session given, in time order, with volume (None when missing)."""
    out = []
    for bar in bars:
        moment = _moment(bar.get("t")) if bar.get("feed") == "sip" else None
        if moment is None:
            continue
        local = moment.astimezone(NEW_YORK)
        if not (dtime(9, 30) <= local.time() < dtime(16, 0)):
            continue
        try:
            row = {"t": local, "o": float(bar["o"]), "h": float(bar["h"]), "l": float(bar["l"]), "c": float(bar["c"])}
        except (KeyError, TypeError, ValueError):
            continue
        row["v"] = bar.get("v")
        out.append(row)
    return sorted(out, key=lambda b: b["t"])


def confirmed(previous: dict[str, Any], latest: dict[str, Any], direction: str) -> bool:
    """Miltos's 15-minute trigger (same rule as alpaca_paper_trader.entry_confirmation)."""
    if direction == "short":
        return latest["c"] < previous["l"] and latest["c"] < latest["o"]
    return latest["c"] > previous["h"] and latest["c"] > latest["o"]


def _manage(bars: list[dict[str, Any]], start: int, entry: float, direction: str, stop: float, take: float
            ) -> tuple[float, str, datetime]:
    """Stop / take-profit / end of day from bar ``start + 1`` on; a bar touching both counts as the stop."""
    long = direction != "short"
    stop_price = entry * (1 - stop) if long else entry * (1 + stop)
    take_price = entry * (1 + take) if long else entry * (1 - take)
    for bar in bars[start + 1:]:
        hit_stop = bar["l"] <= stop_price if long else bar["h"] >= stop_price
        hit_take = bar["h"] >= take_price if long else bar["l"] <= take_price
        if hit_stop:
            return stop_price, "stop_loss", bar["t"]
        if hit_take:
            return take_price, "take_profit", bar["t"]
    return bars[-1]["c"], "end_of_day", bars[-1]["t"]


def _result(entry: float, exit_price: float, direction: str) -> float:
    return round((1.0 if direction != "short" else -1.0) * (exit_price / entry - 1) * 100, 3)


def simulate(bars: list[dict[str, Any]], session: date, direction: str, *, stop: float = 0.03,
             take: float = 0.06) -> dict[str, Any] | None:
    """The trade our rules would have made, or None when the session has fewer than two bars (unknown)."""
    day = session_bars(bars, session)
    if len(day) < 2:
        return None
    forced_exit, _, _ = _manage(day, 0, day[0]["c"], direction, stop, take)
    out: dict[str, Any] = {"entered": False, "forced_result_pct": _result(day[0]["c"], forced_exit, direction),
                           "bars": len(day), "entry_rule": "trigger_only",
                           "miltos_checks": miltos_replay(bars, session, direction, stop=stop, take=take)}
    for i in range(1, len(day)):
        if day[i]["t"].time() >= ENTRY_UNTIL:
            break
        if confirmed(day[i - 1], day[i], direction):
            entry = day[i]["c"]
            exit_price, reason, exit_at = _manage(day, i, entry, direction, stop, take)
            out.update({"entered": True, "entry_price": round(entry, 4), "entry_at": day[i]["t"].isoformat(),
                        "exit_price": round(exit_price, 4), "exit_at": exit_at.isoformat(), "exit_reason": reason,
                        "result_pct": _result(entry, exit_price, direction)})
            break
    return out


def miltos_replay(bars: list[dict[str, Any]], session: date, direction: str, *, stop: float, take: float
                  ) -> dict[str, Any] | None:
    """Trigger, participation and momentum replayed with Miltos's rules on SIP bars; None with fewer than two SIP
    bars in the session (unknown)."""
    import entry_confirmation_rules as rules

    history = sip_bars(bars)
    positions = [k for k, bar in enumerate(history) if bar["t"].date() == session]
    if len(positions) < 2:
        return None
    day = [history[k] for k in positions]
    out: dict[str, Any] = {"rule": "trigger + participation + momentum (entry_confirmation_rules, SIP 15Min)",
                           "holding_now": "not_replayed", "entered": False}
    waited: Counter = Counter()
    first_trigger = None
    for j in range(1, len(day)):
        if day[j]["t"].time() >= ENTRY_UNTIL:
            break
        result = rules.evaluate(direction, history[:positions[j] + 1], None, session_bars=day[:j + 1],
                                parse=lambda moment: moment, tz=NEW_YORK)
        checks = result["checks"]
        if checks.get("trigger") is not True:
            continue
        first_trigger = first_trigger or day[j]["t"]
        held = ([k for k in ("participation", "momentum") if checks.get(k) is False]
                + [f"{k}_unknown" for k in ("participation", "momentum") if checks.get(k) is None])
        if held:
            waited.update(held)
            continue
        entry = day[j]["c"]
        exit_price, reason, exit_at = _manage(day, j, entry, direction, stop, take)
        out.update({"entered": True, "entry_price": round(entry, 4), "entry_at": day[j]["t"].isoformat(),
                    "exit_price": round(exit_price, 4), "exit_at": exit_at.isoformat(), "exit_reason": reason,
                    "result_pct": _result(entry, exit_price, direction),
                    "volume_x_average": checks.get("volume_x_average"), "rsi14_15m": checks.get("rsi14_15m")})
        break
    out.update({"first_trigger_at": first_trigger.isoformat() if first_trigger else None, "waited_on": dict(waited)})
    return out


def spy_session(bars: list[dict[str, Any]], session: date) -> float | None:
    day = session_bars(bars, session)
    return None if len(day) < 2 else round((day[-1]["c"] / day[0]["o"] - 1) * 100, 3)


SIP_HISTORY_DAYS = 7  # calendar days before the session: the 20-bar volume average and RSI(14) need the day before
SIP_DELAY_MINUTES = 16  # the free plan serves SIP only older than 15 minutes (the evaluation runs ~10 after the close)


def sip_window(session: date, now: datetime | None = None) -> tuple[str, str] | None:
    """Start and end of the SIP read for ``session``; None when nothing of the session is old enough yet."""
    now = now or datetime.now(timezone.utc)
    start = datetime.combine(session - timedelta(days=SIP_HISTORY_DAYS), dtime(13, 0), tzinfo=timezone.utc)
    end = min(datetime.combine(session, dtime(21, 0), tzinfo=timezone.utc), now - timedelta(minutes=SIP_DELAY_MINUTES))
    if end <= datetime.combine(session, dtime(13, 0), tzinfo=timezone.utc):
        return None
    return start.isoformat().replace("+00:00", "Z"), end.isoformat().replace("+00:00", "Z")


def alpaca_bars(key_id: str, secret: str, timeout: float = 30.0) -> Bars:
    """Read-only market data: the session's 15-minute bars for many symbols (IEX feed, paginated), and beside them
    SIP 15-minute bars of the session and the days before it, tagged ``feed = "sip"``, for ``miltos_replay``. A SIP
    read that fails leaves the replay unknown and never stops the IEX bars."""
    from urllib import parse, request

    def pages(symbols: list[str], query: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for offset in range(0, len(symbols), 100):
            token = None
            while True:
                page = {"symbols": ",".join(symbols[offset:offset + 100]), **query}
                if token:
                    page["page_token"] = token
                req = request.Request(f"https://data.alpaca.markets/v2/stocks/bars?{parse.urlencode(page)}",
                                      headers={"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret,
                                               "Accept": "application/json"})
                with request.urlopen(req, timeout=timeout) as response:
                    payload = json.loads(response.read() or b"{}")
                for symbol, bars in (payload.get("bars") or {}).items():
                    out.setdefault(symbol, []).extend(bars or [])
                token = payload.get("next_page_token")
                if not token:
                    break
        return out

    def fetch(symbols: list[str], session: date) -> dict[str, list[dict[str, Any]]]:
        out = pages(symbols, {"timeframe": "15Min", "feed": "iex", "start": f"{session.isoformat()}T13:00:00Z",
                              "end": f"{session.isoformat()}T21:00:00Z", "limit": 10000, "adjustment": "raw"})
        window = sip_window(session)
        if window is None:
            return out
        try:
            sip = pages(symbols, {"timeframe": "15Min", "feed": "sip", "start": window[0], "end": window[1],
                                  "limit": 10000, "adjustment": "raw"})
        except Exception as exc:  # noqa: BLE001 - no SIP bars: the replay stays unknown, the IEX bars stand
            print(f"[SIM] SIP bars for {session} could not be read: {type(exc).__name__}", flush=True)
            return out
        for symbol, bars in sip.items():
            out.setdefault(symbol, []).extend({**bar, "feed": "sip"} for bar in bars)
        return out
    return fetch
