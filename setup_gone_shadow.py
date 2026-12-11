"""Shadow: the week exit ``setup_gone`` without the "extended" rejects (owner 2026-12-11, RULES_REVIEW section 33).

The controlled_breakout review (docs/CONTROLLED_BREAKOUT_SWING_REVIEW_2026-12.md, s.2b) found that the week class of
the four state playbooks holds one night: the playbook penalises the stock that rose (20-day range position above 92,
RSI > 72, timing ``already_extended``), so a breakout that worked on day one is rejected that night and
``thesis_exit`` closes it at the next open. This lab replays every long candidate of those playbooks on the archived
nightly boards, week class, with two rules through ``thesis_exit.replay``:

* ``thesis``: as live;
* ``thesis_no_extension``: a reject of the stock's own playbook does not count as ``setup_gone`` when that night's
  row is extended (any of the three marks above). A row whose three marks are all unknown is not extended: the
  live rule applies, unknown is never "extended".

Only the candidates on which the two rules exit differently are cases. Yardsticks: excess over SPY from the entry
open to the exit, and beta-adjusted (beta of 252 sessions before the entry against SPY; unknown beta stays out of
that yardstick, never beta 1). Pre-registered on 2026-12-11: only entries from ``JUDGED_FROM`` are judged, older
ones are shown as in-sample. The test is section 8's: at least ``MIN_CASES`` cases on ``MIN_SESSIONS`` sessions,
mean difference (no_extension minus thesis) >= ``MIN_EFFECT`` points and the Wilson lower bound of "no_extension
better" above 50%, on both yardsticks. The first final verdict is locked (``shadow_verdict_lock``). Read-only: it
writes its own report only and changes no exit, score or order; moving the rule into ``thesis_exit`` stays the
owner's decision, made with Claude.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import holding_shadow
import shadow_verdict_lock as vl
import thesis_exit as te

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "strategy_lab"
EXTRA_FIELDS = ("technical_timing", "price_position_20d_pct", "rsi_14")
RANGE_EXTENDED, RSI_EXTENDED = 92.0, 72.0  # the controlled_breakout penalty marks (yankos_playbooks.json)
JUDGED_FROM = date(2026, 12, 14)  # the first session after the registration of 2026-12-11
DEADLINE = "2027-03-31"
MIN_CASES, MIN_SESSIONS, MIN_EFFECT, WILSON_FLOOR = 30, 10, 0.5, 0.5
# the same beta yardstick as the other shadows (code review 2026-12-11: 60 was looser than their 120 of 252)
BETA_SESSIONS, BETA_MIN = holding_shadow.BETA_SESSIONS, holding_shadow.BETA_MIN
PASS, NO_GAIN, COLLECTING = "extension exit hurts", "no clear gain", "collecting"
FINAL = (PASS, NO_GAIN, vl.DEADLINE_VERDICT)
LOCK_KEY = "setup_gone_shadow:week:no_extension"
CLASS = "week"


def _f(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def extended(row: dict[str, Any]) -> bool:
    """Any of the playbook's stretch marks; unknown marks are not marks."""
    if str(row.get("technical_timing") or "") == "already_extended":
        return True
    position, rsi = _f(row.get("price_position_20d_pct")), _f(row.get("rsi_14"))
    return (position is not None and position > RANGE_EXTENDED) or (rsi is not None and rsi > RSI_EXTENDED)


def strip_extended_rejects(board: te.Board) -> te.Board:
    """The same board with each extended reject of a state playbook turned neutral (``watch``)."""
    out: te.Board = {}
    for agent, table in board.items():
        out[agent] = {}
        for ticker, rows in table.items():
            out[agent][ticker] = [
                {**r, "signal_verdict": "watch"}
                if r.get("playbook_name") in te.STATE_PLAYBOOKS and r.get("signal_verdict") == "reject" and extended(r)
                else r for r in rows]
    return out


def load_boards(runs_dir: Path = te.RUNS_DIR) -> list[tuple[date, te.Board]]:
    """``thesis_exit.load_boards`` with the three stretch marks kept on each row."""
    fields = tuple(te.FIELDS) + EXTRA_FIELDS
    boards = []
    for folder in sorted(p for p in runs_dir.iterdir() if p.is_dir()) if runs_dir.is_dir() else []:
        match = te.RUN_NAME.match(folder.name)
        if not match:
            continue
        board: te.Board = {}
        for agent in te.AGENTS:
            try:
                rows = json.loads((folder / "artifacts" / f"{agent}_strategy_latest.json").read_text(
                    encoding="utf-8")).get("results") or []
            except (OSError, ValueError):
                rows = []
            if len(rows) < te.MIN_BOARD_ROWS:
                board = {}
                break
            table: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                ticker = str(row.get("ticker") or "").upper()
                if ticker:
                    table.setdefault(ticker, []).append({k: row.get(k) for k in fields})
            board[agent] = table
        if board:
            boards.append((datetime.strptime(match.group(1), "%Y%m%d").date(), board))
    return boards


