"""Review lab of two Yankos shorts: ``mean_reversion_overextension`` and ``failed_breakout_reversal``. Research only.

Owner 2026-12-22 («ξεκίνα και την ανασκόπηση για τα δύο short του Yankos»). Read-only: it reads the price store, runs
the live rules (``daily_strategies.score_history``) on every stored stock and writes only to ``--out``. It changes no
score, limit or order.

**Protocol, written on 2026-12-23 before the first run.**

* A signal is a session whose short score reaches the traders' threshold (7.35), on a stock priced and traded enough.
  Two universes: ``lab`` (the strategy lab's: price >= 3, 20-day dollar volume >= 2M) and ``tradable`` (sections
  25-36: price >= 5, 60-day median dollar volume >= 5M). The verdict is read on ``tradable``.
* Entry at the next session's open (the best a trader can do), exit at the close of session 1, 3, 5, 10, 15, 20, 40
  or 60, the entry session counted as the first.
* Yardsticks: the short's excess over SPY, and **beta-adjusted** (beta of the 252 sessions up to the signal, at least
  120 returns, else unknown). The edge is the beta-adjusted result minus (a) the same day's average short over the
  universe and (b) the same stock's average short on all its sessions.
* Overlap: a new signal in a stock waits until the earlier trade of the same horizon has closed; one observation per
  session (the day's mean); circular block bootstrap over the sessions with blocks of max(21, 2 x horizon).
* Costs: ``round_trip_cost`` by dollar volume. The borrow fee is not stored: the break-even yearly fee is reported.
* **Four judged tests** (Holm over the four, two-sided, net of costs, beta-adjusted against the same-day universe):
  overextension at 10 and 20 sessions, failed breakout at 20 and 60. Everything else is descriptive.
* The live exits (``live_exit``): the monitor's widening stop, the market shock, the plan's horizon.
* These five years already chose the strategies: nothing here is out of sample. No parameter is searched.

    short_review_lab.py scan --prices <price_history> --out <dir> [--workers 3]   # one pass over the store
    short_review_lab.py report --out <dir>                                        # tables from the saved pass
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Iterable

import numpy as np
import pandas as pd

import daily_strategies as ds
import thesis_exit

STRATEGIES = ("mean_reversion_overextension", "failed_breakout_reversal")
HORIZONS = (1, 3, 5, 10, 15, 20, 40, 60)
JUDGED = (("mean_reversion_overextension", 10), ("mean_reversion_overextension", 20),
          ("failed_breakout_reversal", 20), ("failed_breakout_reversal", 60))
SHORT_THRESHOLD = 7.35
PLAN_SESSIONS = 60  # what holding_horizon.decide gives both shorts on the curve of 2026-12-19
BETA_SESSIONS, BETA_MIN = 252, 120
UNIVERSES = ("lab", "tradable")
MIN_DAY_STOCKS = 200  # a same-day universe mean over fewer stocks is unknown
MIN_BLOCKS = 5
SPLIT_RATIOS = (2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 35, 40, 50, 60, 75, 80, 100)
BOOT = 4000


# ---------------------------------------------------------------- arithmetic

def short_outcomes(o: np.ndarray, c: np.ndarray, spy_o: np.ndarray, spy_c: np.ndarray, beta: np.ndarray,
                   horizon: int) -> dict[str, np.ndarray]:
    """Per signal session i: the short sold at the open of i+1 and covered at the close of i+horizon, in percent;
    against SPY and beta-adjusted. NaN when a bar or the beta is missing."""
    n = len(c)
    raw, bench = np.full(n, np.nan), np.full(n, np.nan)
    if n > horizon:
        last = n - horizon
        with np.errstate(divide="ignore", invalid="ignore"):
            raw[:last] = -(c[horizon:] / o[1:last + 1] - 1) * 100
            bench[:last] = (spy_c[horizon:] / spy_o[1:last + 1] - 1) * 100
    return {"raw": raw, "spy": raw + bench, "beta": raw + beta * bench}


def rolling_beta(stock: np.ndarray, market: np.ndarray) -> np.ndarray:
    """Beta at session i from the ``BETA_SESSIONS`` daily returns up to and including i (>= ``BETA_MIN``)."""
    s, m = pd.Series(stock, dtype=float), pd.Series(market, dtype=float)
    m = m.where(s.notna())
    window = {"window": BETA_SESSIONS, "min_periods": BETA_MIN}
    variance = m.rolling(**window).var()
    return (s.rolling(**window).cov(m) / variance.where(variance > 0)).to_numpy()


def live_exit(o: np.ndarray, h: np.ndarray, c: np.ndarray, start: int, sessions: int, atr_pct: float,
              shocks: Iterable[int]) -> tuple[float, int, str] | None:
    """(price, sessions held, reason) of a short opened at the open of ``start`` under the monitor's own rules: the
    widening stop of the sessions held so far, a market shock against a short (at that close), the plan's horizon.
    The nightly thesis check needs the archived boards and is not replayed. None without the bars."""
    entry = o[start]
    for j in range(start, start + sessions):
        if j >= len(c) or not (np.isfinite(c[j]) and np.isfinite(h[j]) and np.isfinite(o[j])):
            return None
        held = j - start + 1
        stop = thesis_exit.scaled_stop(atr_pct, held)
        if stop is not None:
            level = entry * (1 + stop)
            if o[j] >= level and j > start:
                return float(o[j]), held, "stop"
            if h[j] >= level:
                return float(level), held, "stop"
        if j in shocks:
            return float(c[j]), held, "market_shock"
    return float(c[start + sessions - 1]), sessions, "horizon"


def non_overlapping(symbols: Iterable[str], positions: Iterable[int], horizon: int) -> np.ndarray:
    """True for the signals taken when a stock holds one trade at a time (rows sorted by position in a stock)."""
    free: dict[str, int] = {}
    keep = []
    for symbol, position in zip(symbols, positions):
        ok = position >= free.get(symbol, -1)
        if ok:
            free[symbol] = position + horizon  # its close is at position + horizon; the next entry is after it
        keep.append(ok)
    return np.array(keep, dtype=bool)


def block_test(values: np.ndarray, block: int, seed: int = 11) -> dict[str, Any]:
    """Mean of one value per session (in time order), its 95% interval and two-sided p from a circular block
    bootstrap. Fewer than ``MIN_BLOCKS`` blocks: no interval."""
    values = np.asarray(values, float)
    values = values[np.isfinite(values)]
    n = len(values)
    out: dict[str, Any] = {"mean": float(values.mean()) if n else None, "n": n, "lo": None, "hi": None, "p": None}
    if n < MIN_BLOCKS * block:
        return out
    rng = np.random.default_rng(seed)
    wrapped = np.concatenate([[0.0], np.cumsum(np.concatenate([values, values[:block]]))])
    sums = wrapped[block:block + n] - wrapped[:n]
    count = math.ceil(n / block)
    boot = sums[rng.integers(0, n, size=(BOOT, count))].sum(axis=1) / (count * block)
    out["lo"], out["hi"] = (float(x) for x in np.percentile(boot, [2.5, 97.5]))
    tail = min((boot <= 0).mean(), (boot >= 0).mean())
    out["p"] = float(min(1.0, max(2 * tail, 1 / BOOT)))
    return out


def holm(pvalues: list[float]) -> list[float]:
    order = sorted(range(len(pvalues)), key=lambda k: pvalues[k])
    adjusted, running = [1.0] * len(pvalues), 0.0
    for rank, k in enumerate(order):
        running = max(running, min(1.0, (len(pvalues) - rank) * pvalues[k]))
        adjusted[k] = running
    return adjusted


def round_trip_cost(dollar_volume: float | None) -> float | None:
    """Spread and slippage of getting in and out, in percent of the position: the lab's 0.10% a side for a stock
    trading over 20M a day, 0.25% down to 5M, 0.50% below. An assumption: the store has no spreads."""
    if dollar_volume is None or not np.isfinite(dollar_volume):
        return None
    return 0.2 if dollar_volume >= 20e6 else 0.5 if dollar_volume >= 5e6 else 1.0


def break_even_fee(net_pct: float, horizon: int) -> float:
    """The yearly borrow fee (percent) that would eat a net result of ``net_pct`` over ``horizon`` sessions."""
    return max(0.0, net_pct * 252 / horizon)


def split_like(o: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Sessions opening at a split ratio of the previous close (within 4%): a split the store has not adjusted."""
    out = np.zeros(len(c), dtype=bool)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = o[1:] / c[:-1]
        ratio = np.where(ratio < 1, 1 / ratio, ratio)
    for k in SPLIT_RATIOS:
        out[1:] |= np.abs(ratio / k - 1) <= 0.04
    return out


