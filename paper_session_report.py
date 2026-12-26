"""After-close report of the afternoon paper session: what the pre-open check, Koulis, the traders, Miltos and the
position monitors did today. Reads only the ecosystem's own output files (no broker call); a file that was not
written today is reported as missing, never as zero activity. SPY's session move comes from yfinance and stays
unknown if it cannot be read.

T7 (owner 2026-10-26): the report shows the whole day, not the last cycle - every entry with its strategy, tier,
time and who placed it (trader at the start or Miltos later), what kept the waiting entries out (trigger,
volume, momentum, price now), results per strategy and tier, the positions held on their agent's horizon (result,
sessions held, stop, expiry), and Koulis as a summary instead of one line per approval.

T8 choice C1 (owner 2026-10-27): the intraday lab found support_bounce long's edge strongest from the open, so the
report measures what Miltos's wait cost - the price at 09:35 New York (when the traders send their orders) against
the fill of every Miltos entry, and the 09:35-to-close move of the entries that waited all day without entering.
Report only: it changes no entry rule. Prices come from yfinance 1-minute bars; a missing price stays unknown.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable
from zoneinfo import ZoneInfo

from monitor_core import yahoo_symbol

ROOT = Path(__file__).resolve().parent
AGENTS = ("yankos", "periklis")
NEW_YORK = ZoneInfo("America/New_York")
CHECKS = ("market_mood", "trigger", "participation", "momentum", "holding_now")
CHECK_GR = {"market_mood": "η αγορά κόντρα", "trigger": "χωρίς σπάσιμο", "participation": "χαμηλός όγκος",
            "momentum": "λάθος ορμή", "holding_now": "η τιμή γύρισε"}
TIER_GR = {"horizon": "με διάρκεια agent", "same_day_measured": "ίδιας μέρας, μετριέται", "shadow_only": "μόνο καταγραφή"}


def _load(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def exit_fills(root: Path) -> dict[str, float | None]:
    """What each closing order really got, as the ledger read it from the broker (paper_exit_fills, read-only here):
    order id -> average fill price, None for an order that ended without a fill. No table yet: nothing known."""
    path = root / "data" / "paper_learning.db"
    if not path.is_file():
        return {}
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            return {str(r[0]): r[1] for r in conn.execute("SELECT exit_order_id, filled_avg_price FROM paper_exit_fills")}
        finally:
            conn.close()
    except sqlite3.Error:
        return {}


def ledger_exits(root: Path, session: date) -> dict[Any, dict[str, Any]]:
    """Closing order, or (agent, ticker) for the session's own trades -> the trade as the ledger has it at its fill: the
    close may have filled at the next open, by an order this report's row does not carry (2026-12-11), or may have
    been rejected and sent again the next day (2026-12-03)."""
    path = root / "data" / "paper_learning.db"
    if not path.is_file():
        return {}
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            records = [json.loads(r[0]) for r in conn.execute(
                "SELECT record_json FROM paper_trade_ledger WHERE kind='trade'")]
        finally:
            conn.close()
    except (sqlite3.Error, ValueError):
        return {}
    records = [r for r in records if r.get("result_basis") == "fill" and r.get("exit_order_id") and r.get("exit_price")]
    return {**{str(i): r for r in records for i in r.get("exit_order_ids") or []},
            **{(str(r.get("agent")), str(r.get("ticker"))): r for r in records
               if r.get("session_date") == session.isoformat()}}


def _registry_entries(root: Path) -> dict[str, float]:
    """Entry price of each position held over several sessions and closed, by its closing order."""
    found: dict[str, float] = {}
    try:
        lines = (root / "data" / "paper_positions_closed.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return found
    for line in lines:
        try:
            row = json.loads(line)
            if row.get("exit_order_id") and row.get("entry_price"):
                found[str(row["exit_order_id"])] = float(row["entry_price"])
        except (ValueError, TypeError):
            continue
    return found


def apply_fills(closes: list[dict[str, Any]], fills: dict[str, float | None], spy_move: float | None) -> None:
    """Owner 2026-11-13: a closed position is measured at the price its closing order really got, not at the price
    the monitor saw when it decided. Where the fill or the entry price is not known (yet), the result at the decision
    stays and the row says so (``result_basis``); it is never passed off as the real one."""
    for c in closes:
        decision = c.get("result_at_decision_pct")
        fill = fills.get(str(c.get("exit_order_id") or ""))
        entry = c.get("entry_price")
        if fill and entry and c.get("direction") in ("long", "short"):
            sign = 1.0 if c["direction"] == "long" else -1.0
            c["exit_price"], c["result_pct"], c["result_basis"] = fill, round(sign * (fill / entry - 1) * 100, 2), "fill"
        else:
            c["exit_price"], c["result_pct"] = None, decision
            c["result_basis"] = None if decision is None else "decision"
        pct = c["result_pct"]
        c["approx_excess_vs_spy_pct"] = None if pct is None or spy_move is None else round(
            pct - spy_move if c.get("direction") == "long" else pct + spy_move, 2)


def summarise(closes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    known = [c["result_pct"] for c in closes if c["result_pct"] is not None]
    groups: dict[tuple, list[float]] = defaultdict(list)
    for c in closes:
        if c["result_pct"] is not None:
            groups[(c["agent"], c["playbook"], c["direction"], c["tier"])].append(c["result_pct"])
    per_strategy = [{"agent": a, "playbook": p, "direction": d, "tier": t, "closed": len(v), "average_pct": _mean(v),
                     "winners": sum(1 for x in v if x > 0)} for (a, p, d, t), v in sorted(groups.items(),
                                                                                         key=lambda kv: -len(kv[1]))]
    day = {"positions": len(closes), "with_result": len(known), "average_result_pct": _mean(known),
           "winners": sum(1 for x in known if x > 0), "losers": sum(1 for x in known if x < 0),
           "at_fill": sum(1 for c in closes if c.get("result_basis") == "fill"),
           "at_decision": sum(1 for c in closes if c.get("result_basis") == "decision")}
    return per_strategy, day


def refresh_closed(root: Path, today: date) -> dict[str, Any] | None:
    """The day's report again with the fills read since it was written (the ledger reads them a minute later).
    Only the closed positions and what is summed from them change; nothing is fetched."""
    folder = root / "output" / "paper_session"
    report = _load(folder / f"session_report_{today:%Y%m%d}.json")
    if not report or not isinstance(report.get("closed_positions"), list):
        return None
    closes, exits = report["closed_positions"], ledger_exits(root, today)
    if any("result_at_decision_pct" not in c for c in closes):
        return None  # written before the rule: its rows do not carry what the correction needs
    fills = exit_fills(root)
    for c in closes:
        own = c.get("exit_order_id")
        known = exits.get(str(own)) if own else exits.get((str(c.get("agent")), str(c.get("ticker"))))
        if known and not fills.get(str(own or "")):
            c["exit_order_id"] = known["exit_order_id"]
            fills[str(known["exit_order_id"])] = known["exit_price"]
    apply_fills(closes, fills, report.get("spy_open_to_close_pct"))
    report["per_strategy"], report["day_result"] = summarise(closes)
    text = render(report)
    names = [f"session_report_{today:%Y%m%d}"]
    if (_load(folder / "session_report_latest.json") or {}).get("session_date") in (None, report.get("session_date")):
        names.append("session_report_latest")  # an earlier day's report never replaces a later one
    for name in names:
        (folder / f"{name}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (folder / f"{name}.md").write_text(text, encoding="utf-8")
    return report["day_result"]


def session_today(now: datetime | None = None) -> date:
    """The New York date: the report runs after the close (16:10 New York, 23:10 Athens) and may retry past
    midnight Athens, when the Athens date is already the next day."""
    return (now or datetime.now(NEW_YORK)).astimezone(NEW_YORK).date()


def _today(payload: dict[str, Any] | None, today: date, *keys: str) -> dict[str, Any] | None:
    """The payload only if one of its timestamps falls on ``today``, the New York session date (a stamp without a
    zone is this computer's local time). Code review 2026-11-20: the Athens date moved a report written after
    00:00 Athens (17:00 New York) to the next day and dropped the session's own files."""
    if payload is None:
        return None
    for key in keys:
        text = str(payload.get(key) or "")
        if not text:
            continue
        try:
            stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            continue
        if (stamp if stamp.tzinfo else stamp.astimezone()).astimezone(NEW_YORK).date() == today:
            return payload
    return None


def _ny_time(stamp: Any) -> str | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone(NEW_YORK).strftime("%H:%M")
    except (TypeError, ValueError):
        return None


def spy_session_move(today: date) -> float | None:
    """SPY open-to-close of today in %, or None when it cannot be read."""
    try:
        import yfinance as yf

        bars = yf.Ticker("SPY").history(start=today.isoformat(), interval="1d", auto_adjust=False)
        bar = bars[bars.index.date == today]
        if bar.empty:
            return None
        return round((float(bar["Close"].iloc[0]) / float(bar["Open"].iloc[0]) - 1) * 100, 2)
    except Exception:  # noqa: BLE001 - unknown, not zero
        return None


def session_prices(tickers: list[str], today: date) -> dict[str, dict[str, float]]:
    """{ticker: {"at_0935": open of the 09:35 New York minute, "close": last regular close}} from yfinance 1-minute
    bars; a ticker without both prices is left out (unknown, not zero)."""
    out: dict[str, dict[str, float]] = {}
    if not tickers:
        return out
    names = {yahoo_symbol(t): t for t in set(tickers)}  # Yahoo writes share classes with a dash (BRK-B)
    try:
        import yfinance as yf

        frame = yf.download(sorted(names), start=today.isoformat(), interval="1m", group_by="ticker",
                            auto_adjust=False, prepost=False, progress=False, threads=True)
    except Exception:  # noqa: BLE001 - unknown, not zero
        return out
    for name, ticker in names.items():
        try:
            bars = (frame[name] if frame.columns.nlevels > 1 else frame).dropna(subset=["Open", "Close"])
            index = bars.index.tz_convert(NEW_YORK) if bars.index.tz is not None else bars.index.tz_localize(NEW_YORK)
            bars = bars[(index.date == today)]
            index = index[(index.date == today)]
            start = bars[(index.hour == 9) & (index.minute == 35)]
            regular = bars[(index.hour * 60 + index.minute) < 16 * 60]
            if start.empty or regular.empty:
                continue
            out[ticker] = {"at_0935": float(start["Open"].iloc[0]), "close": float(regular["Close"].iloc[-1])}
        except Exception:  # noqa: BLE001 - one ticker's gap leaves only that ticker unknown
            continue
    return out


def _signed_pct(start: float | None, end: float | None, direction: str) -> float | None:
    """end against start in the trade's direction, in %: positive = the price moved for the trade."""
    if not start or end is None:
        return None
    move = (end / start - 1) * 100
    return round(move if direction == "long" else -move, 2) + 0.0  # + 0.0 keeps -0.0 out of the report


def _wait_cost(entries: list[dict[str, Any]], waited: list[dict[str, Any]],
               prices: dict[str, dict[str, float]]) -> dict[str, Any]:
    """C1: per strategy, what entering at 09:35 instead of waiting for Miltos would have changed."""
    groups: dict[tuple, dict[str, list[float]]] = defaultdict(lambda: {"cost": [], "entered": 0, "missed": [],
                                                                        "waited": 0})
    for e in entries:
        if e["entered_by"] != "miltos":
            continue
        p = prices.get(str(e["ticker"])) or {}
        # cost = the move in the trade's favour from 09:35 to the fill, missed by waiting (positive = a worse price)
        e["price_0935"] = p.get("at_0935")
        e["wait_cost_pct"] = _signed_pct(p.get("at_0935"), e.get("fill_price"), str(e["direction"]))
        g = groups[(e["agent"], e["playbook"], e["direction"])]
        g["entered"] += 1
        if e["wait_cost_pct"] is not None:
            g["cost"].append(e["wait_cost_pct"])
    for w in waited:
        p = prices.get(str(w["ticker"])) or {}
        w["move_0935_to_close_pct"] = _signed_pct(p.get("at_0935"), p.get("close"), str(w["direction"]))
        g = groups[(w["agent"], w["playbook"], w["direction"])]
        g["waited"] += 1
        if w["move_0935_to_close_pct"] is not None:
            g["missed"].append(w["move_0935_to_close_pct"])
    rows = [{"agent": a, "playbook": p, "direction": d, "miltos_entries": g["entered"],
             "average_wait_cost_pct": _mean(g["cost"]), "priced_entries": len(g["cost"]),
             "never_entered": g["waited"], "average_move_if_entered_at_0935_pct": _mean(g["missed"]),
             "priced_never_entered": len(g["missed"])}
            for (a, p, d), g in sorted(groups.items(), key=lambda kv: (str(kv[0][1]), str(kv[0][2]), str(kv[0][0])))]
    return {"by_strategy": rows, "never_entered": waited}


def _tiers():
    """(curve, shadow-only set) for the tier of each strategy; empty when unavailable (tier stays unknown)."""
    try:
        import holding_horizon
        import strategy_tiers

        return holding_horizon.load_curve(), strategy_tiers.shadow_only()
    except Exception:  # noqa: BLE001 - the report never fails on the tiers
        return None, set()


def _tier(playbook: Any, direction: Any, curve: Any, shadow: set[str]) -> str | None:
    if curve is None or not playbook or not direction:
        return None
    import strategy_tiers

    return strategy_tiers.tier(str(playbook), str(direction), curve, shadow)


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def build(out: Path, today: date, spy_move: float | None,
          prices: Callable[[list[str]], dict[str, dict[str, float]]] | None = None) -> dict[str, Any]:
    preopen = _today(_load(out / "preopen" / "preopen_check_latest.json"), today, "checked_at")
    koulis = _today(_load(out / "koulis_order_intents_latest.json"), today, "generated_at")
    traders = {a: _today(_load(out / f"{a}_paper_trades_latest.json"), today, "run_timestamp") for a in AGENTS}
    miltos = _today(_load(out / "miltos_entry_stalker_latest.json"), today, "run_timestamp")
    monitors = {a: _today(_load(out / f"{a}_position_monitor_latest.json"), today, "run_timestamp") for a in AGENTS}
    multi = _today(_load(out / "multi_day_monitor_latest.json"), today, "run_timestamp")
    curve, shadow = _tiers()
    market = _load(out / "market_state_latest.json")

    # every entry of the day, with who placed it and when (the trader at the start, Miltos later)
    entries, waiting, by_key, waited = [], Counter(), {}, []
    for agent, payload in traders.items():
        for o in (payload or {}).get("openings") or []:
            if not isinstance(o, dict):
                continue
            order = o.get("refreshed_order_response") or o.get("order_response") or {}
            plan = o.get("paper_trade_plan") if isinstance(o.get("paper_trade_plan"), dict) else {}
            if str(o.get("order_status") or "").lower() == "filled" and order.get("filled_at"):
                row = {"agent": agent, "ticker": o.get("ticker"), "playbook": o.get("playbook_name"),
                       "direction": o.get("trade_direction"), "entry_time_ny": _ny_time(order.get("filled_at")),
                       "entered_by": "miltos" if o.get("miltos_activated_at") else "trader",
                       "holding_sessions": (plan.get("holding_horizon") or {}).get("sessions")
                       if plan.get("holding_period_rule") == "agent_horizon" else None,
                       "tier": _tier(o.get("playbook_name"), o.get("trade_direction"), curve, shadow),
                       "fill_price": order.get("filled_avg_price")}
                if row["fill_price"] is not None:
                    row["fill_price"] = float(row["fill_price"])
                entries.append(row)
                by_key[(agent, str(o.get("ticker")))] = row
            elif str(o.get("order_status") or "").lower() == "waiting_confirmation":
                checks = o.get("confirmation_checks") or {}
                failed = [k for k in CHECKS if checks.get(k) is False] or [k for k in CHECKS if checks.get(k) is None]
                waiting.update(failed or ["unknown"])
                waited.append({"agent": agent, "ticker": o.get("ticker"), "playbook": o.get("playbook_name"),
                               "direction": o.get("trade_direction")})
    wanted = [str(e["ticker"]) for e in entries if e["entered_by"] == "miltos"] + [str(w["ticker"]) for w in waited]
    wait_cost = _wait_cost(entries, waited, (prices or (lambda _t: {}))(wanted) if wanted else {})

    # every cycle's actions from the monitors' day journal; the *_latest files keep only the last cycle
    actions: list[tuple[str, dict[str, Any]]] = []
    journal = out / "paper_session" / f"actions_{today:%Y%m%d}.jsonl"
    if journal.is_file():
        for line in journal.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            actions.append((str(item.get("agent") or ""), item))
    for agent, monitor in monitors.items():
        actions += [(agent, a) for a in (monitor or {}).get("actions") or []]
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for agent, action in actions:  # one row per position: the last action recorded for it
        if action.get("action_type") == "close_position":
            owner = str(action.get("agent") or agent) if agent == "multi_day_monitor" else agent
            latest[(owner, str(action.get("ticker")))] = {**action, "_agent": owner}
    closes = []
    registry_entries = _registry_entries(out.parent)
    for action in latest.values():
        plpc = action.get("position_plpc")
        pct = None if plpc is None else round(float(plpc) * 100, 2)
        direction = str(action.get("trade_direction") or "")
        entry = by_key.get((action["_agent"], str(action.get("ticker")))) or {}
        playbook = entry.get("playbook") or action.get("playbook_name")
        order_id = ((action.get("refreshed_response_payload") or {}).get("id")
                    or (action.get("response_payload") or {}).get("id"))
        # opened today: today's entry fill; held from an earlier session: the registry's entry price
        entry_price = entry.get("fill_price") or registry_entries.get(str(order_id or ""))
        closes.append({"agent": action["_agent"], "ticker": action.get("ticker"), "direction": direction,
                       "playbook": playbook, "tier": entry.get("tier") or _tier(playbook, direction, curve, shadow),
                       "entry_time_ny": entry.get("entry_time_ny"), "exit_rule": action.get("exit_rule"),
                       "result_pct": pct, "result_at_decision_pct": pct, "approx_excess_vs_spy_pct": None,
                       "exit_order_id": order_id, "entry_price": entry_price,
                       "status": action.get("action_status"), "reason": action.get("decision_reason")})
    apply_fills(closes, exit_fills(out.parent), spy_move)
    per_strategy, day_result = summarise(closes)
    held = []
    registry = _load(out.parent / "data" / "paper_positions.json") or {}
    for h in (multi or {}).get("holds") or []:
        h = {**{"agent": None, "playbook_name": None, "trade_direction": None, "opened_session": None,
                "expires_at": None}, **{k: v for k, v in h.items() if v is not None}}
        reg = registry.get(str(h.get("ticker"))) or {}  # an older monitor file lacks these fields
        h["agent"] = h["agent"] or reg.get("agent")
        h["playbook_name"] = h["playbook_name"] or reg.get("playbook")
        h["trade_direction"] = h["trade_direction"] or reg.get("direction")
        h["opened_session"] = h["opened_session"] or reg.get("opened_session")
        h["expires_at"] = h["expires_at"] or reg.get("expires_at")
        plpc = h.get("position_plpc")
        held.append({"agent": h.get("agent"), "ticker": h.get("ticker"), "playbook": h.get("playbook_name"),
                     "direction": h.get("trade_direction"), "horizon_sessions": h.get("horizon_sessions"),
                     "sessions_held": h.get("sessions_held"), "opened_session": h.get("opened_session"),
                     "expires": str(h.get("expires_at") or "")[:10] or None,
                     "result_pct": None if plpc is None else round(float(plpc) * 100, 2),
                     "stop_pct": None if h.get("stop_pct") is None else round(float(h["stop_pct"]) * 100, 2)})
    thymios = _today(_load(out / "thymios_execution_validation_latest.json"), today, "generated_at") or {}
    blocked = Counter(str(b.get("block_reason") or "").split(":")[0] for b in (koulis or {}).get("blocked_intents") or [])
    approved_by = Counter((i.get("agent"), i.get("playbook_name"), i.get("trade_direction"))
                          for i in (koulis or {}).get("approved_intents") or [])
    hours = Counter((e["entry_time_ny"] or "??")[:2] for e in entries)
    return {
        "schema": "ecosystem.paper_session_report.v2", "session_date": today.isoformat(),
        "spy_open_to_close_pct": spy_move,
        # owner 2026-11-04: the reading of the market the session traded on (market_state.py, the night before)
        "market_state": {k: market.get(k) for k in ("session", "trend", "mood", "participation", "appetite",
                                                     "rewards", "paragraph")} if market else None,
        "market_state_kept_out": blocked.get("market_state_against", 0),
        "preopen": None if preopen is None else {"counts": preopen.get("counts"), "demoted": [
            r for r in preopen.get("rows") or [] if r.get("decision") == "demoted_to_watch"]},
        "koulis": None if koulis is None else {
            "approved_count": koulis.get("approved_count"), "approved_notional_usd": koulis.get("approved_notional_usd"),
            "blocked_count": koulis.get("blocked_count"), "prefiltered_count": koulis.get("prefiltered_count"),
            "gate_reason": koulis.get("gate_reason"),
            "approved_by_strategy": [{"agent": a, "playbook": p, "direction": d, "count": n}
                                     for (a, p, d), n in approved_by.most_common()],
            "blocked_reasons": dict(blocked.most_common()),
            "approved": [{k: i.get(k) for k in ("agent", "ticker", "trade_direction", "playbook_name", "signal_score",
                                                  "notional_usd")} for i in koulis.get("approved_intents") or []]},
        # owner 2026-12-22 (RULES_REVIEW section 44): Thymios's check of the trade plans, as a log only
        "thymios_trade_plan_log": thymios.get("trade_plan_log"),
        "traders": {a: None if t is None else {k: t.get(k) for k in (
            "submitted_count", "failed_count", "confirmation_blocked_count", "skipped_count", "new_openings_count")}
            for a, t in traders.items()},
        "miltos": None if miltos is None else {
            "status": miltos.get("status") or ("entry window finished" if miltos.get("entry_window_finished")
                                               else "entry window open" if miltos.get("entry_window_open") else None),
            **{k: miltos.get(k) for k in ("completion_reason", "checked_count", "submitted_count",
                                          "still_waiting_count", "skipped_count", "failed_count")}},
        "entries": {"total": len(entries), "by_trader_at_start": sum(1 for e in entries if e["entered_by"] == "trader"),
                    "by_miltos": sum(1 for e in entries if e["entered_by"] == "miltos"),
                    "held_on_horizon": sum(1 for e in entries if e["holding_sessions"]),
                    "by_hour_ny": dict(sorted(hours.items())), "list": entries},
        "waiting_reasons": dict(waiting.most_common()),
        "miltos_wait_cost": wait_cost,
        "closed_positions": closes,
        "per_strategy": per_strategy,
        "held_positions": held,
        # as of the last evaluation: it runs after this report, so today's flips join it tonight
        "flip_shadow": _load(out / "paper_learning" / "flip_shadow_latest.json"),
        "exit_fills": _load(out / "paper_learning" / "exit_fills_latest.json"),
        # owner 2026-11-09: headlines for held positions and candidates (the pre-open read, else last night's)
        "news": _load(out / "news_watch_latest.json"),
        # owner 2026-11-09: favourable pre-market gap and one trader on both sides, as of the last evaluation
        "gap_conflict": _load(out / "paper_learning" / "gap_conflict_shadow_latest.json"),
        "day_result": day_result,
    }


def render(report: dict[str, Any]) -> str:
    def v(value: Any) -> str:
        return "άγνωστο" if value is None else str(value)

    lines = [f"# Συνεδρία paper trading · {report['session_date']}", "",
             f"S&P 500 (SPY) από το άνοιγμα στο κλείσιμο: {v(report['spy_open_to_close_pct'])}%", ""]
    market = report.get("market_state")
    if market:
        lines += [f"## Η κατάσταση της αγοράς (ανάγνωση της {v(market.get('session'))})", "",
                  market.get("paragraph") or "Άγνωστη.", "",
                  f"- Προτάσεις που ο Koulis κράτησε έξω επειδή η αγορά ήταν κατά: "
                  f"{report.get('market_state_kept_out', 0)} (μετρώνται ως δοκιμαστικές).", ""]
    pre = report["preopen"]
    lines.append("## Έλεγχος πριν το άνοιγμα")
    if pre is None:
        lines.append("- Δεν υπάρχει σημερινός έλεγχος.")
    else:
        c = pre["counts"] or {}
        lines.append(f"- Candidates {v(c.get('candidates'))}: έμειναν {v(c.get('kept'))}, σε watch {v(c.get('demoted_to_watch'))}.")
        for row in pre["demoted"][:15]:
            lines.append(f"  - {row.get('agent')} {row.get('ticker')} ({row.get('playbook')}, {row.get('direction')}): "
                         f"{' '.join(row.get('demote_reasons') or [])}")
    lines += ["", "## Koulis (όρια κινδύνου) και Thymios"]
    k = report["koulis"]
    if k is None:
        lines.append("- Δεν υπάρχει σημερινή απόφαση του Koulis.")
    else:
        lines.append(f"- Εγκρίθηκαν {v(k['approved_count'])} (σύνολο ${v(k['approved_notional_usd'])}), μπλοκαρίστηκαν "
                     f"{v(k['blocked_count'])}, φιλτραρίστηκαν {v(k['prefiltered_count'])}. Λόγος: {v(k['gate_reason'])}.")
        top = k.get("approved_by_strategy") or []
        if top:
            lines.append("- Εγκρίσεις ανά στρατηγική: " + "; ".join(
                f"{i['agent']} {i['playbook']} {i['direction']} {i['count']}" for i in top))
        if k.get("blocked_reasons"):
            lines.append("- Λόγοι μπλοκαρίσματος: " + "; ".join(f"{r} {n}" for r, n in k["blocked_reasons"].items()))
    plans = report.get("thymios_trade_plan_log")
    if plans:
        refused = plans.get("would_refuse") or []
        lines.append(f"- Thymios, έλεγχος των πλάνων (μόνο καταγραφή, δεν κόβει τίποτα): ελέγχθηκαν {v(plans.get('checked'))}, "
                     f"θα κόβονταν {len(refused)}, χωρίς πλάνο {len(plans.get('without_plan') or [])}.")
        lines += [f"  - {row.get('agent')} {row.get('ticker')}: {row.get('problem')}" for row in refused[:15]]
    lines += ["", "## Είσοδοι της ημέρας"]
    e = report.get("entries") or {}
    lines.append(f"- Μπήκαν {e.get('total', 0)}: {e.get('by_trader_at_start', 0)} από τους traders στην αρχή, "
                 f"{e.get('by_miltos', 0)} από τον Miltos αργότερα · με διάρκεια agent {e.get('held_on_horizon', 0)}.")
    if e.get("by_hour_ny"):
        lines.append("- Ώρα εισόδου (Νέα Υόρκη): " + ", ".join(f"{h}:00 {n}" for h, n in e["by_hour_ny"].items()))
    for agent, t in report["traders"].items():
        lines.append(f"- {agent}: " + ("δεν υπάρχει σημερινή εγγραφή." if t is None else
                     f"εντολές στο τέλος της μέρας {v(t['submitted_count'])} (traders και Miltos μαζί), απέτυχαν "
                     f"{v(t['failed_count'])}, έμειναν χωρίς επιβεβαίωση {v(t['confirmation_blocked_count'])}."))
    m = report["miltos"]
    lines.append("- Miltos (όλη η μέρα): " + ("δεν υπάρχει σημερινή εγγραφή." if m is None else
                 f"μπήκαν {e.get('by_miltos', 0)} · {v(m['status'])}."))
    if report.get("waiting_reasons"):
        lines.append("- Τι κράτησε έξω όσες περίμεναν (στον τελευταίο έλεγχο της καθεμιάς): " + "; ".join(
            f"{CHECK_GR.get(r, r)} {n}" for r, n in report["waiting_reasons"].items()))
    lines += ["", "## Κόστος αναμονής του Miltos (τιμή 09:35 Νέας Υόρκης)"]
    cost = (report.get("miltos_wait_cost") or {}).get("by_strategy") or []
    if cost:
        lines += ["Κόστος = πόσο χειρότερη ήταν η τιμή εισόδου από την τιμή στις 09:35 (θετικό = πληρώσαμε την αναμονή). "
                  "Κίνηση = 09:35 ως το κλείσιμο, προς την κατεύθυνση της θέσης, για όσες δεν μπήκαν ποτέ.", "",
                  "| trader | στρατηγική | κατεύθ. | είσοδοι Miltos | μέσο κόστος % | δεν μπήκαν | μέση κίνηση αν έμπαιναν % |",
                  "|---|---|---|---|---|---|---|"]
        for c in cost:
            lines.append(f"| {c['agent']} | {v(c['playbook'])} | {c['direction']} | {c['miltos_entries']} | "
                         f"{v(c['average_wait_cost_pct'])} | {c['never_entered']} | "
                         f"{v(c['average_move_if_entered_at_0935_pct'])} |")
    else:
        lines.append("- Καμία είσοδος από τον Miltos και καμία που περίμενε.")
    lines += ["", "## Αποτελέσματα ανά στρατηγική (θέσεις που έκλεισαν)"]
    if report.get("per_strategy"):
        lines += ["| trader | στρατηγική | κατεύθυνση | επίπεδο | θέσεις | μέσο % | κερδισμένες |", "|---|---|---|---|---|---|---|"]
        for s in report["per_strategy"]:
            lines.append(f"| {s['agent']} | {v(s['playbook'])} | {s['direction']} | {TIER_GR.get(s['tier'], v(s['tier']))} | "
                         f"{s['closed']} | {v(s['average_pct'])} | {s['winners']} |")
    else:
        lines.append("- Καμία θέση δεν έκλεισε σήμερα.")
    lines += ["", "## Θέσεις που κρατάμε (διάρκεια agent)"]
    held = report.get("held_positions") or []
    if held:
        lines += ["| μετοχή | trader · στρατηγική | κατεύθ. | αποτέλεσμα % | συνεδρία / διάρκεια | stop % | λήξη |",
                  "|---|---|---|---|---|---|---|"]
        for h in sorted(held, key=lambda x: (x["result_pct"] is None, x["result_pct"] or 0)):
            lines.append(f"| {h['ticker']} | {h['agent']} · {v(h['playbook'])} | {h['direction']} | {v(h['result_pct'])} | "
                         f"{v(h['sessions_held'])} / {v(h['horizon_sessions'])} | {v(h['stop_pct'])} | {v(h['expires'])} |")
        values = [h["result_pct"] for h in held if h["result_pct"] is not None]
        mean = _mean(values)
        lines.append(f"\n{len(held)} θέσεις, μέσο αποτέλεσμα ως τώρα {'άγνωστο' if mean is None else f'{mean}%'}.")
    else:
        lines.append("- Καμία.")
    lines += ["", "## Θέσεις που έκλεισαν"]
    if not report["closed_positions"]:
        lines.append("- Καμία θέση δεν έκλεισε σήμερα (ή δεν άνοιξε καμία).")
    else:
        lines += ["| trader | μετοχή | στρατηγική | κατεύθυνση | είσοδος NY | αποτέλεσμα % | ≈ έναντι SPY % | κατάσταση |",
                  "|---|---|---|---|---|---|---|---|"]
        for c in report["closed_positions"]:
            lines.append(f"| {c['agent']} | {c['ticker']} | {v(c.get('playbook'))} | {c['direction']} | "
                         f"{v(c.get('entry_time_ny'))} | {v(c['result_pct'])} | {v(c['approx_excess_vs_spy_pct'])} | "
                         f"{v(c['status'])} |")
        d = report["day_result"]
        lines.append(f"\nΣύνολο: {d['positions']} θέσεις, μέσο αποτέλεσμα {v(d['average_result_pct'])}%, "
                     f"κερδισμένες {d['winners']}, χαμένες {d['losers']}. (Η σύγκριση με το SPY είναι προσεγγιστική: "
                     "οι είσοδοι έγιναν μετά το άνοιγμα.)")
        if d.get("at_fill") is not None:
            lines.append(f"\nΤο αποτέλεσμα είναι στην πραγματική τιμή εκτέλεσης του κλεισίματος για {d['at_fill']} θέσεις"
                         + (f"· για {d['at_decision']} είναι ακόμη στην τιμή της απόφασης, γιατί η εκτέλεση δεν έχει "
                            "διαβαστεί." if d.get("at_decision") else "."))
    news = report.get("news")
    if news and news.get("statuses"):
        s = news["statuses"]
        lines += ["", "## Ειδήσεις για θέσεις και υποψήφιους (μόνο ανάγνωση, χωρίς εντολές)",
                  f"Ανάγνωση {v(news.get('run_label'))} στις {v(news.get('fetched_at'))} UTC: σύμβολα {v(news.get('symbols'))} · "
                  f"με ειδήσεις {v(s.get('found'))} · χωρίς {v(s.get('none'))} · δεν απάντησε {v(s.get('no_answer'))} · "
                  f"δεν διαβάστηκαν {v(s.get('not_read'))}.", ""]
        material = news.get("material") or []
        if not material:
            lines.append("- Κανένας σημαντικός τίτλος τις τελευταίες 3 μέρες.")
        else:
            lines += ["| μετοχή | ρόλος | κατηγορία | δημοσίευση UTC | τίτλος |", "|---|---|---|---|---|"]
            for item in material[:15]:
                lines.append(f"| {item.get('symbol')} | {', '.join(item.get('roles') or [])} | {item.get('category_id')} | "
                             f"{v(item.get('published_at'))} | {str(item.get('title') or '').replace('|', '/')} |")
            if len(material) > 15:
                lines.append(f"…και {len(material) - 15} ακόμη: `output/news_watch_latest.md`.")
    gaps = report.get("gap_conflict")
    if gaps:
        lines += ["", "## Κενό υπέρ της θέσης και long + short στην ίδια μετοχή (δοκιμαστικά, χωρίς εντολές)",
                  "Ως την τελευταία αξιολόγηση:", ""]
        for name, title in (("favourable_gap", "κενό υπέρ ≥ 1 ATR"), ("both_directions", "long και short ίδια νύχτα")):
            cell = gaps.get(name) or {}
            flagged, rest = cell.get("flagged") or {}, cell.get("rest") or {}
            lines.append(f"- {title}: {v(flagged.get('known'))} με μέσο {v(flagged.get('mean_pct'))}% έναντι "
                         f"{v(rest.get('known'))} με {v(rest.get('mean_pct'))}% · συμπέρασμα: {v(cell.get('verdict'))}.")
    fills = report.get("exit_fills")
    if fills and fills.get("overall"):
        lines += ["", "## Πραγματικές τιμές εξόδου (θέσεις πολλών ημερών, ως χθες)",
                  "Το αποτέλεσμα τη στιγμή της απόφασης, που μετρούν οι αναφορές, έναντι της τιμής εκτέλεσης. "
                  "Αρνητική διαφορά: η εκτέλεση ήταν χειρότερη.", "",
                  "| έξοδος | θέσεις | στην απόφαση % | στην εκτέλεση % | διαφορά % | χειρότερη % |",
                  "|---|---|---|---|---|---|"]
        for name, cell in [("όλες", fills["overall"]), *sorted((fills.get("by_exit_rule") or {}).items())]:
            lines.append(f"| {name} | {cell['exits']} | {cell['mean_at_decision_pct']} | {cell['mean_at_fill_pct']} | "
                         f"{cell['mean_difference_pct']} | {cell['worst_difference_pct']} |")
        lines.append(f"\nΕκκρεμούν {v(fills.get('pending'))} · χωρίς εκτέλεση {v(fills.get('not_filled'))} · "
                     f"χωρίς σύγκριση {v(fills.get('no_comparison'))}.")
    flip = report.get("flip_shadow")
    if flip:
        lines += ["", "## Αντίθετη θέση μετά από αλλαγή κατεύθυνσης (δοκιμαστικά, χωρίς εντολές)",
                  f"- Ως την τελευταία αξιολόγηση: αλλαγές {v(flip.get('flips'))}, περνούν Koulis και Miltos "
                  f"{v(flip.get('gated'))}, συμπέρασμα: {v(flip.get('verdict'))}.", ""]
        lines += ["| είσοδος | διάρκεια | με αποτέλεσμα | μέσο % | υπέρβαση SPY % |", "|---|---|---|---|---|"]
        for name, cell in (flip.get("summary") or {}).items():
            entry, rule, horizon = name.split(" · ")
            if entry in ("gated", "open") and rule == "stop":
                lines.append(f"| {'Koulis και Miltos' if entry == 'gated' else 'στο άνοιγμα'} | {horizon} | {cell['known']} | "
                             f"{v(cell['mean_pct'])} | {v(cell['mean_excess_pct'])} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    today = session_today()
    out = args.root / "output"
    report = build(out, today, spy_session_move(today), prices=lambda tickers: session_prices(tickers, today))
    folder = out / "paper_session"
    folder.mkdir(parents=True, exist_ok=True)
    text = render(report)
    for name in ("session_report_latest", f"session_report_{today:%Y%m%d}"):
        (folder / f"{name}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (folder / f"{name}.md").write_text(text, encoding="utf-8")
    d = report["day_result"]
    print(json.dumps({"approved": (report["koulis"] or {}).get("approved_count"), "closed": d["positions"],
                      "average_result_pct": d["average_result_pct"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