def beta(close: np.ndarray, spy_close: np.ndarray, start: int) -> float | None:
    """Beta of the daily close returns before session ``start`` against SPY; None with fewer than BETA_MIN."""
    lo = max(0, start - BETA_SESSIONS - 1)
    a, b = close[lo:start], spy_close[lo:start]
    if len(a) < 2:
        return None
    ra, rb = a[1:] / a[:-1] - 1, b[1:] / b[:-1] - 1
    ok = np.isfinite(ra) & np.isfinite(rb)
    if ok.sum() < BETA_MIN:
        return None
    ra, rb = ra[ok], rb[ok]
    var = float(np.var(rb))
    return float(np.cov(ra, rb, bias=True)[0, 1] / var) if var > 0 else None


def cases(boards: list[tuple[date, te.Board]], price_dir: Path, load=None) -> pd.DataFrame:
    """One row per long state-playbook candidate on which the two rules exit differently."""
    import price_history_store as phs

    load = load or (lambda ticker: phs.load(ticker, price_dir))
    spy = load("SPY")
    columns = ["agent", "playbook", "ticker", "session", "thesis_exit", "noext_exit", "thesis_excess", "noext_excess",
               "thesis_beta", "noext_beta", "beta", "in_sample"]
    if spy is None or not boards:
        return pd.DataFrame(columns=columns)
    stripped = [(d, strip_extended_rejects(b)) for d, b in boards]
    by_ticker: dict[str, list[tuple[date, dict[str, Any]]]] = {}
    for run_date, board in boards:
        for opening in te.openings(board):
            if opening["direction"] == "long" and opening["playbook"] in te.STATE_PLAYBOOKS:
                by_ticker.setdefault(opening["ticker"], []).append((run_date, opening))
    out = []
    for ticker, items in by_ticker.items():
        frame = load(ticker)
        if frame is None:
            continue
        frame = frame[["Open", "High", "Low", "Close"]].dropna()
        dates = frame.index.date
        nights, nights_noext = te.nightly_sessions(boards, dates), te.nightly_sessions(stripped, dates)
        spy_open = spy["Open"].reindex(frame.index).to_numpy(float)
        spy_close = spy["Close"].reindex(frame.index).to_numpy(float)
        close = frame["Close"].to_numpy(float)
        seen: set[tuple[Any, ...]] = set()
        for run_date, opening in items:
            start = int((dates < run_date).sum())
            key = (start, opening["agent"], opening["playbook"])
            if start >= len(frame) or key in seen:
                continue
            seen.add(key)
            live = te.replay(frame, start, CLASS, "thesis", opening, nights)
            alt = te.replay(frame, start, CLASS, "thesis", opening, nights_noext)
            if live is None or alt is None or (live["exit_index"], live["exit_reason"], live["result_pct"]) == (
                    alt["exit_index"], alt["exit_reason"], alt["result_pct"]):
                continue  # same day at another price is still a case (a stop hit after the open; review 2026-12-11)
            s0 = spy_open[start]
            benches = [(spy_close[r["exit_index"]] / s0 - 1) * 100 for r in (live, alt)]
            if not all(np.isfinite(x) for x in benches):
                continue
            b = beta(close, spy_close, start)
            out.append({"agent": opening["agent"], "playbook": opening["playbook"], "ticker": ticker,
                        "session": dates[start], "thesis_exit": live["exit_reason"], "noext_exit": alt["exit_reason"],
                        "thesis_excess": live["result_pct"] - benches[0], "noext_excess": alt["result_pct"] - benches[1],
                        "thesis_beta": np.nan if b is None else live["result_pct"] - b * benches[0],
                        "noext_beta": np.nan if b is None else alt["result_pct"] - b * benches[1],
                        "beta": np.nan if b is None else b, "in_sample": dates[start] < JUDGED_FROM})
    return pd.DataFrame(out, columns=columns)


def wilson_lower(wins: int, n: int, z: float = 1.96) -> float | None:
    if n <= 0:
        return None
    p = wins / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)


def yardstick(frame: pd.DataFrame, live: str, alt: str) -> dict[str, Any]:
    sub = frame[[live, alt, "session"]].dropna()
    diff = sub[alt] - sub[live]
    n, wins = int(len(diff)), int((diff > 0).sum())
    lower = wilson_lower(wins, n)
    return {"cases": n, "sessions": int(sub["session"].nunique()),
            "mean_difference": round(float(diff.mean()), 3) if n else None,
            "better_share": round(wins / n, 3) if n else None,
            "wilson_lower": None if lower is None else round(lower, 3),
            "passes": bool(n >= MIN_CASES and sub["session"].nunique() >= MIN_SESSIONS and diff.mean() >= MIN_EFFECT
                           and lower is not None and lower > WILSON_FLOOR)}


