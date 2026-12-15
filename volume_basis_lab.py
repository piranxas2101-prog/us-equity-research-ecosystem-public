"""T3 (rules review): what should Miltos compare the volume of a break with? Read-only lab, no order.

Two bases for the participation check of ``entry_confirmation_rules`` on the same records: ``last_bars`` (live: the 20
bars before it) and ``same_slot`` (the same 15-minute slot of the 20 sessions before). Everything else stays the same.
The method was written and approved by the owner before any result on these sessions (2026-12-15):
``docs/superpowers/specs/2026-12-15-t3-volume-basis-design.md``.

* Sample: 2026-10-26..2026-12-14, only what Miltos still judges after 2026-12-21 (shorts, and longs outside the swing
  playbooks, which then enter at the open). The seven sessions that raised the question are described, never judged.
* Entry: the bar starting at t is seen at about t+31 minutes, so at the open of the bar t+30; exit at the 15:45 open
  (15 minutes before the close); excess over SPY on the same interval. A basis that does not enter scores 0.
* Unknown stays unknown: a decision that needs a missing bar, average or RSI takes the record out of both bases.
* Judged once: 95% interval of the session-mean difference (whole sessions resampled) clear of 0, at least
  ``MIN_EFFECT`` points per decision that changes, and the same sign on the approvals.

"Still holding" and the IEX candle are not replayed, so live entries are fewer, under either basis. Bars come from
Alpaca's market data API (read-only, the owner's approval of 2026-12-15) only with ``download``; ``evaluate`` reads
the stored ones, and Jarvis reads only the stored result. Switching the basis is the owner's decision.

    python volume_basis_lab.py download
    python volume_basis_lab.py evaluate
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import gzip
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable
from zoneinfo import ZoneInfo

import numpy as np

import entry_confirmation_rules as rules
import trading_clock

ROOT = Path(__file__).resolve().parent
NEW_YORK = ZoneInfo("America/New_York")
BARS_DIR = Path("data") / "volume_basis_bars"
OUT = Path("output") / "strategy_lab" / "volume_basis_latest"
FIRST_LOOK = ("2026-10-15", "2026-10-23")  # the sessions of the October measurement: described only
SAMPLE = ("2026-10-26", "2026-12-14")
BARS_FROM, BARS_TO = "2026-09-16T13:00:00Z", "2026-12-14T21:00:00Z"
KINDS = ("trade", "approved_not_entered", "koulis_left_out", "shadow_candidate")
APPROVED = ("trade", "approved_not_entered")
BASES = ("last_bars", "same_slot")
HISTORY_HOURS = 96   # what the live confirmation reads before a bar (alpaca_paper_trader.fetch_intraday_bars)
SEEN_AFTER = timedelta(minutes=30)
MIN_SESSIONS, MAX_UNKNOWN, MIN_EFFECT = 25, 0.20, 0.25
BOOT = 10000


def clock(day: date) -> tuple[str, str]:
    """(last entry, exit) New York time: an hour and 15 minutes before the session's close."""
    close = trading_clock.session(day)[1]
    return tuple((close - timedelta(minutes=m)).strftime("%H:%M") for m in (60, 15))


def sample(root: Path, first: str = SAMPLE[0], last: str = SAMPLE[1]) -> list[dict[str, Any]]:
    """One row per session, stock and side that Miltos will still judge, in order."""
    config = json.loads((root / "scanner_config.json").read_text(encoding="utf-8-sig"))
    swing = set(config["paper_session"]["swing_long_playbooks"])
    path = root / "data" / "paper_learning.db"
    with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=60)) as conn:
        rows = conn.execute("SELECT session_date, kind, record_json FROM paper_trade_ledger"
                            " WHERE session_date BETWEEN ? AND ?", (first, last)).fetchall()
    found: dict[tuple[str, str, str], bool] = {}
    for session, kind, text in rows:
        if kind not in KINDS or trading_clock.session(date.fromisoformat(session)) is None:
            continue
        record = json.loads(text)
        ticker, direction = record.get("ticker"), record.get("direction")
        if not ticker or direction not in ("long", "short"):
            continue
        if direction == "long" and record.get("playbook") in swing:
            continue
        key = (session, str(ticker), direction)
        found[key] = found.get(key, False) or kind in APPROVED
    return [{"session": s, "ticker": t, "direction": d, "approved": found[(s, t, d)]} for s, t, d in sorted(found)]