# ---------------------------------------------------------------- one pass over the store

_STATE: dict[str, Any] = {}


def _start(prices: str) -> None:
    import macro_environment as me

    if sys.platform == "win32":  # below-normal priority: the owner's machine has other work
        import ctypes

        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    spy = pd.read_csv(Path(prices) / "SPY.csv.gz", index_col="Date", parse_dates=["Date"]).sort_index()
    shocks = thesis_exit.market_shocks(spy)
    _STATE.update(
        prices=Path(prices), index=spy.index, spy_o=spy["Open"].to_numpy(float), spy_c=spy["Close"].to_numpy(float),
        shocks={k for k, d in enumerate(spy.index) if shocks.get(d.date()) in {"up", "volatile"}},
        states=me.market_state_history(spy).reindex(spy.index).to_numpy(object))


def scan_symbol(name: str) -> tuple[list[dict[str, Any]], dict[str, dict[int, np.ndarray]] | None]:
    """The two strategies' short signals of one stock with everything the report needs, and the stock's
    beta-adjusted short on every session it is in each universe (for the same-day average)."""
    index = _STATE["index"]
    frame = pd.read_csv(_STATE["prices"] / f"{name}.csv.gz", index_col="Date", parse_dates=["Date"],
                        usecols=["Date", "Open", "High", "Low", "Close", "Volume"]).dropna()
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    frame = frame[frame.index.isin(index)]
    if len(frame) < ds.MIN_HISTORY:
        return [], None
    features = ds.features(frame)  # once: ds.score_history computes the same features for every strategy
    scores = {s: ds.STRATEGIES[s].score(features)["short"].where(np.arange(len(frame)) >= ds.STRATEGIES[s].min_history - 1)
              .reindex(index).to_numpy(float) for s in STRATEGIES}
    atr = features["atr14_pct"].reindex(index).to_numpy(float)
    close, volume = frame["Close"].astype(float), frame["Volume"].astype(float)
    dv20 = (close * volume).rolling(20).mean().reindex(index).to_numpy(float)
    dv60 = (close * volume).rolling(60).median().reindex(index).to_numpy(float)
    full = frame.reindex(index)
    o, h, c = (full[k].to_numpy(float) for k in ("Open", "High", "Close"))
    spy_o, spy_c = _STATE["spy_o"], _STATE["spy_c"]
    own = close.pct_change().reindex(index).to_numpy(float)
    market = pd.Series(spy_c).pct_change().to_numpy()
    beta = rolling_beta(own, market)
    inside = {"lab": (c >= 3) & (dv20 >= 2e6), "tradable": (c >= 5) & (dv60 >= 5e6)}
    outcomes = {k: short_outcomes(o, c, spy_o, spy_c, beta, k) for k in HORIZONS}
    average = {u: {k: np.where(inside[u], outcomes[k]["beta"], np.nan) for k in HORIZONS} for u in UNIVERSES}
    with np.errstate(all="ignore"):
        usual = {u: {k: (float(np.nanmean(average[u][k])) if np.isfinite(average[u][k]).any() else np.nan)
                     for k in HORIZONS} for u in UNIVERSES}
    split = split_like(o, c)
    last = int(np.flatnonzero(np.isfinite(c))[-1])
    events = []
    for strategy in STRATEGIES:
        for i in np.flatnonzero((scores[strategy] >= SHORT_THRESHOLD) & (inside["lab"] | inside["tradable"])):
            row = {"strategy": strategy, "symbol": name, "i": int(i), "date": index[i], "score": scores[strategy][i],
                   "close": c[i], "dv20": dv20[i], "dv60": dv60[i], "atr": atr[i], "beta": beta[i],
                   "lab": bool(inside["lab"][i]), "tradable": bool(inside["tradable"][i]),
                   "state": _STATE["states"][i], "last_bar": last,
                   "split": bool(split[max(0, i - 25):i + 61].any()),
                   "ret20": (c[i] / c[i - 20] - 1) * 100 if i >= 20 else np.nan}
            for k in HORIZONS:
                row.update({f"{m}{k}": outcomes[k][m][i] for m in ("raw", "spy", "beta")})
                row.update({f"own_{u}{k}": usual[u][k] for u in UNIVERSES})
            path = h[i + 1:i + 61]
            for k in (10, 20, 60):
                seen = path[:k]
                row[f"mae{k}"] = ((np.max(seen) / o[i + 1] - 1) * 100
                                  if len(seen) == k and np.isfinite(seen).all() else np.nan)
            left = (live_exit(o, h, c, i + 1, PLAN_SESSIONS, atr[i], _STATE["shocks"])
                    if i + 1 < len(c) and np.isfinite(o[i + 1]) and o[i + 1] > 0 else None)
            if left:
                price, held, why = left
                raw = -(price / o[i + 1] - 1) * 100
                bench = (spy_c[i + held] / spy_o[i + 1] - 1) * 100
                row.update(live_raw=raw, live_spy=raw + bench, live_beta=raw + beta[i] * bench, live_held=held,
                           live_why=why)
            events.append(row)
    return events, average


