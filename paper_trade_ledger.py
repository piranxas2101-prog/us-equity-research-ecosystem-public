"""Paper trade ledger: one immutable record per paper trade, and per decision that did not become one.

Owner's decision 2026-10-15 (learning from real paper trades, phase 1). After each afternoon session this collects,
for the session's New York date:

* ``trade``: an approved intent that was filled - entry and exit price and time, exit reason (stop, take-profit,
  end of day), result, plus the context it was decided in (trader, strategy, direction, holding class, run, signal
  score, standing inside the strategy, pre-open check, market state).
* ``approved_not_entered``: approved by Koulis, never filled (Miltos saw no confirmation, or no order went out).
* ``preopen_demoted``: a candidate the pre-open check took down to watch.
* ``koulis_left_out``: eligible candidates Koulis did not approve for portfolio limits (the best 10 by standing).
* ``filter_blocked``: candidates the fundamental filter took the entry from (owner 2026-11-16).

The last three keep what *would* have happened, filled in later by ``paper_learning_evaluator.py`` from the price
store, so the control team (pre-open check, Koulis, Miltos, monitors) can be judged too. Prices come from the
ecosystem's own files (the trader's opening report, the monitors' action journal); only a price missing there is
read from Alpaca (read-only: closed orders of the session, owner's approval 2026-10-15). A value that cannot be read
stays unknown. A complete record is never rewritten (``INSERT OR IGNORE``); an incomplete one may be completed.

One exception, owner's decision 2026-11-13: a closed position is measured at the price its closing order really got.
A trade held over several sessions is completed at the close decision (the fill is not known yet) and corrected once
the broker's fill is read (``apply_exit_fills``): ``result_pct`` becomes the result at the fill, the result at the
decision is kept beside it (``result_at_decision_pct``), and the record says which it holds (``result_basis``).
The same holds for a close that fills the next session (2026-12-11: the day orders expired at the close, new ones filled
at the next open): the record keeps every order sent to close it (``exit_order_ids``) and is settled when one of them is
read as filled (``attach_closing_orders``). An order not final or not readable leaves it at the decision, waiting.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Callable
from zoneinfo import ZoneInfo

import feature_registry
import fundamental_factors
import holding_horizon
from late_closes import LATE_CLOSE

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "paper_learning.db"
NEW_YORK = ZoneInfo("America/New_York")
AGENTS = ("yankos", "periklis")
LEFT_OUT_KEPT = 10
HOLDING_CLASS = {"same_day_flat": "day"}
SCHEMA = "ecosystem.paper_trade_record.v1"

Orders = Callable[[date], list[dict[str, Any]]]


def _load(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number > 0 else None


def _signed(value: Any) -> float | None:
    """A number that may be negative or zero (a market move); None when missing, unreadable or NaN."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _moment(stamp: Any) -> datetime | None:
    """ISO 8601 with up to nanoseconds (Alpaca) or an offset (our files); None when unreadable."""
    import re

    text = re.sub(r"(\.\d{6})\d+", r"\1", str(stamp or "").strip()).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def _ny_date(stamp: Any) -> date | None:
    moment = _moment(stamp)
    if moment is None:
        return None
    return moment.date() if moment.tzinfo is None else moment.astimezone(NEW_YORK).date()


def exit_reason(text: Any) -> str:
    lowered = str(text or "").lower()
    if "flat before the session ends" in lowered or "end of day" in lowered or "session ends" in lowered:
        return "end_of_day"
    if "take-profit" in lowered or "take profit" in lowered or "take_profit" in lowered:
        return "take_profit"
    if "stop" in lowered:
        return "stop_loss"
    return "other" if lowered else "unknown"


def _fill(response: Any) -> tuple[float | None, str | None]:
    response = response if isinstance(response, dict) else {}
    return _float(response.get("filled_avg_price")), (str(response.get("filled_at")) if response.get("filled_at") else None)


def _payload_fill(payload: Any) -> tuple[float | None, str | None]:
    """The price of an order's answer once it is filled; an order still working, even partly filled, has none yet."""
    if isinstance(payload, dict) and payload.get("status") not in (None, "filled"):
        return None, None
    return _fill(payload)


def _before(stamp: Any, entry_at: Any) -> bool:
    """Known to be earlier than the entry: a closing order of another position in the same symbol."""
    moment, entry = _moment(stamp), _moment(entry_at)
    if moment is None or entry is None or moment.tzinfo is None or entry.tzinfo is None:
        return False
    return moment < entry


def _close_order_id(action: dict[str, Any]) -> str | None:
    """The order a close action sent, or the one it found already working (``close_pending``)."""
    for payload in (action.get("refreshed_response_payload"), action.get("response_payload")):
        if isinstance(payload, dict) and payload.get("id"):
            return str(payload["id"])
    return str(action["working_order_id"]) if action.get("working_order_id") else None


def close_actions(out: Path, session: date) -> list[dict[str, Any]]:
    """The session's close actions in order, from the monitors' day journal and then their last cycle. The journal is
    named by the Athens date, so a cycle after midnight there is in the next day's file: the New York date decides."""
    found: list[dict[str, Any]] = []
    for day in (session, session + timedelta(days=1)):
        journal = out / "paper_session" / f"actions_{day:%Y%m%d}.jsonl"
        for line in journal.read_text(encoding="utf-8").splitlines() if journal.is_file() else []:
            try:
                action = json.loads(line)
            except ValueError:
                continue
            if isinstance(action, dict) and (_ny_date(action.get("cycle_at")) or day) == session:
                found.append(action)
    for agent in AGENTS:  # the last cycle, in case the journal missed it
        monitor = _load(out / f"{agent}_position_monitor_latest.json")
        if _ny_date(monitor.get("run_timestamp")) == session:
            found += [{"agent": agent, "last_cycle": True, **a} for a in monitor.get("actions") or [] if isinstance(a, dict)]
    return [a for a in found if a.get("action_type") == "close_position"]


def closing_order_ids(actions: list[dict[str, Any]], agent: str, ticker: str, entry_at: Any) -> list[str]:
    """Every order sent to close this trade, once each, in the order they were sent. A later attempt that failed
    has no order and hides none of them."""
    ids = [_close_order_id(a) for a in actions if str(a.get("agent") or "") == agent
           and str(a.get("ticker") or "").upper() == ticker and not _before(a.get("cycle_at"), entry_at)]
    return list(dict.fromkeys(i for i in ids if i))