def passes(checks: dict[str, Any], ratio: float | None) -> bool | None:
    """The replayed checks under one basis: False waits, None could not be judged."""
    values = [checks.get("trigger"), checks.get("momentum"), None if ratio is None else ratio >= rules.VOLUME_MIN]
    return False if False in values else None if None in values else True


def replay(bars: list[dict[str, Any]], spy: list[dict[str, Any]], day: date, direction: str) -> dict[str, Any]:
    """Both bases (and no volume check) on one record; ``known`` False with the reason when one cannot be judged."""
    today = [k for k, b in enumerate(bars) if b["t"].date() == day]
    if len(today) < 2:
        return {"known": False, "reason": "no_session_bars"}
    last_entry, exit_at = clock(day)
    profile = rules.slot_profile(bars, before=day.isoformat(), parse=lambda t: t, tz=NEW_YORK)
    opens = {b["t"].strftime("%H:%M"): b["o"] for b in (bars[k] for k in today)}
    spy_opens = {b["t"].strftime("%H:%M"): b["o"] for b in spy if b["t"].date() == day}
    sign = -1.0 if direction == "short" else 1.0
    out: dict[str, Any] = {}
    for n in range(1, len(today)):
        latest = bars[today[n]]
        entry_at = (latest["t"] + SEEN_AFTER).strftime("%H:%M")
        if entry_at > last_entry or len(out) == 3:
            break
        since = latest["t"] + timedelta(minutes=15) - timedelta(hours=HISTORY_HOURS)
        history = [b for b in bars[max(0, today[n] - 200):today[n] + 1] if b["t"] >= since]
        checks = rules.evaluate(direction, history, None, session_bars=[bars[k] for k in today[:n + 1]],
                                parse=lambda t: t, volume_profile=profile, tz=NEW_YORK)["checks"]
        for basis, ratio in (("last_bars", checks.get("volume_x_last_bars")),
                             ("same_slot", checks.get("volume_x_same_slot")), ("no_volume", rules.VOLUME_MIN)):
            if basis in out:
                continue
            verdict = passes(checks, ratio)
            if verdict is None:
                return {"known": False, "reason": f"{basis}_unknown"}
            if verdict:
                prices = (opens.get(entry_at), opens.get(exit_at), spy_opens.get(entry_at), spy_opens.get(exit_at))
                if None in prices:
                    return {"known": False, "reason": "entry_or_exit_bar_missing"}
                entry, leave, spy_entry, spy_leave = prices
                out[basis] = {"entry_at": entry_at,
                              "excess_pct": sign * ((leave / entry) - (spy_leave / spy_entry)) * 100}
    for basis in (*BASES, "no_volume"):
        out.setdefault(basis, {"entry_at": None, "excess_pct": 0.0})
    return {"known": True, **out}


def _session_means(rows: list[dict[str, Any]]) -> np.ndarray:
    by: dict[str, list[float]] = {}
    for r in rows:
        by.setdefault(r["session"], []).append(r["same_slot"]["excess_pct"] - r["last_bars"]["excess_pct"])
    return np.array([np.mean(by[s]) for s in sorted(by)])


def interval(values: np.ndarray) -> list[float] | None:
    if len(values) < 2:
        return None
    draws = np.random.default_rng(13).integers(0, len(values), size=(BOOT, len(values)))
    return [round(float(x), 4) for x in np.percentile(values[draws].mean(axis=1), [2.5, 97.5])]