def _chunk(names: list[str]) -> tuple[list[dict[str, Any]], dict[Any, np.ndarray], list[str]]:
    rows: list[dict[str, Any]] = []
    totals: dict[Any, np.ndarray] = {}
    failed = []
    for name in names:
        try:
            events, average = scan_symbol(name)
        except (OSError, ValueError, EOFError) as error:
            failed.append(f"{name}: {type(error).__name__}")
            continue
        rows += events
        for u in UNIVERSES if average else ():
            for k in HORIZONS:
                values = average[u][k]
                known = np.isfinite(values)
                key = (u, k)
                if key not in totals:
                    totals[key] = np.zeros((2, len(values)))
                totals[key][0] += np.where(known, values, 0.0)
                totals[key][1] += known
    return rows, totals, failed


def scan(prices: Path, out: Path, names: list[str], workers: int) -> None:
    started = time.perf_counter()
    chunks = [names[k:k + 60] for k in range(0, len(names), 60)]
    rows: list[dict[str, Any]] = []
    totals: dict[Any, np.ndarray] = {}
    failed: list[str] = []
    with ProcessPoolExecutor(max_workers=workers, initializer=_start, initargs=(str(prices),)) as pool:
        for part, sums, bad in pool.map(_chunk, chunks):
            rows += part
            failed += bad
            for key, value in sums.items():
                totals[key] = totals.get(key, 0) + value
    _start(str(prices))
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_pickle(out / "events.pkl")
    pd.to_pickle({"index": _STATE["index"], "totals": totals, "states": _STATE["states"],
                  "shocks": sorted(_STATE["shocks"])}, out / "baseline.pkl")
    print(json.dumps({"stocks": len(names), "signals": len(rows), "failed": failed[:20], "failed_count": len(failed),
                      "last_session": str(_STATE["index"][-1].date()),
                      "seconds": round(time.perf_counter() - started, 1)}))