def record_id(session: date, kind: str, agent: str, ticker: str, playbook: str, direction: str) -> str:
    raw = "|".join([session.isoformat(), kind, agent, ticker, playbook, direction])
    return "ptr_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _bucket(value: float | None, edges: tuple[float, ...], names: tuple[str, ...]) -> str:
    if value is None:
        return "unknown"
    for edge, name in zip(edges, names):
        if value < edge:
            return name
    return names[-1]


def categories(row: dict[str, Any], company: dict[str, Any], petros: dict[str, Any], preopen: dict[str, Any] | None,
               market_state: Any, session: date) -> dict[str, str]:
    """The tags every record carries, so learning can tell *where* something works. A missing value is the
    explicit label "unknown", never a guessed one."""
    direction = str(row.get("trade_direction") or row.get("direction") or "").lower()
    gap = (preopen or {}).get("gap_pct")
    signed = None if gap is None or direction not in {"long", "short"} else (gap if direction == "long" else -gap)
    factors = company.get("quality_factors") or {}
    f_score = (factors.get("piotroski") or {}).get("score")
    rank = row.get("strategy_rank_pct")
    score = _float(row.get("signal_score"))
    combo = (company.get("fundamental_factors") or {}).get("composites") if isinstance(
        company.get("fundamental_factors"), dict) else None
    composites = combo if isinstance(combo, dict) else {}
    tag = row.get("fundamental_filter") if isinstance(row.get("fundamental_filter"), dict) else None
    filter_state = ("unknown" if tag is None else "blocked" if tag.get("blocked") else
                    "would_block" if tag.get("rule") else "pass")

    def text(value: Any) -> str:
        return str(value) if value not in (None, "") else "unknown"

    return {
        "sector": text(row.get("sector") or company.get("sector")),
        "market_cap": _bucket(_float(company.get("market_cap")), (3e8, 2e9, 1e10, 2e11),
                              ("micro", "small", "mid", "large", "mega")),
        "giannis_tier": text(company.get("giannis_tier")),
        "petros_verdict": text(petros.get("petros_verdict")),
        "piotroski": "unknown" if f_score is None else "strong" if f_score >= 7 else "middle" if f_score >= 4 else "weak",
        "catalyst": text(row.get("catalyst_category_id") or company.get("catalyst_category_id")),
        "volatility": _bucket(_float(row.get("atr_14_pct")), (2.0, 4.0, 6.0), ("calm", "normal", "high", "very_high")),
        "score": "unknown" if score is None else str(int(score)),
        "standing": ("unknown" if rank is None else "top_10pct" if rank >= 0.9 else "top_25pct" if rank >= 0.75
                     else "rest"),
        "premarket_gap": ("unknown" if signed is None else "against_large" if signed < -2 else "against"
                          if signed < -0.5 else "with" if signed > 0.5 else "flat"),
        # "risk_tier" left the categories (owner 2026-12-12, RULES_REVIEW section 37): it was "High" on every record of
        # both traders, since only Low-risk companies become candidates - a split with nothing on the other side
        "timing": text(row.get("technical_timing")),
        "market_state": text(market_state),
        "weekday": session.strftime("%a"),
        # owner 2026-11-16: the company's fundamental composites on the run (fundamental_factors.py) and what the
        # traders' fundamental filter did with this decision (fundamental_filter.py)
        "long_quality": fundamental_factors.quintile_label(composites.get("long_quality")) or "unknown",
        "avoid": fundamental_factors.quintile_label(composites.get("avoid")) or "unknown",
        "fundamental_filter": filter_state,
        # owner 2026-12-10 (RULES_REVIEW section 28, P2-CB2): Giannis v2 on the night's run (giannis_v2.annotate),
        # split at 60 as pre-registered; no score (fewer than three parts known) stays unknown, and so does a
        # fallback night's (build_records, code review 2026-12-11)
        "giannis_v2": giannis_v2_band(company.get("giannis_v2")),
    }


def giannis_v2_band(v2: Any) -> str:
    """``60_plus`` / ``below_60`` from the run's Giannis v2 score (0-100); unknown when the night carried none."""
    try:
        score = float(v2.get("score")) if isinstance(v2, dict) and v2.get("score") is not None else None
    except (TypeError, ValueError):
        score = None
    if score is None or score != score:
        return "unknown"
    return "60_plus" if score >= 60 else "below_60"


