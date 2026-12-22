"""Learning from real paper trades: evaluation, teaching, proposals and periodic reports (phases 2-5).

Owner's decision 2026-10-15. Reads the paper trade ledger (``paper_trade_ledger.py``) and:

* fills what each non-trade *would* have done (open to close of its session, in its direction) and SPY's move,
  from the price store; a session not stored yet stays unknown and is filled on a later run;
* evaluates each strategy (agent, playbook, direction), each holding class and market state: trades, days, wins,
  mean and median result, mean excess over SPY, share beating SPY with its Wilson lower bound. A group is judged
  only with at least ``MIN_TRADES`` trades from ``MIN_DAYS`` days; below that it says so instead of guessing;
* judges a held trade only once its planned window has passed (owner 2026-11-15): before that the early exits are
  mostly stops while the rest is still open. Immature trades are shown apart (closed early, still open with an
  estimate at the last close) and feed no judged figure, comparison or lesson;
* reads every record with the five-sided market reading of the night before (trend, mood, participation,
  appetite, rewards; ``market_state.py``), not the old four-state label (owner 2026-11-15);
* measures the held positions' stop in shadow, the live widening stop against the class-wide one
  (``stop_shadow.py``, owner 2026-11-15);
* compares live strategies with the five-year lab, and judges the control team from the counterfactuals: the
  pre-open check (demoted vs traded), Koulis (left out vs approved), Miltos (approved but not entered vs entered)
  and the monitors (exits by stop or take-profit vs holding to the close);
* keeps a live track record per strategy (shadow: nothing reads it to decide yet) and Sokratis's trade review;
* writes lesson *candidates* to the learning control plane when the evidence is sufficient. A candidate never
  changes anything: it is shown to the owner, followed in shadow, and only the owner promotes it;
* writes weekly (Saturday), monthly, quarterly and yearly reports.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import statistics
from typing import Any, Callable

import holding_horizon
from late_closes import closed_late
import holding_shadow as hs
import flip_shadow as fs
import gap_conflict_shadow as gc
import news_watch as nw
import preopen_recheck as pr
import profit_lock_shadow as pls
import reentry_shadow as rs
import stop_shadow as ss
import paper_trade_ledger as ledger
import strategy_tiers
import trading_clock

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "paper_learning"
MIN_TRADES = 30
MIN_DAYS = 10
MARGIN_PCT = 0.5          # a control-team proposal needs the other side better by at least this, in % per trade
RUBRIC = "paper-learning.v1"
PERIODS = ("week", "month", "quarter", "year")
VERDICT_GR = {"insufficient_sample": "ανεπαρκές δείγμα", "the other side did better": "η άλλη πλευρά πήγε καλύτερα",
              "the traded side did better": "τα trades πήγαν καλύτερα", "no clear difference": "καμία σαφής διαφορά"}

Prices = Callable[[str, date], tuple[float | None, float | None]]


def store_prices(directory: Path) -> Prices:
    """Open and close of one session from the price store, or (None, None)."""
    import price_history_store as phs

    cache: dict[str, Any] = {}

    def prices(ticker: str, session: date) -> tuple[float | None, float | None]:
        if ticker not in cache:
            cache[ticker] = phs.load(ticker, directory)
        frame = cache[ticker]
        if frame is None:
            return None, None
        rows = frame[frame.index.date == session]
        if rows.empty:
            return None, None
        return ledger._float(rows["Open"].iloc[0]), ledger._float(rows["Close"].iloc[0])
    return prices


def open_close(prices: Prices, ticker: str, session: date, direction: str = "long") -> float | None:
    opened, closed = prices(ticker, session)
    if opened is None or closed is None:
        return None
    return round((1.0 if direction == "long" else -1.0) * (closed / opened - 1) * 100, 3)


def fill_counterfactuals(conn: Any, records: list[dict[str, Any]], prices: Prices) -> int:
    """Open-to-close (in each record's direction) and SPY's open-to-close, once both are stored."""
    known = {r[0] for r in conn.execute("SELECT record_id FROM paper_counterfactuals").fetchall()}
    stamp, added = datetime.now(timezone.utc).isoformat(), 0
    for record in records:
        if record["record_id"] in known:
            continue
        session = date.fromisoformat(record["session_date"])
        own, spy = open_close(prices, record["ticker"], session, record["direction"]), open_close(prices, "SPY", session)
        if own is None or spy is None:
            continue  # not stored yet: tried again on a later run
        conn.execute("INSERT INTO paper_counterfactuals VALUES (?,?,?,?)", (record["record_id"], own, spy, stamp))
        added += 1
    conn.commit()
    return added


def fill_simulations(conn: Any, records: list[dict[str, Any]], bars: Any, *, stop: float = 0.03,
                     take: float = 0.06) -> int:
    """'Had we opened this position': our entry and exit rules replayed on the session's 15-minute bars
    (paper_simulation.py), once per record. A session without bars is tried again on a later run."""
    import paper_simulation as sim

    conn.execute("CREATE TABLE IF NOT EXISTS paper_simulations (record_id TEXT PRIMARY KEY, simulation_json TEXT NOT NULL,"
                 " spy_session_pct REAL, computed_at TEXT NOT NULL)")
    known = {r[0] for r in conn.execute("SELECT record_id FROM paper_simulations").fetchall()}
    pending: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        if record["record_id"] not in known:
            pending.setdefault(record["session_date"], []).append(record)
    stamp, added = datetime.now(timezone.utc).isoformat(), 0
    for day, items in pending.items():
        session = date.fromisoformat(day)
        try:
            table = bars(sorted({r["ticker"] for r in items} | {"SPY"}), session)
        except Exception as exc:  # noqa: BLE001 - no bars today: unknown, tried again later
            print(f"[LEARN] bars for {day} could not be read: {type(exc).__name__}", flush=True)
            continue
        spy = sim.spy_session(table.get("SPY") or [], session)
        for record in items:
            # each position's own limits (its trade plan, as the monitors apply them); the defaults only without one
            own_stop = record.get("stop_loss_pct") or stop
            own_take = record.get("take_profit_pct") or take
            result = sim.simulate(table.get(record["ticker"]) or [], session, record["direction"],
                                  stop=own_stop, take=own_take)
            if result is None or spy is None:
                continue
            conn.execute("INSERT INTO paper_simulations VALUES (?,?,?,?)",
                         (record["record_id"], json.dumps({**result, "stop": own_stop, "take": own_take}), spy, stamp))
            added += 1
    conn.commit()
    return added


def attach_held_spy(records: list[dict[str, Any]], prices: Prices) -> None:
    """A trade held on its agent's horizon is judged against SPY over the same window - the entry session's open to
    the exit session's close - not the entry session alone (owner 2026-10-23: the win rate decides what comes next).
    Unknown when either price is missing."""
    for record in records:
        exit_session = record.get("exit_session")
        if record.get("kind") != "trade" or not exit_session or exit_session == record.get("session_date"):
            continue
        opened, _ = prices("SPY", date.fromisoformat(record["session_date"]))
        _, closed = prices("SPY", date.fromisoformat(exit_session))
        record["spy_window_pct"] = (None if opened is None or closed is None
                                    else round((closed / opened - 1) * 100, 3))


MARKET_SIDES = ("trend", "mood", "participation", "appetite", "rewards")


def load_market_timeline(path: Path) -> dict[str, dict[str, Any]]:
    """Session -> the five-sided reading of the market (``market_state.py``'s review timeline, the last year)."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(row["session"]): row for row in payload.get("timeline") or []
            if isinstance(row, dict) and row.get("session")}


def attach_market_reading(records: list[dict[str, Any]], timeline: dict[str, dict[str, Any]]) -> None:
    """Each record read with the market as it stood the night before its session (owner 2026-11-15): the ledger's
    own ``market_state`` is the old four-state label, ``up_calm`` on every trade so far, so learning could not tell
    where a strategy works. The timeline's last session before the record's comes first (one definition for every
    record); the reading the record kept at the time stands in without a timeline. A side not known stays
    "unknown". The ledger record itself is not changed: these fields live only in the evaluation."""
    sessions = sorted(timeline)
    for record in records:
        before = [d for d in sessions if d < record["session_date"]]
        reading = timeline[before[-1]] if before else (record.get("market_reading") or {})
        values = {side: reading.get(side) if isinstance(reading.get(side), str) else "unknown" for side in MARKET_SIDES}
        record["market_reading_session"] = reading.get("session")
        for side, value in values.items():
            record[f"market_{side}"] = value
        record["market_trend_mood"] = f"{values['trend']} · {values['mood']}"
        if isinstance(record.get("categories"), dict):
            record["categories"] = {**record["categories"], **{f"market_{k}": v for k, v in values.items()}}


def maturity(record: dict[str, Any], as_of: date) -> str:
    """A trade is judged only once its planned window has passed (owner 2026-11-15). Before that, the positions of
    an entry cohort that closed early are mostly the ones a stop took out, while the rest are still open, so a
    mean of the closed ones alone is biased towards losses. A same-day trade, or one without a planned horizon, is
    mature at once; a held one when ``holding_horizon_sessions`` sessions have passed after its entry session."""
    horizon = record.get("holding_horizon_sessions")
    if record.get("kind") != "trade" or not isinstance(horizon, int) or horizon <= 1:
        return "mature"
    entry = date.fromisoformat(record["session_date"])
    return "mature" if trading_clock.sessions_after(entry, as_of) >= horizon else "immature"


def judged(record: dict[str, Any], as_of: date) -> bool:
    """Whether a trade's result says something about its strategy, its planned hold or the replay: mature, and not one
    no one closed (``late_close``: a same-day trade held a night by mistake). Those keep their result in the ledger
    and have their own line in the report (owner 2026-12-15)."""
    return not closed_late(record) and maturity(record, as_of) == "mature"


MARK_LOOKBACK_DAYS = 7


def attach_open_marks(records: list[dict[str, Any]], prices: Prices, as_of: date) -> None:
    """A trade still open (no result yet) marked at the latest stored close up to ``as_of`` in its direction: an
    estimate shown beside the immature trades, never a result and never mixed into the judged figures. The evening
    evaluation runs before the nightly stores that day's bar, so the mark may come from an earlier session, which is
    kept in ``open_mark_session``. Unknown without a price in the last ``MARK_LOOKBACK_DAYS`` days."""
    for record in records:
        if record.get("kind") != "trade" or record.get("result_pct") is not None:
            continue
        entry, close, marked = record.get("entry_price"), None, None
        for back in range(MARK_LOOKBACK_DAYS + 1):
            day = as_of - timedelta(days=back)
            _, close = prices(record.get("ticker") or "", day)
            if close is not None:
                marked = day
                break
        known = bool(entry) and close is not None
        record["open_mark_pct"] = (round((1.0 if record.get("direction") == "long" else -1.0) * (close / entry - 1) * 100, 3)
                                   if known else None)
        record["open_mark_session"] = marked.isoformat() if known and marked else None


def maturity_summary(trades: list[dict[str, Any]], as_of: date) -> dict[str, Any]:
    """The trades not judged yet, per holding class: closed early (with their mean, for information only) and still
    open (with the estimate at the last close)."""
    immature = [r for r in trades if maturity(r, as_of) == "immature"]
    classes: dict[str, Any] = {}
    for cls in sorted({str(r.get("holding_class")) for r in immature}):
        rows = [r for r in immature if str(r.get("holding_class")) == cls]
        closed = [r for r in rows if r.get("outcome_pct") is not None]
        still_open = [r for r in rows if r.get("outcome_pct") is None]
        marks = [r["open_mark_pct"] for r in still_open if r.get("open_mark_pct") is not None]
        classes[cls] = {"records": len(rows), "closed_early": len(closed),
                        "closed_early_mean_pct": round(statistics.fmean([r["outcome_pct"] for r in closed]), 3)
                        if closed else None,
                        "open": len(still_open), "open_marked": len(marks),
                        "open_mark_sessions": sorted({r["open_mark_session"] for r in still_open
                                                      if r.get("open_mark_session")}),
                        "open_mark_mean_pct": round(statistics.fmean(marks), 3) if marks else None}
    return {"as_of": as_of.isoformat(), "mature": len(trades) - len(immature), "immature": len(immature),
            "classes": classes}


def attach_counterfactuals(conn: Any, records: list[dict[str, Any]]) -> None:
    """Each record's outcome: a trade's real result; otherwise the simulated trade (entered positions only; an
    approval Miltos did not enter uses the forced entry). Without bars, open to close stands in, flagged."""
    table = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT * FROM paper_counterfactuals").fetchall()}
    try:
        sims = {r[0]: (json.loads(r[1]), r[2]) for r in
                conn.execute("SELECT record_id, simulation_json, spy_session_pct FROM paper_simulations").fetchall()}
    except Exception:  # noqa: BLE001 - table not created yet
        sims = {}
    for record in records:
        own, spy = table.get(record["record_id"], (None, None))
        simulation, sim_spy = sims.get(record["record_id"], (None, None))
        record["open_close_pct"], record["simulation"] = own, simulation
        spy = sim_spy if sim_spy is not None else spy
        if "spy_window_pct" in record:  # held over several sessions: SPY over the same window (None stays unknown)
            spy = record["spy_window_pct"]
        record["spy_open_close_pct"] = spy
        if record["kind"] == "trade":
            result, source = record.get("result_pct"), "real"
        elif simulation is not None and record["kind"] == "approved_not_entered":
            result, source = simulation.get("forced_result_pct"), "simulated_forced_entry"
        elif simulation is not None:
            result, source = (simulation.get("result_pct"), "simulated") if simulation.get("entered") else (None, "not_entered")
        else:
            result, source = own, ("open_to_close" if own is not None else "unknown")
        record["outcome_pct"], record["outcome_source"] = result, source
        record["excess_pct"] = (None if result is None or spy is None else
                                round(result - spy if record["direction"] == "long" else result + spy, 3))


def wilson_lower(wins: int, total: int, z: float = 1.96) -> float | None:
    if total <= 0:
        return None
    p = wins / total
    centre = p + z * z / (2 * total)
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return round((centre - margin) / (1 + z * z / total) * 100, 1)


def metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    known = [r for r in rows if r.get("outcome_pct") is not None]
    outcomes = [r["outcome_pct"] for r in known]
    excess = [r["excess_pct"] for r in known if r.get("excess_pct") is not None]
    days = len({r["session_date"] for r in known})
    beat = sum(1 for x in excess if x > 0)
    return {"records": len(rows), "known": len(known), "days": days,
            "win_rate_pct": round(100 * sum(1 for x in outcomes if x > 0) / len(outcomes), 1) if outcomes else None,
            "mean_pct": round(statistics.fmean(outcomes), 3) if outcomes else None,
            "median_pct": round(statistics.median(outcomes), 3) if outcomes else None,
            "mean_excess_pct": round(statistics.fmean(excess), 3) if excess else None,
            "beat_spy_pct": round(100 * beat / len(excess), 1) if excess else None,
            "beat_spy_wilson_lower_pct": wilson_lower(beat, len(excess)),
            "status": "judged" if len(known) >= MIN_TRADES and days >= MIN_DAYS else "insufficient_sample"}


def _group(rows: list[dict[str, Any]], *keys: str) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(" · ".join(str(row.get(k)) for k in keys), []).append(row)
    return {name: metrics(items) for name, items in sorted(groups.items())}


FDR_Q = 0.10              # false-discovery rate across all category tests (Benjamini-Hochberg)
MIN_WEEKS_SAME_SIGN = 2   # a finding must repeat in at least two different weeks


def _two_proportion_p(w1: int, n1: int, w2: int, n2: int) -> float:
    pooled = (w1 + w2) / (n1 + n2)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    if se == 0:
        return 1.0
    z = abs(w1 / n1 - w2 / n2) / se
    return math.erfc(z / math.sqrt(2))


def category_findings(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Where a strategy's signals do better or worse: for each strategy and each tag value, the share beating SPY
    against the rest of the same strategy. Guards against luck: both sides need MIN_TRADES records from MIN_DAYS
    days; the p-values of all tests together pass a Benjamini-Hochberg false-discovery control (q <= FDR_Q); and the
    difference must point the same way in at least MIN_WEEKS_SAME_SIGN different weeks. 'unknown' is never a
    category to act on."""
    strategies: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("excess_pct") is not None and row.get("categories"):
            strategies.setdefault((row["agent"], row["playbook"], row["direction"]), []).append(row)
    tests = []
    for key, members in strategies.items():
        tally = hs.CategoryTally((r, r["excess_pct"] > 0) for r in members)
        for tag in sorted(tally.values):
            for value in sorted(set(tally.values[tag]) - {None, "unknown"}):
                cell = tally.values[tag][value]
                (w1, n1), (w2, n2) = (cell.wins, cell.n), (tally.total.wins - cell.wins, tally.total.n - cell.n)
                days1 = len(cell.days)
                if n1 < MIN_TRADES or n2 < MIN_TRADES or days1 < MIN_DAYS:
                    continue
                effect = round((w1 / n1 - w2 / n2) * 100, 1)
                same = sum(1 for wa, na, wb, nb in tally.weeks(cell) if (wa / na - wb / nb) * effect > 0)
                tests.append({"strategy": " · ".join(key), "tag": tag, "value": value, "records": n1, "days": days1,
                              "beat_spy_pct": round(100 * w1 / n1, 1), "rest_beat_spy_pct": round(100 * w2 / n2, 1),
                              "effect_pct_points": effect, "p_value": _two_proportion_p(w1, n1, w2, n2),
                              "weeks_same_direction": same})
    tests.sort(key=lambda t: t["p_value"])
    m = len(tests)
    q_running = 1.0
    for i in range(m - 1, -1, -1):  # Benjamini-Hochberg q-values
        q_running = min(q_running, tests[i]["p_value"] * m / (i + 1))
        tests[i]["q_value"] = round(q_running, 4)
        tests[i]["p_value"] = round(tests[i]["p_value"], 5)
    findings = [t for t in tests if t["q_value"] <= FDR_Q and t["weeks_same_direction"] >= MIN_WEEKS_SAME_SIGN]
    return {"tests": m, "fdr_q": FDR_Q, "min_weeks_same_direction": MIN_WEEKS_SAME_SIGN, "findings": findings,
            "closest": [t for t in tests[:10] if t not in findings]}


def lab_day_edges(lab: dict[str, Any], legacy: dict[str, Any]) -> dict[str, float]:
    """Lab share beating SPY one session after the signal, per 'playbook · direction' (indicative for day trades)."""
    edges = {}
    for entry in (lab.get("results") or []) + (legacy.get("results") or []):
        cell = (entry.get("by_horizon") or {}).get("1") or (entry.get("by_horizon") or {}).get(1) or {}
        if cell.get("beat_spy_pct") is not None:
            edges[f"{entry['strategy']} · {entry['side']}"] = cell["beat_spy_pct"]
    return edges


def _judged_by_miltos(record: dict[str, Any]) -> bool:
    return (record.get("miltos_confirmation") or {}).get("judged_by_miltos") is not False


def _compare(name: str, other: list[dict[str, Any]], traded: list[dict[str, Any]], question: str) -> dict[str, Any]:
    a, b = metrics(other), metrics(traded)
    judged = a["status"] == "judged" and b["status"] == "judged"
    gap = None if a["mean_pct"] is None or b["mean_pct"] is None else round(a["mean_pct"] - b["mean_pct"], 3)
    return {"check": name, "question": question, "other": a, "traded": b, "other_minus_traded_pct": gap,
            "verdict": "insufficient_sample" if not judged else
            "the other side did better" if gap is not None and gap >= MARGIN_PCT else
            "the traded side did better" if gap is not None and gap <= -MARGIN_PCT else "no clear difference"}


def filter_counterparts(blocked: list[dict[str, Any]], records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The shadow candidates the fundamental filter let through (tag ``pass``) in the cells it blocked in: the same
    agent, playbook and direction, in the same sessions (Periklis review 2026-12-12; the session added by the code review
    of 2026-12-13, P3, so both sides share the same market days). Shadow candidates only, so both sides are measured the
    same way (the session's simulated trade); a record whose tag is missing or unknown is in neither group."""
    cells = {(r.get("session_date"), r.get("agent"), r.get("playbook"), r.get("direction")) for r in blocked}
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r in records:
        if r.get("kind") != "shadow_candidate" or (r.get("categories") or {}).get("fundamental_filter") != "pass":
            continue
        cell = (r.get("session_date"), r.get("agent"), r.get("playbook"), r.get("direction"))
        if cell in cells:
            out.setdefault((r.get("ticker"), *cell), r)
    return list(out.values())


def simulation_fidelity(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """How close the replay comes to what really happened, on the trades both exist for (trust in the simulation)."""
    pairs = [(t["result_pct"], t["simulation"]["result_pct"]) for t in trades
             if t.get("result_pct") is not None and (t.get("simulation") or {}).get("entered")]
    if not pairs:
        return {"pairs": 0}
    gaps = [abs(real - simulated) for real, simulated in pairs]
    return {"pairs": len(pairs), "mean_abs_gap_pct": round(statistics.fmean(gaps), 3),
            "same_sign_pct": round(100 * sum(1 for a, b in pairs if (a > 0) == (b > 0)) / len(pairs), 1)}


def evaluate(records: list[dict[str, Any]], *, lab: dict[str, Any] | None = None,
             legacy: dict[str, Any] | None = None, as_of: date | None = None) -> dict[str, Any]:
    all_trades = [r for r in records if r["kind"] == "trade"]
    # judged figures from mature trades only (owner 2026-11-15); the rest are shown apart in ``maturity``
    as_of = as_of or max((date.fromisoformat(r["session_date"]) for r in records), default=date.today())
    trades = [r for r in all_trades if judged(r, as_of)]
    late = [r for r in all_trades if closed_late(r)]
    signals = [r for r in records if r["kind"] == "shadow_candidate"]
    by_kind = {k: [r for r in records if r["kind"] == k] for k in
               ("approved_not_entered", "preopen_demoted", "koulis_left_out", "filter_blocked")}
    strategies = _group(trades, "agent", "playbook", "direction")
    lab_edges = lab_day_edges(lab or {}, legacy or {})
    live_vs_lab = {}
    for name, cell in strategies.items():
        agent, playbook, direction = name.split(" · ")
        reference = lab_edges.get(f"{playbook} · {direction}")
        live_vs_lab[name] = {"live_beat_spy_pct": cell["beat_spy_pct"], "lab_beat_spy_pct": reference,
                             "status": cell["status"],
                             "gap_pct_points": None if reference is None or cell["beat_spy_pct"] is None
                             else round(cell["beat_spy_pct"] - reference, 1)}
    stopped = [r for r in trades if r.get("exit_reason") in {"stop_loss", "take_profit"}]
    held = [{**r, "outcome_pct": r.get("open_close_pct")} for r in stopped if r.get("open_close_pct") is not None]
    control = [
        _compare("preopen_check", by_kind["preopen_demoted"], signals,
                 "Τα candidates που κατέβασε ο έλεγχος πριν το άνοιγμα πήγαν χειρότερα από όσα κράτησε;"),
        # owner 2026-11-16: the fundamental filter against the candidates it let through - of the same trader, playbook
        # and direction (Periklis review 2026-12-12: it was compared with every shadow candidate, longs included)
        _compare("fundamental_filter", by_kind["filter_blocked"], filter_counterparts(by_kind["filter_blocked"], records),
                 "Τα candidates που έκοψε το θεμελιώδες φίλτρο πήγαν χειρότερα από όσα άφησε;"),
        _compare("koulis", by_kind["koulis_left_out"], trades,
                 "Όσα άφησε έξω ο Koulis (όρια χαρτοφυλακίου) πήγαν χειρότερα από όσα ενέκρινε;"),
        # code review 2026-12-11: only the entries Miltos judged (an entry at the open, RULES_REVIEW s.33, is recorded
        # with judged_by_miltos False; a record before that field stays his, as it was)
        _compare("miltos", [r for r in by_kind["approved_not_entered"] if _judged_by_miltos(r)],
                 [r for r in trades if _judged_by_miltos(r)],
                 "Οι εγκρίσεις που ο Miltos δεν επιβεβαίωσε πήγαν χειρότερα από όσες μπήκαν;"),
        _compare("monitors", held, stopped,
                 "Οι θέσεις που έκλεισαν σε stop ή take-profit θα πήγαιναν καλύτερα αν κρατούσαν ως το κλείσιμο;"),
    ]
    track = {name: {"trades": cell["known"], "days": cell["days"], "beat_spy_pct": cell["beat_spy_pct"],
                    "live_confidence_shadow": cell["beat_spy_wilson_lower_pct"] if cell["status"] == "judged"
                    else "insufficient_history"} for name, cell in strategies.items()}
    return {"schema": "ecosystem.paper_learning_evaluation.v1", "generated_at": datetime.now(timezone.utc).isoformat(),
            "minimums": {"trades": MIN_TRADES, "days": MIN_DAYS, "control_margin_pct": MARGIN_PCT},
            "sessions": len({r["session_date"] for r in records}), "trades": len(all_trades),
            "trades_with_result": sum(1 for r in all_trades if r.get("outcome_pct") is not None),
            "trades_judged": len(trades),
            "maturity": maturity_summary([r for r in all_trades if not closed_late(r)], as_of),
            "late_closes": metrics(late),
            "overall": metrics(trades), "strategies": strategies,
            "holding_classes": _group(trades, "holding_class"), "market_states": _group(trades, "market_state"),
            # owner 2026-11-15: the five-sided reading of the night before, per trend · mood and per side
            "market_readings": _group(trades, "market_trend_mood"),
            "market_sides": {side: _group(trades, f"market_{side}") for side in MARKET_SIDES},
            "exit_reasons": _group(trades, "exit_reason"), "live_vs_lab": live_vs_lab,
            "control_team": control, "live_track_record_shadow": track,
            "simulation_fidelity": simulation_fidelity(trades),
            "signals": {"records": len(signals), "overall": metrics(signals),
                        "simulated": sum(1 for r in signals if r.get("simulation") is not None),
                        "entered_pct": (round(100 * sum(1 for r in signals if (r.get("simulation") or {}).get("entered"))
                                              / max(1, sum(1 for r in signals if r.get("simulation") is not None)), 1)
                                        if any(r.get("simulation") is not None for r in signals) else None),
                        "strategies": _group(signals, "agent", "playbook", "direction")},
            "category_findings": category_findings(signals + trades),
            "holding_shadow": hs.summarize(records, metrics),
            "holding_category_findings": hs.category_findings(records, min_records=MIN_TRADES, min_days=MIN_DAYS),
            # T5 (owner 2026-10-26): the three tiers and the review of the same-day strategies - proposals only
            "strategy_tiers": strategy_tiers.review(trades, signals),
            # owner 2026-11-05: the swing longs' hold, judged by the ecosystem itself (keep / change)
            "swing_hold_review": swing_hold_review(records),
            "active_decisions_changed": False}


SWING_P = 0.05
SWING_VERDICT_GR = {"collecting": "μαζεύει δείγμα", "keep": "να μείνει όπως είναι (καμία σαφής διαφορά)",
                    "keep_confirmed": "να μείνει όπως είναι: το κράτημα είναι καθαρά καλύτερο",
                    "close_same_day": "να αλλάξει: να κλείνει την ίδια μέρα",
                    "hold_longer": "να αλλάξει: να κρατά περισσότερο"}


def _class_of(sessions: int) -> str:
    return "week" if sessions <= 5 else "month" if sessions <= 20 else "quarter"


def _paired(records: list[dict[str, Any]], longer: str, shorter: str) -> dict[str, Any]:
    """The same records held for ``longer`` and for ``shorter`` (fixed exit): excess over SPY, record by record."""
    pairs = []
    for r in records:
        holds = r.get("holds") or {}
        a, b = (holds.get(longer) or {}).get("fixed"), (holds.get(shorter) or {}).get("fixed")
        if a and b and a.get("excess_pct") is not None and b.get("excess_pct") is not None:
            pairs.append((r["session_date"], a["excess_pct"] - b["excess_pct"]))
    n, days = len(pairs), len({d for d, _ in pairs})
    wins = sum(1 for _, x in pairs if x > 0)
    p = math.erfc(abs(wins - n / 2) / math.sqrt(n / 4) / math.sqrt(2)) if n else None
    return {"records": n, "days": days, "mean_gap_pct": round(statistics.fmean(x for _, x in pairs), 3) if n else None,
            "longer_won_pct": round(100 * wins / n, 1) if n else None, "p_value": None if p is None else round(p, 4),
            "judged": n >= MIN_TRADES and days >= MIN_DAYS}


def swing_hold_review(records: list[dict[str, Any]], swing: set[str] | None = None,
                      curve: dict | None = None, estimates: dict | None = None,
                      catalog: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Should a swing long keep holding? (owner 2026-11-05: "the ecosystem itself should say whether it needs to
    change or not"). For every swing long (``paper_session.swing_long_playbooks``) the hold the agent plans now is
    compared, on the same records (trades and every candidate, from the shadow holds), with closing the same day
    and with the next longer class. Verdict:

    * ``collecting`` - fewer than ``MIN_TRADES`` paired records from ``MIN_DAYS`` sessions;
    * ``close_same_day`` - the hold did worse than the same day by at least ``MARGIN_PCT`` per record, lost on most
      records and the sign test gives p < ``SWING_P``;
    * ``hold_longer`` - the next longer class did better by the same standard;
    * ``keep_confirmed`` - the hold did clearly better than the same day (same standard): no change;
    * ``keep`` - otherwise: no clear evidence for a change.

    The shadow holds exist for 1, 5, 20 and 60 sessions, so a planned hold is judged on the class that contains it
    (2-5 sessions: the week).

    A "change" verdict also becomes a lesson (in shadow, owner 2026-12-07); the owner decides, nothing changes by itself."""
    swing = holding_horizon.swing_long_playbooks() if swing is None else swing
    curve = holding_horizon.load_curve() if curve is None else curve
    estimates = holding_horizon.load_estimates() if estimates is None else estimates
    if catalog is None:
        try:
            catalog = {p["playbook_id"]: p for p in json.loads(
                (ROOT / "playbook_catalog_v2.json").read_text(encoding="utf-8")).get("playbooks", [])}
        except (OSError, ValueError):
            catalog = {}
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in records:
        if r.get("direction") == "long" and r.get("playbook") in swing:
            groups.setdefault((str(r.get("agent")), str(r["playbook"])), []).append(r)
    out = []
    for (agent, playbook), items in sorted(groups.items()):
        plan = holding_horizon.decide(playbook, "long", curve, swing=swing,
                                      catalog_horizon=(catalog.get(playbook) or {}).get("holding_horizon"),
                                      estimates=estimates)
        if not plan.get("sessions"):
            continue
        current = _class_of(int(plan["sessions"]))
        longer = {"week": "month", "month": "quarter"}.get(current)
        vs_day = _paired(items, current, "day")
        vs_longer = _paired(items, longer, current) if longer else None

        def clear(cell: dict[str, Any] | None, sign: int) -> bool:
            return bool(cell and cell["judged"] and cell["p_value"] is not None and cell["p_value"] < SWING_P
                        and sign * cell["mean_gap_pct"] >= MARGIN_PCT and sign * (cell["longer_won_pct"] - 50) > 0)

        if not vs_day["judged"]:
            verdict = "collecting"
        elif clear(vs_day, -1):
            verdict = "close_same_day"
        elif clear(vs_longer, 1):
            verdict = "hold_longer"
        elif clear(vs_day, 1):
            verdict = "keep_confirmed"
        else:
            verdict = "keep"
        out.append({"agent": agent, "playbook": playbook, "direction": "long", "planned_sessions": plan["sessions"],
                    "planned_class": current, "stable_edge": plan.get("stable_edge"), "vs_same_day": vs_day,
                    "longer_class": longer, "vs_longer": vs_longer,
                    "trades": sum(1 for r in items if r.get("kind") == "trade"), "verdict": verdict})
    return out


def proposals(evaluation: dict[str, Any]) -> list[dict[str, Any]]:
    """Lesson candidates where the evidence is sufficient. The proposal text is fixed per criterion (an existing
    lesson keeps its decided text; a newer wording is kept beside it as ``proposal_revision``); the numbers go in the
    evidence."""
    out = []
    for name, cell in evaluation["strategies"].items():
        excess, beat = cell["mean_excess_pct"], cell["beat_spy_pct"]
        if cell["status"] == "judged" and excess is not None and beat is not None and excess < 0 and beat < 45:
            agent, playbook, direction = name.split(" · ")
            out.append({"target_agent": "koulis", "criterion_id": f"live_strategy_underperforms:{agent}:{playbook}:{direction}",
                        "proposed_change": f"Give {agent} {playbook} ({direction}) at most one slot a day until its live "
                                           "trades beat SPY again.", "support": cell["known"], "evidence": cell})
    for finding in (evaluation.get("category_findings") or {}).get("findings") or []:
        agent, playbook, direction = finding["strategy"].split(" · ")
        lean = "prefer" if finding["effect_pct_points"] > 0 else "avoid"
        out.append({"target_agent": "koulis",
                    "criterion_id": f"category:{lean}:{agent}:{playbook}:{direction}:{finding['tag']}={finding['value']}",
                    "proposed_change": f"In {agent} {playbook} ({direction}), {lean} candidates with "
                                       f"{finding['tag']} = {finding['value']}.",
                    "support": finding["records"], "evidence": finding})
    out += holding_proposals(evaluation.get("holding_shadow") or {})
    for f in (evaluation.get("holding_category_findings") or {}).get("findings") or []:
        lean = "prefer" if f["effect_pct_points"] > 0 else "avoid"
        for agent in ledger.AGENTS:
            out.append({"target_agent": agent,
                        "criterion_id": f"holding_by_category:{f['class']}:{f['tag']}={f['value']}:{lean}",
                        # 2026-11-18: "avoid" said "more often" although its numbers say less often
                        "proposed_change": f"For candidates with {f['tag']} = {f['value']}, {lean} the {f['class']} hold: "
                                           "there a longer hold beat closing the same day "
                                           f"{'more' if lean == 'prefer' else 'less'} often than elsewhere.",
                        "support": f["records"], "evidence": f})
    for review in evaluation.get("swing_hold_review") or []:
        if review["verdict"] in ("close_same_day", "hold_longer"):
            what = ("close it the same day: the hold did worse" if review["verdict"] == "close_same_day"
                    else f"hold it for a {review['longer_class']}: the longer hold did better")
            cell = review["vs_same_day"] if review["verdict"] == "close_same_day" else review["vs_longer"]
            out.append({"target_agent": review["agent"],
                        "criterion_id": f"swing_hold_review:{review['agent']}:{review['playbook']}:long:"
                                        f"{review['verdict']}",
                        "proposed_change": f"Change the hold of {review['playbook']} (long): {what}.",
                        "support": cell["records"], "evidence": review})
    texts = {"preopen_check": ("preopen", "Loosen the pre-open gap rule (1.5x ATR instead of 1x): the candidates it "
                                          "took down did better than the ones it kept."),
             "fundamental_filter": ("giannis", "Loosen or drop the fundamental filter (fundamental_filter.py): the "
                                               "candidates it blocked did better than the ones it let through."),
             "koulis": ("koulis", "Review Koulis's ranking: the candidates left out did better than the approved ones."),
             "miltos": ("miltos", "Loosen Miltos's 15-minute confirmation: the approvals he did not enter did better."),
             "monitors": ("position_monitor", "Widen the stop / raise the take-profit: positions closed early would "
                                              "have done better held to the close.")}
    for check in evaluation["control_team"]:
        if check["verdict"] == "the other side did better":
            target, text = texts[check["check"]]
            out.append({"target_agent": target, "criterion_id": f"control_team:{check['check']}",
                        "proposed_change": text, "support": check["other"]["known"] + check["traded"]["known"],
                        "evidence": check})
    return out


def holding_proposals(holding: dict[str, Any]) -> list[dict[str, Any]]:
    """Lessons from the shadow multi-day holds (owner's decision 2026-10-17): a longer class that beat the same-day
    class, or a thesis exit that beat holding to the end, for one strategy. Both sides must be judged (>= MIN_TRADES
    records from >= MIN_DAYS sessions) and the gap at least MARGIN_PCT per trade with most records beating SPY - and,
    second condition (owner 2026-12-10), the same gap of at least MARGIN_PCT beta-adjusted, on at least MIN_TRADES
    records with a known beta on each side: a calm stock "beats" a falling SPY with no edge, so a longer hold must not
    win through beta alone (unknown beta: not proposed). Candidates only: Sokratis teaches them to the trader; nothing
    changes until the owner promotes one."""
    out = []
    for name, cells in (holding.get("strategies") or {}).items():
        agent, playbook, direction = name.split(" · ")
        day = cells.get("day · fixed") or {}

        def better(cell: dict[str, Any], base: dict[str, Any]) -> bool:
            return (cell.get("status") == "judged" and base.get("status") == "judged"
                    and cell.get("mean_excess_pct") is not None and base.get("mean_excess_pct") is not None
                    and cell["mean_excess_pct"] - base["mean_excess_pct"] >= MARGIN_PCT
                    and cell.get("beat_spy_pct") is not None and cell["beat_spy_pct"] > 50
                    and (cell.get("beta_known") or 0) >= MIN_TRADES and (base.get("beta_known") or 0) >= MIN_TRADES
                    and cell.get("mean_beta_excess_pct") is not None and base.get("mean_beta_excess_pct") is not None
                    and cell["mean_beta_excess_pct"] - base["mean_beta_excess_pct"] >= MARGIN_PCT)

        for cls in ("week", "month", "quarter"):
            for rule in ("fixed", "thesis"):
                cell = cells.get(f"{cls} · {rule}") or {}
                if better(cell, day):
                    out.append({"target_agent": agent, "criterion_id": f"holding_class:{agent}:{playbook}:{direction}:{cls}:{rule}",
                                "proposed_change": f"Hold {playbook} ({direction}) for a {cls} with the {rule} exit instead "
                                                   "of closing the same day.",
                                "support": cell["known"], "evidence": {"longer": cell, "same_day": day}})
            thesis, fixed = cells.get(f"{cls} · thesis") or {}, cells.get(f"{cls} · fixed") or {}
            if better(thesis, fixed):
                out.append({"target_agent": "position_monitor",
                            "criterion_id": f"thesis_exit:{agent}:{playbook}:{direction}:{cls}",
                            "proposed_change": f"For {agent} {playbook} ({direction}) held a {cls}, close when the thesis "
                                               "breaks instead of holding to the end.",
                            "support": thesis["known"], "evidence": {"thesis": thesis, "fixed": fixed}})
    return out


def shadow_lessons(db_path: Path, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lessons the owner put in shadow, followed on our own records (owner 2026-10-22): a results-journal lesson
    "tag = value is better / worse" is checked on the candidates and trades whose company carries that tag
    (``results_<tag>`` in the categories, from the feature registry), against the rest - over all sessions and in
    the week of a results release. ``verdict``: ``agrees`` / ``disagrees`` once both sides are judged, ``collecting``
    before. Nothing changes a decision; the numbers are for the owner's promotion call."""
    if not db_path.exists():
        return []
    import market_intel_db
    from sokratis_suggestions import _journal_key  # the ledger category that carries a results-journal tag

    try:
        with closing(market_intel_db.connect(db_path)) as conn:
            rows = conn.execute("SELECT lesson_id, target_agent, criterion_id, proposal_json, evidence_json"
                                " FROM agent_lesson_candidates"
                                " WHERE status='shadow' AND task_id='earnings_journal'").fetchall()
    except Exception:  # noqa: BLE001 - no learning tables yet
        return []
    out = []
    for lesson_id, agent, criterion, proposal_json, evidence_json in rows:
        try:
            _, outcome, condition, lean = criterion.split(":")
            tag, value = condition.split("=", 1)
        except ValueError:
            continue
        key = _journal_key(tag)
        known = [r for r in records if (r.get("categories") or {}).get(key) not in (None, "unknown")
                 and not closed_late(r)]
        week = [r for r in known if (r.get("categories") or {}).get("results_this_week") == "yes"]

        def compare(items: list[dict[str, Any]], key: str = key, value: str = value, lean: str = lean) -> dict[str, Any]:
            inside = [r for r in items if r["categories"].get(key) == value]
            rest = [r for r in items if r["categories"].get(key) != value]
            a, b = metrics(inside), metrics(rest)
            gap = None if a["beat_spy_pct"] is None or b["beat_spy_pct"] is None else \
                round(a["beat_spy_pct"] - b["beat_spy_pct"], 1)
            agrees = None if gap is None else (gap > 0) == (lean == "better")
            return {"with_tag": a, "rest": b, "beat_spy_gap_points": gap, "agrees_with_lesson": agrees}
        overall = compare(known)
        judged = overall["with_tag"]["status"] == "judged" and overall["rest"]["status"] == "judged"
        out.append({"lesson_id": lesson_id, "target_agent": agent, "criterion_id": criterion, "tag": key,
                    "value": value, "lean": lean, "all_sessions": overall, "results_week": compare(week),
                    "proposed_change": json.loads(proposal_json or "{}").get("proposed_change"),
                    "shadow_since": _shadow_since(json.loads(evidence_json or "{}")),
                    "verdict": "collecting" if not judged or overall["agrees_with_lesson"] is None
                    else "agrees" if overall["agrees_with_lesson"] else "disagrees"})
    return out


def _shadow_since(evidence: dict[str, Any]) -> str | None:
    """The session date a lesson entered shadow (Athens/New York date of the decision; None when unknown)."""
    for decision in reversed(evidence.get("decisions") or []):
        if decision.get("to") == "shadow" and decision.get("at"):
            return str(decision["at"])[:10]
    return None


def _won(record: dict[str, Any], cls: str) -> bool:
    holds = record["holds"]
    return holds[cls]["fixed"]["excess_pct"] > holds["day"]["fixed"]["excess_pct"]


def _in_cell(rows: list[dict[str, Any]], agent: str, playbook: str, direction: str) -> list[dict[str, Any]]:
    return [r for r in rows if (r.get("agent"), r.get("playbook"), r.get("direction")) == (agent, playbook, direction)]


def _held(record: dict[str, Any], *cells: tuple[str, str]) -> bool:
    """The shadow holds of these (class, rule) cells have all matured for this record."""
    holds = record.get("holds") or {}
    return all(((holds.get(cls) or {}).get(rule) or {}).get("excess_pct") is not None for cls, rule in cells)


def lesson_sample(criterion: str, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What a lesson can be judged on in ``rows`` (owner 2026-12-07: every lesson is in shadow, so "did not come out
    again" must not mean "had no data"): {"records", "sessions"} of its own group - the smaller side where it compares
    two - counting only results that exist (a month hold counts once its month has passed). ``{}`` when the evaluation
    itself says whether the sample is enough (control team, swing review); None when ``proposals`` never makes this
    criterion, so only its own test can judge it (stop, re-entry, flip, news, a period's hold comparison). A category
    lesson also says ``weeks`` (with enough records on both sides to compare: a finding must repeat in
    ``MIN_WEEKS_SAME_SIGN``, so with fewer it cannot come out) and ``same_direction`` (its difference leans the way the lesson says)."""
    family, _, rest = str(criterion).partition(":")
    if family in ("control_team", "swing_hold_review"):
        return {}

    def split(items: list[tuple[dict[str, Any], bool]], condition: str, lean: str) -> dict[str, Any]:
        tag, _, value = condition.partition("=")
        tally = hs.CategoryTally(((r, won) for r, won in items), only=(tag, value))
        cell = tally.values[tag][value]
        rest = tally.total.n - cell.n
        gap = cell.wins / cell.n - (tally.total.wins - cell.wins) / rest if cell.n and rest else 0.0
        return {"records": min(cell.n, rest), "sessions": len(cell.days), "weeks": len(tally.weeks(cell)),
                "same_direction": gap != 0 and (gap > 0) == (lean == "prefer")}

    def count(items: list[dict[str, Any]]) -> dict[str, Any]:
        return {"records": len(items), "sessions": len({r["session_date"] for r in items})}

    as_of = max((date.fromisoformat(str(r["session_date"])) for r in rows), default=date.today())
    try:
        if family == "live_strategy_underperforms":
            agent, playbook, direction = rest.split(":")
            return count([r for r in _in_cell(rows, agent, playbook, direction) if r.get("kind") == "trade"
                          and r.get("outcome_pct") is not None and judged(r, as_of)])
        if family == "category":
            lean, agent, playbook, direction, condition = rest.split(":", 4)
            return split([(r, r["excess_pct"] > 0) for r in _in_cell(rows, agent, playbook, direction)
                          if r.get("excess_pct") is not None and r.get("categories")
                          and (r.get("kind") == "shadow_candidate"
                               or (r.get("kind") == "trade" and judged(r, as_of)))], condition, lean)
        if family == "holding_by_category":
            where, lean = rest.rsplit(":", 1)
            cls, condition = where.split(":", 1)
            return split([(r, _won(r, cls)) for r in rows if _held(r, ("day", "fixed"), (cls, "fixed"))], condition, lean)
        if family == "holding_class":
            agent, playbook, direction, cls, rule = rest.split(":")
            return count([r for r in _in_cell(rows, agent, playbook, direction) if _held(r, ("day", "fixed"), (cls, rule))])
        if family == "thesis_exit":
            agent, playbook, direction, cls = rest.split(":")
            return count([r for r in _in_cell(rows, agent, playbook, direction)
                          if _held(r, (cls, "thesis"), (cls, "fixed"))])
    except ValueError:  # a criterion of another shape: it cannot come out again here
        return None
    return None


def _evaluation_collecting(criterion: str, evaluation: dict[str, Any]) -> bool:
    """For the two families judged inside the evaluation: it says itself that the new sessions are not enough."""
    parts = str(criterion).split(":")
    if parts[0] == "control_team":
        return any(c.get("check") == parts[1] and c.get("verdict") == "insufficient_sample"
                   for c in evaluation.get("control_team") or [])
    if parts[0] == "swing_hold_review" and len(parts) == 5:
        side = "vs_longer" if parts[4] == "hold_longer" else "vs_same_day"
        return not any(r.get("agent") == parts[1] and r.get("playbook") == parts[2] and (r.get(side) or {}).get("judged")
                       for r in evaluation.get("swing_hold_review") or [])
    return False


# Owner 2026-12-07 («Ναι, 30 συνεδρίες»): a lesson that still leans its way but never comes out clearly goes on
# collecting up to this many sessions with a result of its own (three times the minimum; a month hold counts from when
# it matures), then it is "not confirmed" like the rest - the owner is asked, nothing is archived by itself.
SAME_DIRECTION_MAX_DAYS = 3 * MIN_DAYS


def points_same_way(criterion: str, sample: dict[str, Any], evaluation: dict[str, Any]) -> bool | None:
    """Whether a lesson that did not come out again still leans its way on the new sessions (no margin, no test), from
    the figures ``proposals`` judges it on; None when the evaluation has no such figure (unknown)."""
    if "same_direction" in sample:
        return sample["same_direction"]
    family, *parts = str(criterion).split(":")

    def above(a: Any, b: Any) -> bool | None:
        return None if a is None or b is None else a > b

    if family == "live_strategy_underperforms":
        return above(0, ((evaluation.get("strategies") or {}).get(" · ".join(parts)) or {}).get("mean_excess_pct"))
    if family in ("holding_class", "thesis_exit"):
        cells = ((evaluation.get("holding_shadow") or {}).get("strategies") or {}).get(" · ".join(parts[:3])) or {}
        mine, base = ((f"{parts[3]} · {parts[4]}", "day · fixed") if family == "holding_class"
                      else (f"{parts[3]} · thesis", f"{parts[3]} · fixed"))
        plain = above((cells.get(mine) or {}).get("mean_excess_pct"), (cells.get(base) or {}).get("mean_excess_pct"))
        if not plain:
            return plain
        # owner 2026-12-10: it leans its way only if it also does beta-adjusted (unknown beta: unknown)
        return above((cells.get(mine) or {}).get("mean_beta_excess_pct"),
                     (cells.get(base) or {}).get("mean_beta_excess_pct"))
    if family == "control_team":
        return above(next((c.get("other_minus_traded_pct") for c in evaluation.get("control_team") or []
                           if c.get("check") == parts[0]), None), 0)
    if family == "swing_hold_review":
        review = next((r for r in evaluation.get("swing_hold_review") or []
                       if (r.get("agent"), r.get("playbook")) == (parts[0], parts[1])), {})
        if parts[3] == "hold_longer":
            return above((review.get("vs_longer") or {}).get("mean_gap_pct"), 0)
        return above(0, (review.get("vs_same_day") or {}).get("mean_gap_pct"))
    return None


def shadow_follow(db_path: Path, records: list[dict[str, Any]], *, lab: dict[str, Any] | None = None,
                  legacy: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every paper-trading lesson in shadow, checked on the sessions *after* it entered shadow (owner 2026-11-05):
    the same evaluation runs on those sessions only, and the lesson is ``confirmed`` when its criterion comes out
    again. When it does not although its own group has enough new results (``lesson_sample``: ``MIN_TRADES`` records
    from ``MIN_DAYS`` sessions) it is ``same_direction`` while it still leans its way - it stays in shadow and goes on
    collecting (owner 2026-12-07: "not clear yet" is not "wrong", and archiving is final), up to
    ``SAME_DIRECTION_MAX_DAYS`` sessions - and ``not_confirmed`` when it leans the other way or not at all, or at that
    limit (``not_confirmed_why``: ``other_way`` / ``time_limit``). ``collecting`` before that, or while the lean is unknown; an unknown lean reaches the same limit (owner
    2026-12-10, ``lean_unknown``: e.g. a hold without beta). ``own_test``: a lesson only its
    own pre-registered test can judge. ``sessions_after`` counts the sessions that carry a result for the lesson.
    Out-of-sample only, so a lesson cannot confirm itself on the data that created it. Nothing changes
    a decision; the result is taught by Sokratis and shown to the owner, who alone accepts a lesson."""
    if not db_path.exists():
        return []
    import market_intel_db

    try:
        with closing(market_intel_db.connect(db_path)) as conn:
            rows = conn.execute("SELECT lesson_id, target_agent, criterion_id, proposal_json, evidence_json"
                                " FROM agent_lesson_candidates WHERE status='shadow' AND task_id='paper_trading'"
                                ).fetchall()
    except Exception:  # noqa: BLE001 - no learning tables yet
        return []
    found: dict[str, tuple[set[str], dict[str, Any]]] = {}
    out = []
    for lesson_id, agent, criterion, proposal_json, evidence_json in rows:
        why, leans = None, None
        since = _shadow_since(json.loads(evidence_json or "{}"))
        after = [r for r in records if since is not None and str(r["session_date"]) > since]
        sample = lesson_sample(criterion, after)
        sessions = len({r["session_date"] for r in after}) if not sample else sample["sessions"]
        if sample is None:
            verdict = "own_test"
        elif since is None or sessions < MIN_DAYS or (sample and (
                sample["records"] < MIN_TRADES or sample.get("weeks", MIN_WEEKS_SAME_SIGN) < MIN_WEEKS_SAME_SIGN)):
            verdict = "collecting"
        else:
            if since not in found:
                evaluation = evaluate(after, lab=lab, legacy=legacy)
                found[since] = ({p["criterion_id"] for p in proposals(evaluation)}, evaluation)
            again, evaluation = found[since]
            if criterion in again:
                verdict = "confirmed"
            elif _evaluation_collecting(criterion, evaluation):
                verdict = "collecting"
            else:
                leans = points_same_way(criterion, sample, evaluation)
                if leans is None and sessions < SAME_DIRECTION_MAX_DAYS:
                    verdict = "collecting"
                elif leans and sessions < SAME_DIRECTION_MAX_DAYS:
                    verdict = "same_direction"
                else:  # owner 2026-12-10: an unknown lean (e.g. no beta) counts for the limit too
                    verdict, why = "not_confirmed", "other_way" if leans is False else "time_limit"
        out.append({"lesson_id": lesson_id, "target_agent": agent, "criterion_id": criterion,
                    "proposed_change": json.loads(proposal_json or "{}").get("proposed_change"),
                    "shadow_since": since, "sessions_after": sessions, "minimum_sessions": MIN_DAYS,
                    "records_after": (sample or {}).get("records"), "minimum_records": MIN_TRADES if sample else None,
                    "verdict": verdict, "not_confirmed_why": why,
                    "lean_unknown": verdict == "not_confirmed" and leans is None})
    return out


def record_lessons(db_path: Path, items: list[dict[str, Any]], *, task_id: str = "paper_trading",
                   rubric: str = RUBRIC) -> list[dict[str, Any]]:
    if not items:
        return []
    import agent_learning_control_plane as learning
    import market_intel_db

    recorded = []
    with closing(market_intel_db.connect(db_path)) as conn:
        learning.init_schema(conn)
        for item in items:
            proposal = {"schema": "ecosystem.agent_lesson_candidate.v1", "target_agent": item["target_agent"],
                        "criterion_id": item["criterion_id"], "proposed_change": item["proposed_change"],
                        "activation": "candidate_only", "changes_active_scores": False,
                        "requires_shadow_validation": True, "requires_manual_promotion": True}
            lesson_id, created = learning.upsert_lesson_candidate(
                conn, target_agent=item["target_agent"], task_id=task_id, rubric_version=rubric,
                criterion_id=item["criterion_id"], support_count=int(item["support"]), proposal=proposal,
                evidence={"evidence": item["evidence"], "generated_at": datetime.now(timezone.utc).isoformat()})
            recorded.append({"lesson_id": lesson_id, "created": created, **{k: item[k] for k in
                             ("target_agent", "criterion_id", "proposed_change")}})
    return recorded


# ----- reports -------------------------------------------------------------------------------------------------

def period_bounds(period: str, end: date) -> tuple[date, date, str]:
    """The period that contains ``end``: week Monday-Sunday, calendar month, quarter, year."""
    if period == "week":
        start = end - timedelta(days=end.weekday())
        return start, start + timedelta(days=6), f"{start:%Y}-W{start.isocalendar()[1]:02d}"
    if period == "month":
        start = end.replace(day=1)
        nxt = (start + timedelta(days=32)).replace(day=1)
        return start, nxt - timedelta(days=1), f"{start:%Y-%m}"
    if period == "quarter":
        q = (end.month - 1) // 3
        start = date(end.year, 3 * q + 1, 1)
        nxt = date(end.year + (q == 3), (3 * q + 3) % 12 + 1, 1)
        return start, nxt - timedelta(days=1), f"{end.year}-Q{q + 1}"
    if period == "year":
        return date(end.year, 1, 1), date(end.year, 12, 31), str(end.year)
    raise ValueError(period)


def due_periods(today: date) -> list[tuple[str, date]]:
    """Reports to write at the nightly start of ``today``: the week on Saturday, a month/quarter/year on its
    first day (each for the period that just ended)."""
    due = []
    yesterday = today - timedelta(days=1)
    if today.weekday() == 5:
        due.append(("week", yesterday))
    if today.day == 1:
        due.append(("month", yesterday))
        if today.month in (1, 4, 7, 10):
            due.append(("quarter", yesterday))
        if today.month == 1:
            due.append(("year", yesterday))
    return due


def trade_review(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Sokratis's review per trader: the best and worst trades with the context they were taken in."""
    review = {}
    for agent in ledger.AGENTS:
        trades = sorted([r for r in records if r["kind"] == "trade" and r["agent"] == agent
                         and r.get("outcome_pct") is not None], key=lambda r: r["outcome_pct"])
        review[agent] = {"best": trades[-3:][::-1], "worst": trades[:3], "count": len(trades)}
    return review


def _v(value: Any, suffix: str = "") -> str:
    return "άγνωστο" if value is None else f"{value}{suffix}"


def _maturity_lines(summary: dict[str, Any]) -> list[str]:
    """The trades whose planned window has not passed: shown, not judged."""
    if not summary.get("immature"):
        return []
    lines = [f"## Θέσεις που δεν έχουν ωριμάσει ακόμα (ως {summary['as_of']})", "",
             f"Κρίνονται μόνο τα trades που ολοκλήρωσαν το παράθυρο κράτησης: ώριμα {summary['mature']}, ανώριμα "
             f"{summary['immature']}. Όσα έκλεισαν νωρίς είναι κυρίως stop, ενώ τα υπόλοιπα είναι ακόμα ανοιχτά· "
             "ο μέσος όρος τους μόνος του θα έγερνε προς τις ζημιές. Τα παρακάτω είναι ενημέρωση, όχι κρίση.", "",
             "| διάρκεια | trades | έκλεισαν νωρίς | μέσο όσων έκλεισαν % | ανοιχτά | εκτίμηση ανοιχτών στο κλείσιμο % |",
             "|---|---|---|---|---|---|"]
    for cls, cell in (summary.get("classes") or {}).items():
        lines.append(f"| {cls} | {cell['records']} | {cell['closed_early']} | {_v(cell['closed_early_mean_pct'])} | "
                     f"{cell['open']} | {_v(cell['open_mark_mean_pct'])} ({cell['open_marked']} με τιμή"
                     f"{_mark_days(cell.get('open_mark_sessions'))}) |")
    return lines + [""]


def _late_lines(cell: dict[str, Any]) -> list[str]:
    """The trades no one closed in their session: shown, never judged (owner 2026-12-15)."""
    if not cell.get("records"):
        return []
    return ["## Καθυστερημένα κλεισίματα (δεν κρίνονται)", "",
            f"- Θέσεις ίδιας μέρας που έμειναν ανοιχτές κατά λάθος και έκλεισαν σε επόμενη συνεδρία: {cell['records']} · "
            f"μέσο αποτέλεσμα {_v(cell['mean_pct'], '%')} · μέση υπέρβαση έναντι SPY {_v(cell['mean_excess_pct'], '%')}. "
            "Δεν μετρούν σε στρατηγικές, διάρκειες, μαθήματα ή προσομοίωση.", ""]


def _mark_days(sessions: list[str] | None) -> str:
    if not sessions:
        return ""
    return f", κλείσιμο {sessions[0]}" if len(sessions) == 1 else f", κλείσιμο {sessions[0]} έως {sessions[-1]}"


def render_report(period: str, label: str, start: date, end: date, evaluation: dict[str, Any],
                  review: dict[str, Any], lessons: list[dict[str, Any]]) -> str:
    names = {"week": "Εβδομαδιαία", "month": "Μηνιαία", "quarter": "Τριμηνιαία", "year": "Ετήσια", "day": "Ημερήσια"}
    o = evaluation["overall"]
    lines = [f"# {names.get(period, period)} αναφορά μάθησης · {label}", "",
             f"Περίοδος {start} – {end} · συνεδρίες {evaluation['sessions']} · trades {evaluation['trades']} "
             f"(με αποτέλεσμα {evaluation['trades_with_result']}).",
             f"Κρίση μόνο με ≥{MIN_TRADES} trades από ≥{MIN_DAYS} μέρες· αλλιώς «ανεπαρκές δείγμα». Τίποτα δεν αλλάζει "
             "χωρίς την έγκριση του ιδιοκτήτη.", "",
             *_maturity_lines(evaluation.get("maturity") or {}),
             *_late_lines(evaluation.get("late_closes") or {}),
             "## Συνολικά (μόνο ώριμα trades)", "",
             f"- Κερδισμένα {_v(o['win_rate_pct'], '%')} · μέσο αποτέλεσμα {_v(o['mean_pct'], '%')} · μέση υπέρβαση "
             f"έναντι SPY {_v(o['mean_excess_pct'], '%')} · νίκησαν το SPY {_v(o['beat_spy_pct'], '%')} · κατάσταση {o['status']}.",
             "", "## Ανά στρατηγική (ζωντανά έναντι backtest)", "",
             "| trader · στρατηγική · κατεύθυνση | trades | μέρες | κερδισμένα % | μέσο % | νίκησαν SPY % | backtest % | κατάσταση |",
             "|---|---|---|---|---|---|---|---|"]
    for name, cell in evaluation["strategies"].items():
        lab = evaluation["live_vs_lab"].get(name, {}).get("lab_beat_spy_pct")
        lines.append(f"| {name} | {cell['known']} | {cell['days']} | {_v(cell['win_rate_pct'])} | {_v(cell['mean_pct'])} | "
                     f"{_v(cell['beat_spy_pct'])} | {_v(lab)} | {cell['status']} |")
    lines += ["", "## Ανά κατάσταση αγοράς και τρόπο εξόδου", ""]
    for title, groups in (("Αγορά το προηγούμενο βράδυ (τάση · διάθεση)", evaluation.get("market_readings") or {}),
                          ("Τι ανταμείβει η αγορά", (evaluation.get("market_sides") or {}).get("rewards") or {}),
                          ("Έξοδος", evaluation["exit_reasons"])):
        lines.append(f"- {title}: " + "; ".join(f"{k}: {g['known']} trades, μέσο {_v(g['mean_pct'], '%')}"
                                                for k, g in groups.items()) or "-")
    lines += ["", "## Ομάδα ελέγχου (τι θα είχε γίνει)", ""]
    for check in evaluation["control_team"]:
        lines.append(f"- **{check['check']}**: {check['question']} Άλλη πλευρά {check['other']['known']} με μέσο "
                     f"{_v(check['other']['mean_pct'], '%')}, trades {check['traded']['known']} με μέσο "
                     f"{_v(check['traded']['mean_pct'], '%')} → {VERDICT_GR.get(check['verdict'], check['verdict'])}.")
    lines += strategy_tiers.render(evaluation.get("strategy_tiers") or [])
    sig = evaluation.get("signals") or {}
    so = sig.get("overall") or {}
    lines += ["", "## Ποιότητα σημάτων (όλα τα candidates, σκιώδη trades)", "",
              f"- Σκιώδη trades {sig.get('records', 0)} · προσομοιώθηκαν {sig.get('simulated', 0)} · θα είχαν ανοίξει "
              f"(επιβεβαίωση Miltos) {_v(sig.get('entered_pct'), '%')} · με αποτέλεσμα {so.get('known', 0)} · κερδισμένα "
              f"{_v(so.get('win_rate_pct'), '%')} · νίκησαν το SPY {_v(so.get('beat_spy_pct'), '%')}.", "",
              "| trader · στρατηγική · κατεύθυνση | σήματα | μέρες | νίκησαν SPY % | μέσο % | κατάσταση |", "|---|---|---|---|---|---|"]
    for name, cell in (sig.get("strategies") or {}).items():
        lines.append(f"| {name} | {cell['known']} | {cell['days']} | {_v(cell['beat_spy_pct'])} | {_v(cell['mean_pct'])} | "
                     f"{cell['status']} |")
    cf = evaluation.get("category_findings") or {}
    lines += ["", "## Ευρήματα ανά κατηγορία", "",
              f"Έλεγχοι {cf.get('tests', 0)} · έλεγχος τυχαίων ευρημάτων (FDR q ≤ {cf.get('fdr_q')}) · το εύρημα πρέπει "
              f"να επαναλαμβάνεται σε ≥{cf.get('min_weeks_same_direction')} εβδομάδες.", ""]
    found = cf.get("findings") or []
    lines += [f"- {f['strategy']} · {f['tag']} = {f['value']}: νίκησαν το SPY {f['beat_spy_pct']}% έναντι "
              f"{f['rest_beat_spy_pct']}% στα υπόλοιπα ({f['effect_pct_points']:+} μονάδες, {f['records']} σήματα, "
              f"q = {f['q_value']})" for f in found] or ["- Κανένα ακόμη που να περνά τους ελέγχους."]
    by_category = (evaluation.get("holding_category_findings") or {})
    lines += ["", "## Ποια διάρκεια ταιριάζει σε ποιες εταιρείες και συνθήκες (σκιώδη κρατήματα)", "",
              f"Έλεγχοι {by_category.get('tests', 0)} (q ≤ {by_category.get('fdr_q')}, ≥ 2 εβδομάδες ίδια φορά)."]
    lines += [f"- {f['tag']} = {f['value']}: η {f['class']} νίκησε την ημέρα στο {f['longer_won_pct']}% έναντι "
              f"{f['rest_longer_won_pct']}% αλλού ({f['effect_pct_points']:+} μονάδες, {f['records']} εγγραφές, "
              f"q = {f['q_value']})" for f in by_category.get("findings") or []] or ["- Κανένα ακόμη."]
    shadow = evaluation.get("shadow_lessons") or []
    if shadow:
        lines += ["", "## Μαθήματα σε σκιώδη δοκιμή (στα δικά μας candidates και trades)", "",
                  "| agent | μάθημα | με την ετικέτα | νίκησαν SPY % | υπόλοιπα % | διαφορά | συμφωνεί; | κατάσταση |",
                  "|---|---|---|---|---|---|---|---|"]
        for item in shadow:
            cell = item["all_sessions"]
            lines.append(f"| {item['target_agent']} | {item['tag']} = {item['value']} ({item['lean']}) | "
                         f"{cell['with_tag']['known']} | {_v(cell['with_tag']['beat_spy_pct'])} | "
                         f"{_v(cell['rest']['beat_spy_pct'])} | {_v(cell['beat_spy_gap_points'])} | "
                         f"{_v(cell['agrees_with_lesson'])} | {cell['with_tag']['status']} |")
    swing_review = evaluation.get("swing_hold_review") or []
    if swing_review:
        lines += ["", "## Χρειάζεται αλλαγή η διάρκεια των swing long;", "",
                  "Κάθε swing long κρατιέται όσο λέει το σχέδιό του. Εδώ συγκρίνεται, στις ίδιες εγγραφές (trades και "
                  "όλα τα candidates), με το κλείσιμο την ίδια μέρα και με τη μεγαλύτερη διάρκεια. Αλλαγή προτείνεται "
                  f"μόνο με {MIN_TRADES}+ εγγραφές από {MIN_DAYS}+ συνεδρίες, διαφορά {MARGIN_PCT}%+ και p < {SWING_P}.",
                  "", "| trader · στρατηγική | κράτημα | εγγραφές (μέρες) | έναντι ίδιας μέρας % | κράτημα κέρδισε % "
                  "| p | συμπέρασμα |", "|---|---|---|---|---|---|---|"]
        for r in swing_review:
            cell = r["vs_same_day"]
            lines.append(f"| {r['agent']} · {r['playbook']} | {r['planned_sessions']} συνεδρίες | {cell['records']} "
                         f"({cell['days']}) | {_v(cell['mean_gap_pct'])} | {_v(cell['longer_won_pct'])} | "
                         f"{_v(cell['p_value'])} | **{SWING_VERDICT_GR[r['verdict']]}** |")
    follow = evaluation.get("shadow_follow") or []
    if follow:
        verdicts = {"confirmed": "επιβεβαιώθηκε", "not_confirmed": "δεν επιβεβαιώθηκε", "collecting": "μαζεύει δείγμα",
                    "same_direction": "ίδια κατεύθυνση, όχι καθαρά ακόμα",
                    "own_test": "κρίνεται από το δικό του τεστ"}
        counts = {v: sum(1 for f in follow if f["verdict"] == v) for v in verdicts}
        lines += ["", "## Μαθήματα σε σκιώδη δοκιμή (στις συνεδρίες μετά την είσοδό τους)", "",
                  f"Κάθε νέο μάθημα μπαίνει κατευθείαν σε σκιώδη δοκιμή (απόφαση 2026-12-07) και δεν αλλάζει καμία "
                  f"απόφαση. Κρίνεται μόνο στις συνεδρίες μετά την είσοδό του, από {MIN_DAYS} και πάνω: "
                  + " · ".join(f"{verdicts[v]} {counts[v]}" for v in verdicts) + ".", ""]
        shown = [f for f in follow if f["verdict"] in ("confirmed", "not_confirmed")]
        lines += [f"- {verdicts[f['verdict']]}: {f['target_agent']}: {f['proposed_change']} "
                  f"({f['sessions_after']} συνεδρίες από {f['shadow_since']})" for f in shown]
    held = evaluation.get("holding_shadow") or {}
    names_cls = {"day": "ημέρα", "week": "εβδομάδα", "month": "μήνας", "quarter": "τρίμηνο"}
    recheck = evaluation.get("preopen_recheck") or {}
    if recheck:
        restored = (recheck.get("summary") or {}).get("restored") or {}
        lines += ["", "## Ξανακρίσιμο στο άνοιγμα (χωρίς εντολές)", "",
                  f"- Ιδέες που κατέβηκαν πριν το άνοιγμα {recheck.get('ideas')} · θα επέστρεφαν στο άνοιγμα "
                  f"{recheck.get('restored')} · μέσο {_v(restored.get('mean_pct'), '%')} · υπέρβαση SPY "
                  f"{_v(restored.get('mean_excess_pct'), '%')} · συμπέρασμα: {recheck.get('verdict')}. "
                  "Πλήρης ανάλυση: `output/paper_learning/preopen_recheck_latest.md`."]
    flip = evaluation.get("flip_shadow") or {}
    if flip:
        lines += ["", "## Αντίθετη θέση μετά από αλλαγή κατεύθυνσης (χωρίς εντολές)", "",
                  f"- Αλλαγές {flip.get('flips')} · περνούν Koulis και Miltos {flip.get('gated')} · συμπέρασμα: "
                  f"{flip.get('verdict')}. Πλήρης ανάλυση: `output/paper_learning/flip_shadow_latest.md`."]
    news = evaluation.get("news_shadow") or {}
    if news:
        flagged, clear = news.get("flagged") or {}, news.get("clear") or {}
        lines += ["", "## Ειδήσεις πριν το άνοιγμα (χωρίς εντολές)", "",
                  f"- Με σημαντική είδηση {flagged.get('known')} (μέσο {flagged.get('mean_pct')}%) · χωρίς "
                  f"{clear.get('known')} (μέσο {clear.get('mean_pct')}%) · χωρίς γνωστή ανάγνωση {news.get('unknown')} · "
                  f"συμπέρασμα: {news.get('verdict')}. Πλήρης ανάλυση: `output/paper_learning/news_shadow_latest.md`."]
    gaps = evaluation.get("gap_conflict_shadow") or {}
    for name, title in (("favourable_gap", "Κενό πριν το άνοιγμα υπέρ της θέσης ≥ 1 ATR"),
                        ("both_directions", "Ο ίδιος trader με long και short στην ίδια μετοχή")):
        cell = gaps.get(name)
        if cell:
            lines += ["", f"## {title} (χωρίς εντολές)", "",
                      f"- Με την περίπτωση {cell['flagged'].get('known')} (μέσο {cell['flagged'].get('mean_pct')}%) · "
                      f"χωρίς {cell['rest'].get('known')} (μέσο {cell['rest'].get('mean_pct')}%) · συμπέρασμα: "
                      f"{cell['verdict']}" + (f" (η μέτρηση έκλεισε στις {cell['closed']})" if cell.get("closed") else "")
                      + ". Ανάλυση: `output/paper_learning/gap_conflict_shadow_latest.md`."]
    stops = evaluation.get("stop_shadow") or {}
    if stops:
        judged, running = stops.get("judged") or {}, stops.get("running_view") or {}
        lines += ["", "## Το stop των θέσεων πολλών ημερών: σημερινό ή φαρδύ (χωρίς εντολές)", "",
                  f"- Θέσεις {stops.get('positions')} · ολοκληρωμένα παράθυρα {stops.get('mature')} · σε εξέλιξη "
                  f"{stops.get('running')} (κόπηκαν ως τώρα: σημερινό {(running.get('live') or {}).get('stopped')}, "
                  f"φαρδύ {(running.get('class') or {}).get('stopped')}) · φαρδύ μείον σημερινό "
                  f"{_v(judged.get('class_minus_live_pct'), '%')} · συμπέρασμα: "
                  f"{ss.VERDICT_GR.get(stops.get('verdict'), stops.get('verdict'))}. "
                  "Ανάλυση: `output/paper_learning/stop_shadow_latest.md`."]
        for reason, cell in (stops.get("exits") or {}).items():
            lines.append(f"- Έξοδος {reason}: {cell['positions']} θέσεις · ολοκληρωμένα {cell['mature']} · αν κρατούσε "
                         f"μείον πραγματικό {_v(cell['held_on_minus_real_pct'], '%')} · συμπέρασμα: "
                         f"{ss.EXIT_VERDICT_GR.get(cell['verdict'], cell['verdict'])}.")
    reentry = evaluation.get("reentry_shadow") or {}
    if reentry:
        registered = reentry.get("registered") or {}
        lines += ["", "## Επαναγορά μετά το stop (χωρίς εντολές)", "",
                  f"- {reentry.get('rule')} Ώριμες επαναγορές {registered.get('known')} · υπέρβαση SPY "
                  f"{_v(registered.get('mean_excess_pct'), '%')} · συμπέρασμα: "
                  f"{rs.VERDICT_GR.get(reentry.get('verdict'), reentry.get('verdict'))}. "
                  "Ανάλυση: `output/paper_learning/reentry_shadow_latest.md`."]
    profit_lock = evaluation.get("profit_lock_shadow") or {}
    if profit_lock:
        lines += ["", "## Αλλαγή κατεύθυνσης ως φύλακας του κέρδους (χωρίς εντολές)", ""]
        for arm, cell in (profit_lock.get("arms") or {}).items():
            mature = cell.get("all_mature") or {}
            lines.append(f"- {pls.ARM_GR.get(arm, arm)}: γεγονότα {cell.get('events')} · ώριμα {mature.get('n')} · "
                         f"έξοδος μείον κράτημα {_v(mature.get('mean_pct'), '%')} · συμπέρασμα: "
                         f"{pls.VERDICT_GR.get(cell.get('verdict'), cell.get('verdict'))}.")
        lines.append("- Ανάλυση: `output/paper_learning/profit_lock_shadow_latest.md`.")
    lines += ["", "## Σκιώδη κρατήματα πολλών ημερών (χωρίς εντολές)", "",
              "Κάθε εγγραφή κρατημένη από το άνοιγμα της συνεδρίας της για ημέρα / εβδομάδα / μήνα / τρίμηνο: fixed (ως το "
              "τέλος), atr_bracket (τα δικά της stop/take-profit) και thesis (όσο ισχύει ο λόγος, για εβδομάδα/μήνα/τρίμηνο). Μια διάρκεια μετρά μόλις υπάρχει η τελευταία της "
              "συνεδρία στην αποθήκη τιμών. Με beta (απόφαση 2026-12-10): απόδοση μείον beta × SPY, ώστε μια ήρεμη μετοχή "
              "να μη «νικά» ένα SPY που πέφτει χωρίς πλεονέκτημα· ένα μάθημα κράτησης προτείνεται μόνο αν κερδίζει και "
              "έτσι.", "",
              "| διάρκεια · κανόνας | με αποτέλεσμα | μέρες | μέσο % | υπέρβαση SPY % | με beta % | νίκησαν SPY % | κατάσταση |",
              "|---|---|---|---|---|---|---|---|"]
    for name, cell in (held.get("overall") or {}).items():
        cls, rule = name.split(" · ")
        lines.append(f"| {names_cls.get(cls, cls)} · {rule} | {cell['known']} | {cell['days']} | {_v(cell['mean_pct'])} | "
                     f"{_v(cell['mean_excess_pct'])} | {_v(cell.get('mean_beta_excess_pct'))} | "
                     f"{_v(cell['beat_spy_pct'])} | {cell['status']} |")
    lines += ["", "| trader · στρατηγική · κατεύθυνση (fixed: υπέρβαση SPY / με beta) | ημέρα | εβδομάδα | μήνας | τρίμηνο |",
              "|---|---|---|---|---|"]
    for name, cells in (held.get("strategies") or {}).items():
        if not any(c["known"] for c in cells.values()):
            continue
        lines.append(f"| {name} | " + " | ".join(
            "—" if not cells[f"{cls} · fixed"]["known"] else
            f"{_v(cells[f'{cls} · fixed']['mean_excess_pct'])} / {_v(cells[f'{cls} · fixed'].get('mean_beta_excess_pct'))} "
            f"({cells[f'{cls} · fixed']['known']})"
            for cls in names_cls) + " |")
    lines += ["", "## Sokratis · ανασκόπηση trades", ""]
    for agent, view in review.items():
        lines.append(f"- **{agent}** ({view['count']} trades με αποτέλεσμα)")
        for title, items in (("καλύτερα", view["best"]), ("χειρότερα", view["worst"])):
            for r in items:
                pre = (r.get("preopen") or {})
                lines.append(f"  - {title}: {r['session_date']} {r['ticker']} {r['playbook']} {r['direction']} "
                             f"{_v(r.get('outcome_pct'), '%')} · έξοδος {r.get('exit_reason')} · κατάσταση "
                             f"{r.get('market_state')} · pre-market gap {_v(pre.get('gap_pct'), '%')}")
    lines += ["", "## Νέα μαθήματα (σε σκιώδη δοκιμή, η αποδοχή μόνο με έγκριση)", ""]
    lines += [f"- {l['target_agent']}: {l['proposed_change']} ({l['lesson_id']})" for l in lessons] or \
        ["- Καμία ακόμη: δεν υπάρχει αρκετό δείγμα ή καμία διαφορά δεν ξεπερνά το περιθώριο."]
    return "\n".join(lines) + "\n"


def default_bars(root: Path) -> Any:
    """Alpaca 15-minute bars (read-only market data) when the keys are configured, else None."""
    import os

    import paper_simulation as sim
    from research_workflow_orchestrator import load_env

    load_env(root / ".env")  # Alpaca keys, never printed
    key_id, secret = os.getenv("ALPACA_API_KEY_ID", "").strip(), os.getenv("ALPACA_API_SECRET_KEY", "").strip()
    return sim.alpaca_bars(key_id, secret) if key_id and secret else None


def run_evaluation(root: Path, *, since: date | None = None, until: date | None = None,
                   prices: Prices | None = None, bars: Any = "default", frames: Any = None,
                   write_lessons: bool = True) -> tuple[dict[str, Any], list, dict]:
    bars = default_bars(root) if bars == "default" else bars
    with closing(ledger.connect(root / "data" / "paper_learning.db")) as conn:
        everything = ledger.load(conn)
        if bars is not None:
            fill_simulations(conn, everything, bars)
        prices = prices or store_prices(root / "data" / "price_history")
        fill_counterfactuals(conn, everything, prices)
        frames = frames or hs.store_frames(root / "data" / "price_history")
        hs.fill(conn, everything, frames, root / "output" / "runs")
        records = ledger.load(conn, since, until)
        as_of = until or max((date.fromisoformat(r["session_date"]) for r in records), default=date.today())
        attach_held_spy(records, prices)
        attach_open_marks(records, prices, as_of)
        attach_counterfactuals(conn, records)
        attach_market_reading(records, load_market_timeline(root / "output" / "market_state_review_latest.json"))
        hs.attach(conn, records)
        # owner 2026-11-07: the opposite position after a direction flip, measured only (its own report)
        flip = fs.run(root, conn, everything, frames, metrics, MARGIN_PCT, write=write_lessons)
        fills, late = fs.exit_fills(conn), fs.late_sessions(conn)
    # owner 2026-11-09: candidates with a material headline before the open, against the rest (measured only)
    news = nw.run_shadow(root, records, metrics, MARGIN_PCT, write=write_lessons)
    # owner 2026-11-09 (the NVDA short): a gap already in the trade's direction, and one trader on both sides of a stock;
    # closed 2026-11-18 (both judged "no clear difference", RULES_REVIEW section 14): its last result is kept, not rerun
    gaps = gc.closed_result(root)
    # owner 2026-11-15: the held positions' stop, the live widening one against the class-wide one (measured only)
    stops = ss.run(root, frames, MARGIN_PCT, fills=fills, write=write_lessons)
    # owner 2026-12-02 (F4 yes, his note): buying back after a held position's stop (measured only; Sokratis teaches it)
    reentry = rs.run(root, frames, metrics, MARGIN_PCT, fills=fills, write=write_lessons, late=late)
    # owner 2026-12-04: the direction change as a second guard of a held position's profit (measured only)
    profit_lock = pls.run(root, frames, MARGIN_PCT, fills=fills, write=write_lessons, late=late)
    lab_dir = root / "output" / "strategy_lab"
    lab = json.loads((lab_dir / "strategy_lab_latest.json").read_text(encoding="utf-8")) \
        if (lab_dir / "strategy_lab_latest.json").is_file() else {}
    legacy = json.loads((lab_dir / "strategy_lab_legacy_latest.json").read_text(encoding="utf-8")) \
        if (lab_dir / "strategy_lab_legacy_latest.json").is_file() else {}
    evaluation = evaluate(records, lab=lab, legacy=legacy, as_of=as_of)
    # the recheck at the open of the ideas the pre-open check took down (owner 2026-10-22): its own report, so the
    # what-if is never mixed with what really happened; only its verdict travels with the evaluation
    recheck = pr.evaluate(records, frames, metrics, MARGIN_PCT)
    evaluation["preopen_recheck"] = {k: recheck[k] for k in ("ideas", "restored", "verdict", "summary")}
    if write_lessons:
        out = root / "output" / "paper_learning"
        out.mkdir(parents=True, exist_ok=True)
        (out / "preopen_recheck_latest.json").write_text(json.dumps(recheck, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "preopen_recheck_latest.md").write_text(pr.render(recheck), encoding="utf-8")
    evaluation["flip_shadow"] = {k: flip[k] for k in ("flips", "candidates", "passes_koulis", "koulis_unknown",
                                                      "miltos_entered", "gated", "passed_horizons", "verdict")}
    evaluation["news_shadow"] = {k: news[k] for k in ("flagged", "clear", "unknown", "flagged_minus_clear_pct", "verdict")}
    evaluation["gap_conflict_shadow"] = {
        name: {**{k: gaps[name].get(k) for k in ("flagged", "rest", "flagged_minus_rest_pct", "verdict")},
               "closed": gaps.get("closed")}
        for name in ("favourable_gap", "both_directions") if isinstance(gaps.get(name), dict)}
    evaluation["stop_shadow"] = {k: stops[k] for k in ("positions", "unknown", "mature", "mature_days", "running",
                                                       "judged", "running_view", "verdict", "exits")}
    evaluation["reentry_shadow"] = {**{k: reentry[k] for k in ("rule", "counts", "judged", "by_agent", "verdict")},
                                    "registered": reentry["summary"][reentry["registered"]]}
    evaluation["profit_lock_shadow"] = pls.summary(profit_lock)
    found = (proposals(evaluation) + pr.proposal(recheck) + fs.proposal(flip) + nw.proposal(news)
             + ss.proposal(stops) + rs.proposal(reentry) + pls.proposal(profit_lock))
    lessons = record_lessons(root / "data" / "market_intel.db", found) if write_lessons else []
    evaluation["lesson_candidates"] = lessons
    evaluation["shadow_lessons"] = shadow_lessons(root / "data" / "market_intel.db", records)
    evaluation["shadow_follow"] = shadow_follow(root / "data" / "market_intel.db", records, lab=lab, legacy=legacy)
    # owner 2026-12-07: new lessons go straight to shadow; one the owner moved back to waiting is still taught, as waiting
    import agent_learning_control_plane

    evaluation["waiting_lessons"] = agent_learning_control_plane.waiting_lesson_items(
        root / "data" / "market_intel.db", ("paper_trading", "jarvis_learning", "earnings_journal"))
    return evaluation, records, trade_review(records)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("evaluate", help="all sessions so far (after each afternoon session)")
    report = sub.add_parser("report", help="a period report")
    report.add_argument("--period", choices=PERIODS)
    report.add_argument("--end", help="a date inside the period (default: yesterday)")
    report.add_argument("--auto", action="store_true", help="the reports due today (nightly start)")
    args = parser.parse_args(argv)
    out = args.root / "output" / "paper_learning"
    out.mkdir(parents=True, exist_ok=True)
    if args.command == "evaluate":
        evaluation, records, review = run_evaluation(args.root)
        (out / "evaluation_latest.json").write_text(json.dumps(evaluation, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "category_findings_latest.json").write_text(json.dumps(  # shared with every agent
            evaluation["category_findings"], ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "live_track_record_latest.json").write_text(json.dumps(
            evaluation["live_track_record_shadow"], ensure_ascii=False, indent=2), encoding="utf-8")
        first = min((r["session_date"] for r in records), default=str(date.today()))
        (out / "evaluation_latest.md").write_text(render_report(
            "day", "μέχρι σήμερα", date.fromisoformat(first), date.today(), evaluation, review,
            evaluation["lesson_candidates"]), encoding="utf-8")
        print(json.dumps({"sessions": evaluation["sessions"], "trades": evaluation["trades"],
                          "lessons": len(evaluation["lesson_candidates"])}))
        return 0
    if args.auto:
        jobs = due_periods(date.today())
    elif args.period:
        jobs = [(args.period, date.fromisoformat(args.end) if args.end else date.today() - timedelta(days=1))]
    else:
        parser.error("report needs --period or --auto")
    reports = out / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    for period, end in jobs:
        start, stop, label = period_bounds(period, end)
        evaluation, records, review = run_evaluation(args.root, since=start, until=stop, write_lessons=False)
        text = render_report(period, label, start, stop, evaluation, review, [])
        (reports / f"{period}_{label}.md").write_text(text, encoding="utf-8")
        (reports / f"{period}_latest.md").write_text(text, encoding="utf-8")
        print(f"[REPORT] {period} {label}: {evaluation['trades']} trades")
    if not jobs:
        print("[REPORT] nothing due today")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