# ---------------------------------------------------------------- report

def with_edges(events: pd.DataFrame, baseline: dict[str, Any], universe: str, horizon: int) -> pd.DataFrame:
    """The non-overlapping signals of one strategy in a universe, with the edge over the same day's average short of
    the universe and over the same stock's own average, before and after ``round_trip_cost``. Unknown stays NaN."""
    cell = events[events[universe]].sort_values(["symbol", "i"])
    cell = cell[non_overlapping(cell["symbol"], cell["i"], horizon)].copy()
    sums, counts = baseline["totals"][(universe, horizon)]
    day = pd.Series(np.where(counts >= MIN_DAY_STOCKS, sums / np.maximum(counts, 1), np.nan), index=baseline["index"])
    cost = cell["dv60"].map(round_trip_cost).astype(float)
    cell["edge_day"] = cell[f"beta{horizon}"] - cell["date"].map(day)
    cell["edge_own"] = cell[f"beta{horizon}"] - cell[f"own_{universe}{horizon}"]
    cell["net_beta"] = cell[f"beta{horizon}"] - cost
    cell["net_edge_day"] = cell["edge_day"] - cost
    return cell


def per_session(cell: pd.DataFrame, column: str) -> pd.Series:
    """One observation per session: the mean of the day's known results."""
    return cell.dropna(subset=[column]).groupby("date")[column].mean().sort_index()