def judge(frame: pd.DataFrame, today: date | None = None) -> dict[str, Any]:
    judged = frame[~frame["in_sample"].astype(bool)] if len(frame) else frame
    excess = yardstick(judged, "thesis_excess", "noext_excess")
    adjusted = yardstick(judged, "thesis_beta", "noext_beta")
    full = all(y["cases"] >= MIN_CASES and y["sessions"] >= MIN_SESSIONS for y in (excess, adjusted))
    if full:
        verdict = PASS if excess["passes"] and adjusted["passes"] else NO_GAIN
    elif (today or date.today()) > date.fromisoformat(DEADLINE):
        verdict = vl.DEADLINE_VERDICT
    else:
        verdict = COLLECTING
    return {"verdict": verdict, "judged": {"excess": excess, "beta_adjusted": adjusted}}


def run(runs_dir: Path, price_dir: Path, *, root: Path = ROOT, write_lock: bool = True) -> dict[str, Any]:
    frame = cases(load_boards(runs_dir), price_dir)
    result = judge(frame)
    held = vl.apply(root, LOCK_KEY, result["verdict"], result["judged"], final=FINAL, deadline=DEADLINE,
                    write=write_lock)
    in_sample = frame[frame["in_sample"].astype(bool)] if len(frame) else frame
    return {"schema": "ecosystem.setup_gone_shadow.v1", "generated_at": datetime.now(timezone.utc).isoformat(),
            "registered": "2026-12-11", "judged_from": str(JUDGED_FROM), "deadline": DEADLINE,
            "test": {"min_cases": MIN_CASES, "min_sessions": MIN_SESSIONS, "min_effect": MIN_EFFECT,
                     "wilson_floor": WILSON_FLOOR},
            "verdict": held["verdict"], "judged": held["judged"], "today": held["today"], "lock": held["lock"],
            "in_sample": {"excess": yardstick(in_sample, "thesis_excess", "noext_excess"),
                          "beta_adjusted": yardstick(in_sample, "thesis_beta", "noext_beta")},
            "cases_total": int(len(frame)),
            "exits": frame.groupby(["thesis_exit", "noext_exit"]).size().rename("n").reset_index().to_dict("records")
            if len(frame) else []}


def render(report: dict[str, Any]) -> str:
    def line(label: str, y: dict[str, Any]) -> str:
        return (f"| {label} | {y['cases']} | {y['sessions']} | {y['mean_difference']} | {y['better_share']} | "
                f"{y['wilson_lower']} |")

    judged = report.get("judged") or {}
    lines = ["# Shadow: έξοδος `setup_gone` χωρίς «τέντωμα» (εβδομάδα, τέσσερα state playbooks, long)", "",
             f"Προεγγραφή {report['registered']}. Κρίνονται είσοδοι από {report['judged_from']}, προθεσμία "
             f"{report['deadline']}. Ετυμηγορία: **{report['verdict']}** (σήμερα: {report['today']}).", "",
             "Μέτρο: διαφορά «χωρίς τέντωμα» μείον «όπως ζωντανά», μόνο όπου οι δύο κανόνες βγαίνουν διαφορετικά. Τεστ "
             f"§8: ≥ {MIN_CASES} περιπτώσεις σε ≥ {MIN_SESSIONS} συνεδρίες, διαφορά ≥ {MIN_EFFECT}, Wilson > 50%, "
             "και στα δύο μέτρα.", "",
             "| δείγμα | περιπτώσεις | συνεδρίες | μέση διαφορά | καλύτερο % | Wilson κάτω |", "|---|---|---|---|---|---|"]
    for key, label in (("excess", "κρίση · υπέρβαση SPY"), ("beta_adjusted", "κρίση · με beta")):
        if key in judged:
            lines.append(line(label, judged[key]))
    for key, label in (("excess", "εντός δείγματος · υπέρβαση SPY"), ("beta_adjusted", "εντός δείγματος · με beta")):
        lines.append(line(label, report["in_sample"][key]))
    lines += ["", "Το εντός δείγματος (πριν την προεγγραφή) δεν μετρά στην κρίση. Τίποτα δεν αλλάζει στις εξόδους "
              "χωρίς την απόφαση του ιδιοκτήτη."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    import price_history_store as phs

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=te.RUNS_DIR)
    parser.add_argument("--dir", type=Path, default=phs.DEFAULT_DIR)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    report = run(args.runs, args.dir)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "setup_gone_shadow_latest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                                       default=str), encoding="utf-8")
    (args.out / "setup_gone_shadow_latest.md").write_text(render(report), encoding="utf-8")
    print(json.dumps({"verdict": report["verdict"], "cases": report["cases_total"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