def judge(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The pre-registered test: same_slot minus last_bars."""
    known = [r for r in rows if r["known"]]
    share = 1 - len(known) / len(rows) if rows else 1.0
    means = _session_means(known)
    changed = [r["same_slot"]["excess_pct"] - r["last_bars"]["excess_pct"] for r in known
               if r["same_slot"]["entry_at"] != r["last_bars"]["entry_at"]]
    approved = _session_means([r for r in known if r["approved"]])
    out = {"records": len(rows), "known": len(known), "unknown_share": round(share, 4), "sessions": len(means),
           "mean_difference": round(float(means.mean()), 4) if len(means) else None, "interval_95": interval(means),
           "changed_decisions": len(changed),
           "per_changed_decision": round(float(np.mean(changed)), 4) if changed else None,
           "approved_mean_difference": round(float(approved.mean()), 4) if len(approved) else None}
    if len(means) < MIN_SESSIONS or share > MAX_UNKNOWN:
        return {**out, "verdict": "insufficient"}
    low, high = out["interval_95"]
    for sign, verdict in ((1, "same_slot_better"), (-1, "last_bars_better")):
        clear = low > 0 if sign > 0 else high < 0
        if (clear and changed and len(approved) and sign * float(np.mean(changed)) >= MIN_EFFECT
                and sign * float(approved.mean()) > 0):
            return {**out, "verdict": verdict}
    return {**out, "verdict": "no_clear_difference"}


def describe(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """What each basis did. Description only, never part of the verdict."""
    known, out = [r for r in rows if r["known"]], {}
    for basis in (*BASES, "no_volume"):
        entered = [r[basis] for r in known if r[basis]["entry_at"]]
        results = [e["excess_pct"] for e in entered]
        out[basis] = {"entries": len(entered),
                      "mean_excess_pct": round(float(np.mean(results)), 3) if results else None,
                      "won_pct": round(100 * float(np.mean([x > 0 for x in results])), 1) if results else None,
                      "median_entry": sorted(e["entry_at"] for e in entered)[len(entered) // 2] if entered else None}
    return out


def _file(folder: Path, ticker: str) -> Path:
    return folder / f"{ticker.replace('/', '_')}.json.gz"


def download(tickers: list[str], folder: Path, get: Callable[[dict[str, Any]], dict[str, Any]], *,
             pause: float = 0.5) -> int:
    """Store the regular-session SIP bars of every stock not stored yet; a stock without bars is stored empty."""
    folder.mkdir(parents=True, exist_ok=True)
    todo, requests = [t for t in tickers if not _file(folder, t).exists()], 0
    for start in range(0, len(todo), 25):
        group = {t.replace("-", "."): t for t in todo[start:start + 25]}
        query = {"symbols": ",".join(group), "timeframe": "15Min", "feed": "sip", "adjustment": "split",
                 "start": BARS_FROM, "end": BARS_TO, "limit": 10000}
        bars: dict[str, list[dict[str, Any]]] = {s: [] for s in group}
        token = None
        while True:
            payload = get({**query, **({"page_token": token} if token else {})})
            requests += 1
            for symbol, page in (payload.get("bars") or {}).items():
                bars[symbol].extend(page or [])
            token = payload.get("next_page_token")
            time.sleep(pause)
            if not token:
                break
        for symbol, ticker in group.items():
            kept = [[b["t"], b.get("o"), b.get("h"), b.get("l"), b.get("c"), b.get("v")]
                    for b in rules.regular_hours(bars[symbol], parse=_moment, tz=NEW_YORK)]
            temporary = _file(folder, ticker).with_suffix(".tmp")
            temporary.write_bytes(gzip.compress(json.dumps(kept).encode("utf-8")))
            temporary.replace(_file(folder, ticker))
        print(f"[T3] {min(start + 25, len(todo))}/{len(todo)} stocks, {requests} requests", flush=True)
    return requests


def _moment(stamp: Any) -> datetime:
    return datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))


def stored(folder: Path, ticker: str) -> list[dict[str, Any]]:
    path = _file(folder, ticker)
    if not path.exists():
        return []
    rows = json.loads(gzip.decompress(path.read_bytes()))
    bars = [{"t": _moment(t).astimezone(NEW_YORK), "o": o, "h": h, "l": low, "c": c, "v": v}
            for t, o, h, low, c, v in rows]
    return sorted((b for b in bars if b["o"]), key=lambda b: b["t"])


def run(records: list[dict[str, Any]], folder: Path) -> list[dict[str, Any]]:
    spy, by_ticker, out = stored(folder, "SPY"), {}, []
    for r in records:
        by_ticker.setdefault(r["ticker"], []).append(r)
    for ticker in sorted(by_ticker):
        bars = stored(folder, ticker)
        for r in by_ticker[ticker]:
            out.append({**r, **replay(bars, spy, date.fromisoformat(r["session"]), r["direction"])})
    return out


VERDICT_GR = {"same_slot_better": "η ίδια ώρα των προηγούμενων συνεδριών κρίνει καλύτερα",
              "last_bars_better": "η σημερινή βάση (20 προηγούμενα 15λεπτα) κρίνει καλύτερα",
              "no_clear_difference": "καμία καθαρή διαφορά: μένει η σημερινή βάση",
              "insufficient": "δεν φτάνει το δείγμα"}
BASIS_GR = {"last_bars": "20 προηγούμενα 15λεπτα (σήμερα)", "same_slot": "ίδια ώρα, 20 συνεδρίες",
            "no_volume": "χωρίς έλεγχο όγκου"}


def render(report: dict[str, Any]) -> str:
    t = report["test"]
    lines = ["# T3: με τι συγκρίνει ο Miltos τον όγκο", "",
             f"Συμπέρασμα: **{VERDICT_GR[report['verdict']]}**.", "",
             f"{t['sessions']} συνεδρίες ({SAMPLE[0]} ως {SAMPLE[1]}), {t['known']} από {t['records']} εγγραφές "
             f"γνωστές. Διαφορά «ίδια ώρα» μείον «σήμερα» ανά συνεδρία: {t['mean_difference']} μονάδες, διάστημα 95% "
             f"{t['interval_95']}. Άλλαξαν {t['changed_decisions']} αποφάσεις, {t['per_changed_decision']} μονάδες η "
             f"καθεμία. Στις εγκρίσεις: {t['approved_mean_difference']}.", "",
             "Μόνο περιγραφή από εδώ και κάτω (υπέρβαση έναντι SPY ανά είσοδο):", "",
             "| δείγμα | βάση | είσοδοι | μέση υπέρβαση % | κερδισμένες % | διάμεση ώρα |", "|---|---|---|---|---|---|"]
    for name, part in report["description"].items():
        lines += [f"| {name} | {BASIS_GR[b]} | {v['entries']} | {v['mean_excess_pct']} | {v['won_pct']} | "
                  f"{v['median_entry']} |" for b, v in part.items()]
    lines += ["", f"Άγνωστα: {report['unknown_reasons']}.", "",
              "Δεν ξαναπαίζεται το «κρατά ακόμη» ούτε το σπάσιμο στα κεριά IEX. Μόνο έρευνα: η βάση αλλάζει μόνο με "
              "απόφαση του ιδιοκτήτη."]
    return "\n".join(lines) + "\n"


def evaluate(root: Path) -> dict[str, Any]:
    folder = root / BARS_DIR
    rows = run(sample(root), folder)
    old = run(sample(root, *FIRST_LOOK), folder)
    test = judge(rows)
    report = {"schema": "ecosystem.volume_basis_lab.v1", "generated_at": datetime.now(timezone.utc).isoformat(),
              "verdict": test["verdict"], "test": test, "sample": list(SAMPLE),
              "unknown_reasons": dict(Counter(r["reason"] for r in rows if not r["known"])),
              "description": {"όλα": describe(rows), "short": describe([r for r in rows if r["direction"] == "short"]),
                              "long": describe([r for r in rows if r["direction"] == "long"]),
                              "εγκρίσεις": describe([r for r in rows if r["approved"]]),
                              "Οκτώβριος (7 συνεδρίες)": describe(old)}}
    out = root / OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    out.with_suffix(".md").write_text(render(report), encoding="utf-8")
    return report


def again(call: Callable[[], Any], *, tries: int = 4, wait: float = 5.0) -> Any:
    """A dropped connection is tried again; an answer of the server that refuses (HTTP error) is not."""
    from urllib.error import HTTPError

    for attempt in range(1, tries + 1):
        try:
            return call()
        except HTTPError:
            raise
        except OSError:  # URLError, reset, timeout
            if attempt == tries:
                raise
            time.sleep(wait * attempt)


def _market_data(root: Path) -> Callable[[dict[str, Any]], dict[str, Any]]:
    import os
    from urllib import parse, request

    from research_workflow_orchestrator import load_env

    load_env(root / ".env")  # Alpaca keys, never printed
    headers = {"APCA-API-KEY-ID": os.environ["ALPACA_API_KEY_ID"].strip(),
               "APCA-API-SECRET-KEY": os.environ["ALPACA_API_SECRET_KEY"].strip(), "Accept": "application/json"}

    def get(query: dict[str, Any]) -> dict[str, Any]:
        url = f"https://data.alpaca.markets/v2/stocks/bars?{parse.urlencode(query)}"

        def read() -> dict[str, Any]:
            with request.urlopen(request.Request(url, headers=headers), timeout=60) as response:
                return json.loads(response.read() or b"{}")
        return again(read)
    return get


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("download", "evaluate"))
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.command == "download":
        tickers = {r["ticker"] for r in sample(root) + sample(root, *FIRST_LOOK)}
        print(json.dumps({"requests": download(["SPY", *sorted(tickers)], root / BARS_DIR, _market_data(root))}))
        return 0
    report = evaluate(root)
    print(json.dumps({"verdict": report["verdict"], **report["test"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