def judge(cell: pd.DataFrame, column: str, horizon: int) -> dict[str, Any]:
    return block_test(per_session(cell, column).to_numpy(), max(21, 2 * horizon))


def _text(test: dict[str, Any]) -> str:
    if test["mean"] is None:
        return "-"
    span = "" if test["lo"] is None else f" [{test['lo']:+.2f}, {test['hi']:+.2f}]"
    return f"{test['mean']:+.2f}{span}"


def report(out: Path) -> str:
    events, baseline = pd.read_pickle(out / "events.pkl"), pd.read_pickle(out / "baseline.pkl")
    lines = [f"signals {len(events)}, sessions {events['date'].min():%Y-%m-%d} to {events['date'].max():%Y-%m-%d}"]
    pvalues = []
    for strategy in STRATEGIES:
        mine = events[events["strategy"] == strategy]
        for universe in UNIVERSES:
            lines += ["", f"## {strategy} short, universe {universe}: {int(mine[universe].sum())} signals, "
                      f"{mine.loc[mine[universe], 'symbol'].nunique()} stocks", "",
                      "| h | trades | sessions | no exit bar | over SPY | beta-adj | median | wins % | edge same day | "
                      "edge own stock | net edge same day | net beta-adj | break-even fee %/y |", "|" + "---|" * 13]
            for h in HORIZONS:
                cell = with_edges(mine, baseline, universe, h)
                known = cell[f"beta{h}"].dropna()
                net = judge(cell, "net_beta", h)
                lines.append(
                    f"| {h} | {len(cell)} | {cell['date'].nunique()} | {int(cell[f'raw{h}'].isna().sum())} | "
                    f"{_text(judge(cell, f'spy{h}', h))} | {_text(judge(cell, f'beta{h}', h))} | {known.median():+.2f} | "
                    f"{(known > 0).mean() * 100:.0f} | {_text(judge(cell, 'edge_day', h))} | "
                    f"{_text(judge(cell, 'edge_own', h))} | {_text(judge(cell, 'net_edge_day', h))} | {_text(net)} | "
                    f"{break_even_fee(net['mean'], h):.0f} |")
        lines += ["", f"### {strategy}: net edge over the same day, tradable, by year / market state / group"]
        for h in (5, 10, 20, 60):
            cell = with_edges(mine, baseline, "tradable", h)
            groups = {"year": cell["date"].dt.year, "state": cell["state"].fillna("unknown"),
                      "volume": pd.cut(cell["dv60"], [5e6, 20e6, 100e6, np.inf], labels=["5-20M", "20-100M", "100M+"]),
                      "atr": pd.cut(cell["atr"], [0, 3, 5, 8, np.inf], labels=["<3", "3-5", "5-8", "8+"]),
                      "split-like jump": cell["split"]}
            for name, key in groups.items():
                parts = []
                for value, part in cell.groupby(key, observed=True):
                    days = per_session(part, "net_edge_day")
                    parts.append(f"{value}: {days.mean():+.2f} ({len(part)}/{len(days)})" if len(days) else f"{value}: -")
                lines.append(f"- h{h} {name}: " + "; ".join(parts))
        cell = with_edges(mine, baseline, "tradable", PLAN_SESSIONS).dropna(subset=["live_beta"])
        lines += ["", f"### {strategy}: the live exits on a {PLAN_SESSIONS}-session plan ({len(cell)} trades)",
                  "- exits: " + json.dumps(cell["live_why"].value_counts(normalize=True).round(3).to_dict()),
                  "- sessions held (10/25/50/75/90%): " + str(cell["live_held"].quantile([.1, .25, .5, .75, .9]).tolist()),
                  f"- live exits, beta-adj: {_text(judge(cell, 'live_beta', PLAN_SESSIONS))}; held to the end: "
                  f"{_text(judge(cell, f'beta{PLAN_SESSIONS}', PLAN_SESSIONS))}"]
        for why, part in cell.groupby("live_why"):
            lines.append(f"  - {why}: {len(part)}, mean {part['live_beta'].mean():+.2f}, held {part['live_held'].mean():.1f}")
        for h in (10, 20, 60):
            cell = with_edges(mine, baseline, "tradable", h)
            worst, against = cell[f"raw{h}"].dropna(), cell[f"mae{h}"].dropna()
            lines.append(f"- tail h{h}: worst {worst.min():.0f}%, 1% {worst.quantile(.01):.0f}%, 5% "
                         f"{worst.quantile(.05):.0f}%; went against by 25%+ {(against >= 25).mean() * 100:.1f}%, 50%+ "
                         f"{(against >= 50).mean() * 100:.1f}%, 100%+ {(against >= 100).mean() * 100:.1f}%")
    lines += ["", "## Judged tests: net edge over the same day, tradable, Holm over 4", ""]
    for strategy, h in JUDGED:
        test = judge(with_edges(events[events["strategy"] == strategy], baseline, "tradable", h), "net_edge_day", h)
        pvalues.append((strategy, h, test))
    for (strategy, h, test), p in zip(pvalues, holm([1.0 if t["p"] is None else t["p"] for *_, t in pvalues])):
        lines.append(f"- {strategy} h{h}: {_text(test)}, p {test['p']}, Holm {p:.4f}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("scan", "report"))
    parser.add_argument("--prices", type=Path, help="data/price_history (scan)")
    parser.add_argument("--routes", type=Path, help="all_listed_universe_routes_latest.json: common stocks only")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)
    if args.command == "report":
        text = report(args.out)
        (args.out / "report.md").write_text(text, encoding="utf-8")
        print(text)
        return 0
    if args.prices is None:
        parser.error("scan needs --prices")
    names = sorted(p.name[:-7] for p in args.prices.glob("*.csv.gz") if p.name[:-7] not in {"SPY", "QQQ", "IWM"})
    if args.routes:
        routes = json.loads(args.routes.read_text(encoding="utf-8-sig")).get("routes") or []
        other = {"".join(ch if ch.isalnum() else "_" for ch in str(r.get("ticker") or "").upper()) for r in routes
                 if str(r.get("instrument_type") or "").lower() not in {"equity_candidate", ""}}
        names = [n for n in names if n not in other]
    scan(args.prices, args.out, names[:args.limit] if args.limit else names, min(args.workers, 4))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