def _base(session: date, kind: str, agent: str, row: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    playbook = str(row.get("playbook_name") or row.get("playbook") or "")
    direction = str(row.get("trade_direction") or row.get("direction") or "").lower()
    preopen = context["preopen"].get((agent, ticker, playbook, direction))
    signal = context["signals"].get((agent, ticker, playbook, direction)) or {}
    merged = {**signal, **{k: v for k, v in row.items() if v is not None}}
    # each position's own limits, as the monitors apply them (the trade plan first, the session default otherwise)
    plan = merged.get("paper_trade_plan") or merged.get("trade_plan") or {}
    plan = plan if isinstance(plan, dict) else {}
    return {"schema": SCHEMA, "record_id": record_id(session, kind, agent, ticker, playbook, direction),
            "session_date": session.isoformat(), "kind": kind, "agent": agent, "ticker": ticker,
            "playbook": playbook, "direction": direction, "holding_class": context["holding_class"],
            "run_id": context["run_id"], "market_state": context["market_state"],
            # owner 2026-11-04: the five-sided reading of the market and how the proposal fitted it (market_state.py)
            "market_reading": context.get("market_reading"),
            "market_state_fit": (merged.get("market_state_fit") or {}).get("fit"),
            "signal_score": _float(merged.get("signal_score")),
            "strategy_rank_pct": row.get("strategy_rank_pct"), "preopen": preopen,
            "stop_loss_pct": _float(plan.get("stop_loss_pct")) or context.get("default_stop"),
            "take_profit_pct": _float(plan.get("take_profit_pct")) or context.get("default_take"),
            "limits_source": "trade_plan" if _float(plan.get("stop_loss_pct")) else "session_default",
            "categories": {**categories(merged, context["companies"].get(ticker, {}), context["petros"].get(ticker, {}),
                                        preopen, context["market_state"], session),
                           **(context["features"](ticker, session) if context.get("features") else {}),
                           # the 09:32 recheck at the open (owner 2026-10-22): restored / stays_watch / none
                           "open_recheck": str((merged.get("open_recheck") or {}).get("decision") or "none"),
                           # taken down at the previous session's pre-open check and a candidate again (the
                           # owner's watch priority, followed in shadow): after_filing / after_gap / no / unknown
                           "returned_after_demotion": returned_after_demotion(
                               context.get("previous_demoted"), (agent, ticker, playbook, direction),
                               str(merged.get("signal_verdict") or "").lower())}}


MILTOS_CHECKS = ("market_mood", "trigger", "participation", "momentum", "holding_now")
MILTOS_VALUES = ("trigger_feed", "volume_basis", "volume_x_average", "volume_x_last_bars", "volume_x_same_slot",
                 "same_slot_sessions", "rsi14_15m", "price_now", "surge_against", "iex_trigger", "iex_reason")


def miltos_confirmation(opening: dict[str, Any]) -> dict[str, Any] | None:
    """Miltos's last view of an approved idea, as he left it on the trader's opening (owner 2026-12-10,
    PRE_RUN_BREAKOUT_CONFIRMATION_REVIEW s.5 C): for a trade the check that let it in, for an idea that did not
    enter the one that held it back at the end of the session. Only the decision and its values (no raw bars). An
    opening Miltos never judged stays unknown (None). A swing long entered at the open without Miltos (entry_mode
    "open", RULES_REVIEW s.33, from 2026-12-21) is kept with ``judged_by_miltos`` False and ``confirmed`` unknown: it
    is not his confirmation and must stay out of any measure of his checks. Such an entry keeps the owner's market
    rule (held back while SPY is >= 1.5 ATR against it, sent later by Miltos without the 15-minute candle):
    ``waited_on_market_mood`` says whether it waited, so the rule's cost or gain is measured (owner 2026-12-11)."""
    if not any(opening.get(k) is not None for k in ("entry_status", "entry_trigger_reason", "confirmation_checks")):
        return None
    mode = opening.get("entry_mode")
    if str(mode or "").lower() == "open":
        return {"status": opening.get("entry_status"), "entry_mode": "open", "judged_by_miltos": False,
                "confirmed": None, "reason": opening.get("entry_trigger_reason"), "timeframe": None, "checks": {},
                "failed": [], "unknown": [], "latest_bar_t": None, "activated_at": opening.get("miltos_activated_at"),
                # owner 2026-12-11: whether it waited for the market (the rule kept at the open; Miltos sent it
                # later); None on a record from before the flag
                "waited_on_market_mood": (opening.get("waited_on_market_mood")
                                          if isinstance(opening.get("waited_on_market_mood"), bool) else None),
                # owner 2026-12-11: SPY's move in ATR units the market rule saw at the open, and when Miltos sent a
                # held-back entry; None when unknown or on an older record, never 0
                "market_move_atr": _signed(opening.get("market_move_atr")),
                "market_move_atr_at_send": _signed(opening.get("market_move_atr_at_send"))}
    raw = opening.get("confirmation_checks") if isinstance(opening.get("confirmation_checks"), dict) else {}
    checks = {k: raw[k] for k in (*MILTOS_CHECKS, *MILTOS_VALUES) if k in raw}
    judged = [k for k in MILTOS_CHECKS if k in raw]
    latest = opening.get("latest_bar") if isinstance(opening.get("latest_bar"), dict) else {}
    return {"status": opening.get("entry_status"), "entry_mode": mode, "judged_by_miltos": True,
            "confirmed": opening.get("entry_trigger_confirmed"),
            "reason": opening.get("entry_trigger_reason"), "timeframe": opening.get("entry_timeframe"),
            "checks": checks, "failed": [k for k in judged if raw[k] is False],
            "unknown": [k for k in judged if raw[k] is None], "latest_bar_t": latest.get("t"),
            "activated_at": opening.get("miltos_activated_at")}


def previous_demotions(out: Path, session: date) -> dict[tuple[str, str, str, str], str] | None:
    """The take-downs of the last pre-open check before ``session`` (history file), with their kind; None when
    there is no earlier check to compare with."""
    folder = out / "preopen" / "history"
    files = sorted(p for p in folder.glob("preopen_check_*.json") if p.stem[-8:] < session.strftime("%Y%m%d")) \
        if folder.is_dir() else []
    if not files:
        return None
    report = _load(files[-1])
    out_map: dict[tuple[str, str, str, str], str] = {}
    for r in report.get("rows") or []:
        if r.get("decision") == "demoted_to_watch":
            reasons = " ".join(r.get("demote_reasons") or [])
            out_map[(r.get("agent"), str(r.get("ticker") or "").upper(), r.get("playbook"), r.get("direction"))] = \
                "after_filing" if "SEC event" in reasons else "after_gap"
    return out_map


def returned_after_demotion(previous: dict[tuple[str, str, str, str], str] | None,
                            key: tuple[str, str, str, str], verdict: str) -> str:
    if previous is None:
        return "unknown"
    return previous.get(key, "no") if verdict == "candidate" else "no"


def build_records(out: Path, session: date, *, orders: Orders | None = None) -> list[dict[str, Any]]:
    """All records of one session from the output files (``orders``: Alpaca closed orders, used only for gaps)."""
    koulis = _load(out / "koulis_order_intents_latest.json")
    preopen_report = _load(out / "preopen" / "preopen_check_latest.json")
    traded = _ny_date(koulis.get("generated_at")) == session
    checked = _ny_date(preopen_report.get("checked_at")) == session
    if not traded and not checked:
        return []  # no session that day: nothing to record, nothing invented
    if not traded:
        koulis = {"run_id": preopen_report.get("nightly_run_id")}  # checked but no orders: shadow records only
    run = _load(out / "trader_paper_trading_run_latest.json")
    risk = run.get("risk_settings") or {}
    rule = str(risk.get("holding_period_rule") or "same_day_flat")
    stop, take = _float(risk.get("stop_loss_pct")), _float(risk.get("take_profit_pct"))
    preopen = {}
    if checked:
        for r in preopen_report.get("rows") or []:
            preopen[(r.get("agent"), str(r.get("ticker") or "").upper(), r.get("playbook"), r.get("direction"))] = {
                "decision": r.get("decision"), "gap_pct": r.get("gap_pct"), "reasons": r.get("demote_reasons") or []}
    macro = _load(out / "macro_environment_latest.json")
    reading = _load(out / "market_state_latest.json")
    signals: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for agent in AGENTS:  # the checked trader rows: every candidate, with its own fields for the tags
        payload = _load(out / "preopen" / f"{agent}_strategy_preopen_latest.json") if checked else {}
        for row in payload.get("results") or []:
            if isinstance(row, dict) and str(row.get("signal_verdict") or "").lower() in {"candidate", "watch"}:
                signals[(agent, str(row.get("ticker") or "").upper(), str(row.get("playbook_name") or ""),
                         str(row.get("trade_direction") or "").lower())] = row
    giannis = _load(out / "giannis_rule_based_latest.json")
    # code review 2026-12-11: v2 is a percentile inside the run's cross-section, so a band is kept only from a run
    # known not to be the fallback (last good shortlist + held positions: another population, P2-CB2); a run that
    # cannot be told stays unknown
    v2_run = giannis.get("run_id")
    v2_comparable = bool(v2_run) and v2_run != _load(out / "fallback_research_latest.json").get("run_id")
    companies = {str(r.get("ticker") or "").upper(): (r if v2_comparable else
                                                     {k: v for k, v in r.items() if k != "giannis_v2"})
                 for r in giannis.get("results") or [] if isinstance(r, dict)}
    petros = {str(r.get("ticker") or "").upper(): r for r in
              _load(out / "petros_review_latest.json").get("results") or [] if isinstance(r, dict)}
    context = {"holding_class": HOLDING_CLASS.get(rule, rule), "run_id": koulis.get("run_id"),
               "market_state": (macro.get("market") or {}).get("state"), "preopen": preopen,
               "market_reading": {k: reading.get(k) for k in ("session", "trend", "mood", "participation", "appetite",
                                                               "rewards")} if reading else None,
               "signals": signals, "companies": companies, "petros": petros,
               "default_stop": stop or 0.03, "default_take": take or 0.06,
               "features": feature_registry.load(out),  # every registered data source adds its tags
               "previous_demoted": previous_demotions(out, session)}

    openings: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for agent in AGENTS:
        for o in _load(out / f"{agent}_paper_trades_latest.json").get("openings") or []:
            openings[(agent, str(o.get("ticker") or "").upper(), str(o.get("playbook_name") or ""),
                      str(o.get("trade_direction") or "").lower())] = o
    closing = close_actions(out, session)
    closes: dict[tuple[str, str], dict[str, Any]] = {}
    for action in closing:
        key = (str(action.get("agent") or ""), str(action.get("ticker") or "").upper())
        if not action.get("last_cycle") or key not in closes:
            closes[key] = action

    broker: list[dict[str, Any]] | None = None
    records: list[dict[str, Any]] = []
    for intent in koulis.get("approved_intents") or []:
        agent = str(intent.get("agent") or "")
        key = (agent, str(intent.get("ticker") or "").upper(), str(intent.get("playbook_name") or ""),
               str(intent.get("trade_direction") or "").lower())
        opening = openings.get(key) or {}
        status = str(opening.get("order_status") or "").lower()
        if status != "filled":
            record = _base(session, "approved_not_entered", agent, intent, context)
            record.update({"order_status": status or None, "notional_usd": intent.get("notional_usd"),
                           "miltos_confirmation": miltos_confirmation(opening)})
            records.append(record)
            continue
        record = _base(session, "trade", agent, intent, context)
        record["miltos_confirmation"] = miltos_confirmation(opening)
        entry_price, entry_at = _fill(opening.get("refreshed_order_response"))
        if entry_price is None:
            entry_price, entry_at = _fill(opening.get("order_response"))
        close = closes.get((agent, key[1])) or {}
        order_ids = closing_order_ids(closing, agent, key[1], entry_at)
        exit_price, exit_at = _payload_fill(close.get("refreshed_response_payload"))
        exit_id = (_close_order_id(close) if exit_price else None) or (order_ids[-1] if order_ids else None)
        if (entry_price is None or exit_price is None) and orders is not None:
            if broker is None:
                try:
                    broker = orders(session)
                except Exception:  # noqa: BLE001 - the broker read is optional; gaps stay unknown
                    broker = []
            side_in, side_out = ("buy", "sell") if key[3] == "long" else ("sell", "buy")
            for order in broker:
                if str(order.get("symbol") or "").upper() != key[1] or str(order.get("status")) != "filled":
                    continue
                if entry_price is None and order.get("side") == side_in:
                    entry_price, entry_at = _fill(order)
                elif exit_price is None and order.get("side") == side_out and not _before(order.get("filled_at"), entry_at):
                    exit_price, exit_at = _fill(order)
                    exit_id = str(order["id"]) if order.get("id") else exit_id
        sign = 1.0 if key[3] == "long" else -1.0
        plpc = close.get("position_plpc")
        result = (round(sign * (exit_price / entry_price - 1) * 100, 3) if entry_price and exit_price
                  else None if plpc is None else round(float(plpc) * 100, 3))
        reason, inferred = (exit_reason(close.get("decision_reason")), False) if close else ("unknown", False)
        if reason == "unknown" and result is not None:  # exit read from the broker only: infer it from the limits
            if stop is not None and result <= -0.9 * stop * 100:
                reason, inferred = "stop_loss", True
            elif take is not None and result >= 0.9 * take * 100:
                reason, inferred = "take_profit", True
        record.update({"notional_usd": intent.get("notional_usd"), "entry_price": entry_price, "entry_at": entry_at,
                       "exit_price": exit_price, "exit_at": exit_at, "exit_reason": reason,
                       "exit_reason_inferred": inferred, "result_pct": result, "complete": result is not None,
                       # owner 2026-11-13: every result says what it was measured at; one still at the decision
                       # carries its closing order so it is settled when the fill is read (apply_exit_fills)
                       "result_basis": "fill" if entry_price and exit_price else None if result is None else "decision",
                       "exit_order_id": exit_id, "exit_order_ids": order_ids})
        plan = opening.get("paper_trade_plan") if isinstance(opening.get("paper_trade_plan"), dict) else {}
        horizon = plan.get("holding_horizon") if plan.get("holding_period_rule") == holding_horizon.RULE else None
        if horizon and holding_horizon.valid(horizon):
            # held on its agent's horizon: completed later, on the session it closes in (complete_held)
            record["holding_horizon_sessions"] = horizon["sessions"]
            record["holding_class"] = holding_horizon.rules_class(horizon["sessions"])
            if not close:
                record.update({"exit_price": None, "exit_at": None, "exit_reason": "held_on_horizon",
                               "exit_reason_inferred": False, "result_pct": None, "complete": False,
                               "result_basis": None, "exit_order_id": None, "exit_order_ids": []})
        records.append(record)

    # Shadow candidates: every candidate the traders kept after the pre-open check, traded or not. What it would
    # have done (open to close) is filled later; ~400 a day instead of ~6 trades, so learning has data in days.
    shadows = []
    for (agent, _ticker, _playbook, _direction), row in signals.items():
        if str(row.get("signal_verdict") or "").lower() == "candidate" and row.get("execution_eligible") is True:
            shadows.append(_base(session, "shadow_candidate", agent, row, context))
    groups: dict[tuple[str, str, str], list[float]] = {}
    for record in shadows:  # standing inside the strategy, as Koulis computes it (mid-rank percentile)
        if record["signal_score"] is not None:
            groups.setdefault((record["agent"], record["playbook"], record["direction"]), []).append(record["signal_score"])
    for record in shadows:
        scores = groups.get((record["agent"], record["playbook"], record["direction"]))
        if record["signal_score"] is None or not scores:
            continue
        below = sum(1 for s in scores if s < record["signal_score"])
        equal = sum(1 for s in scores if s == record["signal_score"])
        rank = round((below + 0.5 * equal) / len(scores), 4)
        record["strategy_rank_pct"] = rank
        record["categories"]["standing"] = "top_10pct" if rank >= 0.9 else "top_25pct" if rank >= 0.75 else "rest"
    records += shadows
    # owner 2026-11-16: the candidates the fundamental filter took the entry from are measured like the shadow
    # candidates, so the filter is judged out of sample by what they would have done (paper_learning.py)
    for (agent, _ticker, _playbook, _direction), row in signals.items():
        tag = row.get("fundamental_filter") or {}
        if (str(row.get("signal_verdict") or "").lower() == "candidate" and tag.get("blocked")
                and tag.get("eligible_before") is True):
            record = _base(session, "filter_blocked", agent, row, context)
            record["block_reason"] = tag.get("reason")
            records.append(record)
    for (agent, ticker, playbook, direction), view in preopen.items():
        recheck = (signals.get((agent, ticker, playbook, direction)) or {}).get("open_recheck") or {}
        if view.get("decision") == "demoted_to_watch" and not (
                recheck.get("decision") == "restored"
                and str((signals.get((agent, ticker, playbook, direction)) or {}).get("signal_verdict")) == "candidate"):
            # an idea the recheck at the open gave back to the traders is a candidate (or a trade), not a take-down
            records.append(_base(session, "preopen_demoted", agent, {"ticker": ticker, "playbook_name": playbook,
                                                                      "trade_direction": direction}, context))
    left = [b for b in koulis.get("blocked_intents") or []
            if b.get("block_reason") in {"portfolio_order_limit", "portfolio_strategy_limit"}]
    # best standing first; a missing standing or score sorts last (it is not read as a value)
    left.sort(key=lambda b: (b.get("strategy_rank_pct") is None, -(b.get("strategy_rank_pct") or 0.0),
                             b.get("signal_score") is None, -(b.get("signal_score") or 0.0)))
    # owner 2026-11-04: every proposal the market's state kept out is measured, so the filter's cost or saving shows
    against = [b for b in koulis.get("blocked_intents") or [] if b.get("block_reason") == "market_state_against"]
    for item in left[:LEFT_OUT_KEPT] + against:
        record = _base(session, "koulis_left_out", str(item.get("agent") or ""), item, context)
        record["block_reason"] = item.get("block_reason")
        records.append(record)
    return records


def complete_held(conn: sqlite3.Connection, closed_log: Path) -> int:
    """Complete the trades held on their agent's horizon from the registry's closed log
    (data/paper_positions_closed.jsonl, alpaca_multi_day_monitor.py): result at the close decision, the exit rule
    and how long it was held. A position that left the account without a decision (``not_in_account``) has no
    known result and stays incomplete."""
    if not closed_log.is_file():
        return 0
    completed = 0
    for line in closed_log.read_text(encoding="utf-8").splitlines():
        try:
            closed = json.loads(line)
            opened = date.fromisoformat(str(closed["opened_session"]))
        except (ValueError, KeyError):
            continue
        plpc = closed.get("exit_plpc")
        if plpc is None:
            continue
        rid = record_id(opened, "trade", str(closed.get("agent") or ""), str(closed.get("symbol") or "").upper(),
                        str(closed.get("playbook") or ""), str(closed.get("direction") or ""))
        row = conn.execute("SELECT complete, record_json FROM paper_trade_ledger WHERE record_id=?", (rid,)).fetchone()
        if row is None or row[0]:
            continue
        record = json.loads(row[1])
        record.update({"exit_at": closed.get("closed_at"), "exit_reason": str(closed.get("close_reason")),
                       "exit_reason_inferred": False, "result_pct": round(float(plpc) * 100, 3),
                       "exit_session": str(_ny_date(closed.get("closed_at")) or ""), "complete": True})
        completed += store(conn, [record])["completed"]
    return completed


TERMINAL_ORDER = frozenset({"filled", "canceled", "expired", "rejected"})
FILL_READ_ERRORS_MAX = 3  # the broker does not answer: stop, the rest is tried on the next run


def _closed_rows(closed_log: Path) -> list[dict[str, Any]]:
    if not closed_log.is_file():
        return []
    rows = []
    for line in closed_log.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("exit_order_id"):
            rows.append(row)
    return rows


def _ensure_fill_table(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS paper_exit_fills (exit_order_id TEXT PRIMARY KEY, symbol TEXT NOT NULL,"
                 " status TEXT NOT NULL, filled_avg_price REAL, filled_qty REAL, filled_at TEXT, read_at TEXT NOT NULL)")


def session_exit_orders(out: Path, session: date) -> list[dict[str, Any]]:
    """The closing orders of the session's own monitors (positions opened and closed the same day are not in the
    registry's closed log): order id and symbol, from the day journal and the monitors' last cycle."""
    found = {i: {"exit_order_id": i, "symbol": a.get("ticker")} for a in close_actions(out, session)
             if (i := _close_order_id(a))}
    return list(found.values())


LATE_CLOSE_DAYS = 7  # a close still open after this is not settled by itself: the result stays at the decision


def _leftover_orders(out: Path) -> tuple[date | None, dict[str, dict[str, Any]]]:
    """The morning preflight's closes of the positions left open by an earlier session: its New York date and, per
    symbol, the order already queued or the one it sent."""
    report = _load(out / "alpaca_preflight_leftovers_latest.json")
    found: dict[str, dict[str, Any]] = {}
    for action in report.get("actions") or []:
        if not isinstance(action, dict):
            continue
        response = action.get("response") if isinstance(action.get("response"), dict) else {}
        order_id, side = ((action.get("order_id"), action.get("side")) if action.get("type") == "close_already_queued"
                          else (response.get("id"), response.get("side")) if action.get("type") == "close_position"
                          else (None, None))
        if order_id:
            found[str(action.get("symbol") or "").upper()] = {"id": str(order_id), "side": side}
    return _ny_date(report.get("run_timestamp")), found


def _awaits_fill(record: dict[str, Any]) -> bool:
    """Closed but measured at the decision, or a same-day trade whose session ended without a close. A trade still
    held on its horizon is completed by its own monitor's closed log."""
    if record.get("complete"):
        return record.get("result_basis") == "decision"
    return not record.get("holding_horizon_sessions") and record.get("result_pct") is None


def _rewrite(conn: sqlite3.Connection, record: dict[str, Any]) -> None:
    conn.execute("UPDATE paper_trade_ledger SET complete=?, record_json=?, recorded_at=? WHERE record_id=?",
                 (1 if record.get("complete") else 0, json.dumps(record, ensure_ascii=False, sort_keys=True),
                  datetime.now().astimezone().isoformat(), record["record_id"]))


def attach_closing_orders(conn: sqlite3.Connection, out: Path, today: date) -> list[dict[str, Any]]:
    """The orders to read for the trades of the last days not yet measured at a fill, kept on their records: the ones
    their session's monitors sent, and the morning preflight's close of a position left open. A leftover is the last
    trade of its symbol before that morning. Only ids are written here, never a price."""
    trades = [json.loads(r[0]) for r in conn.execute("SELECT record_json FROM paper_trade_ledger WHERE kind='trade'")]
    morning, leftovers = _leftover_orders(out)
    last: dict[str, str] = {}
    for record in trades:
        if morning and record["session_date"] < morning.isoformat():
            ticker = str(record.get("ticker") or "").upper()
            last[ticker] = max(last.get(ticker, ""), record["session_date"])
    pending: list[dict[str, Any]] = []
    for record in trades:
        ended = date.fromisoformat(str(record.get("exit_session") or record["session_date"]))
        if not _awaits_fill(record) or not 0 <= (today - ended).days <= LATE_CLOSE_DAYS:
            continue
        ticker = str(record.get("ticker") or "").upper()
        ids = list(record.get("exit_order_ids") or ([record["exit_order_id"]] if record.get("exit_order_id") else []))
        if not record.get("holding_horizon_sessions"):
            ids += closing_order_ids(close_actions(out, ended), str(record.get("agent") or ""), ticker, record.get("entry_at"))
        order = leftovers.get(ticker)
        if (order and morning and ended < morning <= today and last.get(ticker) == record["session_date"]
                and order["side"] in (None, "sell" if record.get("direction") == "long" else "buy")):
            ids.append(order["id"])
        ids = list(dict.fromkeys(ids))
        if ids and ids != record.get("exit_order_ids"):
            record.update({"exit_order_ids": ids, "exit_order_id": ids[-1]})
            _rewrite(conn, record)
        pending += [{"exit_order_id": i, "symbol": ticker, "session": ended.isoformat()} for i in ids]
    conn.commit()
    return pending


def _settled_fill(record: dict[str, Any], fills: dict[str, tuple]) -> dict[str, Any] | None:
    """What the record's closing orders really got, or None while that is not known: every order must have been read,
    one must have filled, and parts filled by an order that then ended count by their quantity."""
    ids = record.get("exit_order_ids") or ([record["exit_order_id"]] if record.get("exit_order_id") else [])
    rows = [(i, *fills[i]) for i in ids if i in fills]
    if not ids or len(rows) != len(ids):
        return None
    rows = [r for r in rows if r[2] and not _before(r[4], record.get("entry_at"))]
    filled = [r for r in rows if r[1] == "filled"]
    if not filled:
        return None
    if len(rows) == 1:
        price = rows[0][2]
    elif all(r[3] for r in rows):
        price = round(sum(r[2] * r[3] for r in rows) / sum(r[3] for r in rows), 6)
    else:
        return None
    order_id, _, _, _, filled_at = filled[-1]
    return {"exit_order_id": order_id, "exit_price": price, "exit_at": filled_at}


def record_exit_fills(conn: sqlite3.Connection, closed_log: Path, order: Callable[[str], dict[str, Any]],
                      extra: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """What each exit of a position held over several sessions really got (owner 2026-11-07). The closed log keeps the
    position's % at the close decision and the order's answer at sending (``pending_new``, no price). Each order is
    read once it is final; one not final or not readable stays pending, never a price. Read-only, no order is sent;
    the ledger's results are not rewritten."""
    _ensure_fill_table(conn)
    known = {r[0] for r in conn.execute("SELECT exit_order_id FROM paper_exit_fills").fetchall()}
    counts, errors = {"read": 0, "not_final": 0, "unreadable": 0}, 0
    for row in _closed_rows(closed_log) + list(extra or []):
        order_id = str(row["exit_order_id"])
        if order_id in known:
            continue
        known.add(order_id)
        try:
            answer = order(order_id)
        except Exception:  # noqa: BLE001 - the broker read is optional: pending, tried again on the next run
            counts["unreadable"] += 1
            errors += 1
            if errors >= FILL_READ_ERRORS_MAX:
                break
            continue
        errors = 0
        status = str(answer.get("status") or "")
        if status not in TERMINAL_ORDER:
            counts["not_final"] += 1
            continue
        price, filled_at = _fill(answer)
        conn.execute("INSERT INTO paper_exit_fills VALUES (?,?,?,?,?,?,?)",
                     (order_id, str(row.get("symbol") or "").upper(), status, price, _float(answer.get("filled_qty")),
                      filled_at, datetime.now().astimezone().isoformat()))
        counts["read"] += 1
    conn.commit()
    return counts


def apply_exit_fills(conn: sqlite3.Connection, closed_log: Path) -> int:
    """Owner 2026-11-13: the result of a trade held over several sessions is the one at its real fill. Each complete
    record whose closing order has been read is settled once: with a fill price, ``result_pct`` becomes the result
    at the fill and the result at the decision is kept beside it; an order that ended without a fill, or a record
    without an entry price, keeps the result at the decision and says so. An order not read yet waits."""
    _ensure_fill_table(conn)
    fills = {r[0]: tuple(r[1:]) for r in conn.execute(
        "SELECT exit_order_id, status, filled_avg_price, filled_qty, filled_at FROM paper_exit_fills")}
    corrected = 0
    for closed in _closed_rows(closed_log):
        order_id = str(closed["exit_order_id"])
        if order_id not in fills:
            continue
        try:
            opened = date.fromisoformat(str(closed["opened_session"]))
        except (ValueError, KeyError):
            continue
        direction = str(closed.get("direction") or "")
        rid = record_id(opened, "trade", str(closed.get("agent") or ""), str(closed.get("symbol") or "").upper(),
                        str(closed.get("playbook") or ""), direction)
        row = conn.execute("SELECT record_json FROM paper_trade_ledger WHERE record_id=? AND complete=1", (rid,)).fetchone()
        if row is None:
            continue
        record = json.loads(row[0])
        if record.get("result_basis") is not None or record.get("result_pct") is None:
            continue
        status, fill = fills[order_id][:2]
        record.update({"exit_order_id": order_id, "exit_order_ids": [order_id]})
        entry = _float(record.get("entry_price")) or _float(closed.get("entry_price"))
        if status == "filled" and fill and entry and direction in ("long", "short"):
            sign = 1.0 if direction == "long" else -1.0
            record.update({"result_at_decision_pct": record["result_pct"], "exit_price": fill, "result_basis": "fill",
                           "result_pct": round(sign * (fill / entry - 1) * 100, 3)})
        else:
            record.update({"result_at_decision_pct": record["result_pct"], "result_basis": "decision"})
        conn.execute("UPDATE paper_trade_ledger SET record_json=?, recorded_at=? WHERE record_id=?",
                     (json.dumps(record, ensure_ascii=False, sort_keys=True), datetime.now().astimezone().isoformat(), rid))
        corrected += 1
    # a trade whose closing order had not filled when it was recorded (or ended unfilled and another one closed it)
    for (payload,) in conn.execute("SELECT record_json FROM paper_trade_ledger WHERE kind='trade'").fetchall():
        record = json.loads(payload)
        entry, direction = _float(record.get("entry_price")), str(record.get("direction") or "")
        if not _awaits_fill(record) or not entry or direction not in ("long", "short"):
            continue
        settled = _settled_fill(record, fills)
        if settled is None:
            continue
        sign = 1.0 if direction == "long" else -1.0
        at_decision = record.get("result_at_decision_pct", record.get("result_pct"))
        record.update({**settled, "exit_at": settled["exit_at"] or record.get("exit_at"),
                       "result_at_decision_pct": at_decision, "result_basis": "fill", "complete": True,
                       "result_pct": round(sign * (settled["exit_price"] / entry - 1) * 100, 3)})
        session = _ny_date(settled["exit_at"])
        if session:  # the session it really closed in: SPY is compared over the same window (attach_held_spy)
            record["exit_session"] = session.isoformat()
            if (record.get("exit_reason") == "unknown" and not record.get("holding_horizon_sessions")
                    and record["exit_session"] > record["session_date"]):  # nothing had decided to close it that day
                record["exit_reason"] = LATE_CLOSE
        _rewrite(conn, record)
        corrected += 1
    conn.commit()
    return corrected


def late_closes(conn: sqlite3.Connection) -> dict[str, tuple[float, str | None]]:
    """Closing order that ended unfilled -> the real exit price and session of the position it was sent for, once
    another order closed it. The registry's closed log keeps only the first order, so its readers look here."""
    found: dict[str, tuple[float, str | None]] = {}
    try:
        rows = conn.execute("SELECT record_json FROM paper_trade_ledger WHERE kind='trade'").fetchall()
    except sqlite3.OperationalError:  # no ledger yet: nothing closed late
        return found
    for (payload,) in rows:
        record = json.loads(payload)
        if record.get("result_basis") == "fill" and record.get("exit_price"):
            for order_id in record.get("exit_order_ids") or []:
                if order_id != record.get("exit_order_id"):
                    found[str(order_id)] = (record["exit_price"], record.get("exit_session"))
    return found


def exit_fill_summary(conn: sqlite3.Connection, closed_log: Path) -> dict[str, Any]:
    """The result at the decision against the result at the real fill, overall and by exit rule. Negative difference:
    the fill was worse than the decision showed. An exit without a fill, entry price or % is counted, never averaged."""
    _ensure_fill_table(conn)
    fills = {r[0]: r for r in conn.execute("SELECT exit_order_id, status, filled_avg_price FROM paper_exit_fills")}
    fills.update({i: (i, "filled", price) for i, (price, _) in late_closes(conn).items()})
    groups: dict[str, list[tuple[float, float]]] = {}
    pending = not_filled = no_comparison = 0
    for row in _closed_rows(closed_log):
        fill = fills.get(str(row["exit_order_id"]))
        if fill is None:
            pending += 1
            continue
        if fill[2] is None:
            not_filled += 1
            continue
        entry = _float(row.get("entry_price"))
        try:
            plpc = float(row.get("exit_plpc"))  # a loss is negative: _float would read it as unknown
        except (TypeError, ValueError):
            plpc = None
        if not entry or plpc is None or plpc != plpc or row.get("direction") not in ("long", "short"):
            no_comparison += 1
            continue
        sign = 1.0 if row["direction"] == "long" else -1.0
        pair = (plpc * 100, sign * (fill[2] / entry - 1) * 100)
        groups.setdefault("all", []).append(pair)
        groups.setdefault(str(row.get("close_reason")), []).append(pair)

    def cell(pairs: list[tuple[float, float]]) -> dict[str, Any]:
        n = len(pairs)
        decision, real = sum(p[0] for p in pairs) / n, sum(p[1] for p in pairs) / n
        return {"exits": n, "mean_at_decision_pct": round(decision, 3), "mean_at_fill_pct": round(real, 3),
                "mean_difference_pct": round(real - decision, 3),
                "worst_difference_pct": round(min(p[1] - p[0] for p in pairs), 3)}
    summary = {name: cell(pairs) for name, pairs in groups.items()}
    return {"schema": "ecosystem.exit_fills.v1", "overall": summary.pop("all", None), "by_exit_rule": summary,
            "pending": pending, "not_filled": not_filled, "no_comparison": no_comparison}


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS paper_trade_ledger (record_id TEXT PRIMARY KEY, session_date TEXT NOT NULL,"
                 " kind TEXT NOT NULL, complete INTEGER NOT NULL, record_json TEXT NOT NULL, recorded_at TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS paper_counterfactuals (record_id TEXT PRIMARY KEY, open_close_pct REAL,"
                 " spy_open_close_pct REAL, computed_at TEXT NOT NULL)")
    return conn


def session_release(root: Path, session: date, *, now: datetime | None = None) -> dict[str, Any]:
    """The release the session ran under (owner 2026-11-18, ``release_guard``): Jarvis's snapshots before the session,
    checked against the files as they are now, after it. A change on the day leaves the id unknown, never guessed."""
    import release_guard

    try:
        current = release_guard.fingerprint(root)
    except (OSError, ValueError):
        return {"release_id": None, "basis": "unknown"}
    now = now or datetime.now(timezone.utc)
    log = release_guard.read_log(root) + [{"at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
                                            "release_id": current["release_id"]}]
    return release_guard.for_session(log, session)


def stamp_release(records: list[dict[str, Any]], release: dict[str, Any]) -> None:
    """Every record carries the release it was made under; one already stamped keeps its own."""
    for record in records:
        record.setdefault("release_id", release.get("release_id"))
        record.setdefault("release_basis", release.get("basis"))


def store(conn: sqlite3.Connection, records: list[dict[str, Any]]) -> dict[str, int]:
    """Insert new records; complete an incomplete one; never rewrite a complete one."""
    counts = {"inserted": 0, "completed": 0, "kept": 0}
    stamp = datetime.now().astimezone().isoformat()
    for record in records:
        complete = 1 if record.get("kind") != "trade" or record.get("complete") else 0
        row = conn.execute("SELECT complete FROM paper_trade_ledger WHERE record_id=?", (record["record_id"],)).fetchone()
        payload = json.dumps(record, ensure_ascii=False, sort_keys=True)
        if row is None:
            conn.execute("INSERT INTO paper_trade_ledger VALUES (?,?,?,?,?,?)", (
                record["record_id"], record["session_date"], record["kind"], complete, payload, stamp))
            counts["inserted"] += 1
        elif row[0] == 0 and complete:
            conn.execute("UPDATE paper_trade_ledger SET complete=1, record_json=?, recorded_at=? WHERE record_id=?",
                         (payload, stamp, record["record_id"]))
            counts["completed"] += 1
        else:
            counts["kept"] += 1
    conn.commit()
    return counts


def load(conn: sqlite3.Connection, since: date | None = None, until: date | None = None) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT record_json FROM paper_trade_ledger ORDER BY session_date, record_id").fetchall()
    records = [json.loads(r[0]) for r in rows]
    return [r for r in records if (since is None or r["session_date"] >= since.isoformat())
            and (until is None or r["session_date"] <= until.isoformat())]


def alpaca_closed_orders(key_id: str, secret: str) -> Orders:
    """Read-only: the paper account's closed orders of one session (no order is ever sent)."""
    from urllib import parse, request

    def fetch(session: date) -> list[dict[str, Any]]:
        query = parse.urlencode({"status": "closed", "after": f"{session.isoformat()}T00:00:00Z",
                                 "until": f"{session.isoformat()}T23:59:59Z", "limit": 500, "direction": "asc"})
        req = request.Request(f"https://paper-api.alpaca.markets/v2/orders?{query}",
                              headers={"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret,
                                       "Accept": "application/json"})
        with request.urlopen(req, timeout=20) as response:
            payload = json.loads(response.read() or b"[]")
        return payload if isinstance(payload, list) else []
    return fetch


def alpaca_order(key_id: str, secret: str) -> Callable[[str], dict[str, Any]]:
    """Read-only: one order of the paper account by its id (no order is ever sent)."""
    from urllib import parse, request

    def fetch(order_id: str) -> dict[str, Any]:
        req = request.Request(f"https://paper-api.alpaca.markets/v2/orders/{parse.quote(order_id, safe='')}",
                              headers={"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret,
                                       "Accept": "application/json"})
        with request.urlopen(req, timeout=20) as response:
            payload = json.loads(response.read() or b"{}")
        return payload if isinstance(payload, dict) else {}
    return fetch


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--session", help="New York date YYYY-MM-DD (default: today in New York)")
    args = parser.parse_args(argv)
    session = date.fromisoformat(args.session) if args.session else datetime.now(NEW_YORK).date()
    from research_workflow_orchestrator import load_env

    load_env(args.root / ".env")  # Alpaca keys, never printed
    key_id, secret = os.getenv("ALPACA_API_KEY_ID", "").strip(), os.getenv("ALPACA_API_SECRET_KEY", "").strip()
    orders = alpaca_closed_orders(key_id, secret) if key_id and secret else None
    records = build_records(args.root / "output", session, orders=orders)
    stamp_release(records, session_release(args.root, session))  # owner 2026-11-18 (RULES_REVIEW section 14)
    with connect(args.root / "data" / "paper_learning.db") as conn:
        counts = store(conn, records)
        closed_log = args.root / "data" / "paper_positions_closed.jsonl"
        counts["held_completed"] = complete_held(conn, closed_log)
        waiting = attach_closing_orders(conn, args.root / "output", session)
        if key_id and secret:
            counts["exit_fills"] = record_exit_fills(conn, closed_log, alpaca_order(key_id, secret),
                                                     waiting + session_exit_orders(args.root / "output", session))
        counts["results_at_fill"] = apply_exit_fills(conn, closed_log)
        fills = exit_fill_summary(conn, closed_log)
    folder = args.root / "output" / "paper_learning"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "exit_fills_latest.json").write_text(json.dumps(fills, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.session:  # tonight's report was written before the fills were read: the same report, at the fills
        try:
            import paper_session_report

            # the New York session, not the Athens date: after 00:00 Athens it is still that session's evening
            # (code review 2026-11-20)
            for day in sorted({w["session"] for w in waiting} - {session.isoformat()}):  # closed at a later open
                paper_session_report.refresh_closed(args.root, date.fromisoformat(day))
            counts["session_report"] = paper_session_report.refresh_closed(args.root, session)
        except Exception as exc:  # noqa: BLE001 - the report is a reading aid; the ledger's work stands
            counts["session_report"] = f"not refreshed: {type(exc).__name__}"
    print(json.dumps({"session": session.isoformat(), "records": len(records),
                      "by_kind": {k: sum(r["kind"] == k for r in records) for k in sorted({r["kind"] for r in records})},
                      **counts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
