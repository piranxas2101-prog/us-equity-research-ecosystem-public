"""How much does the planned holding time depend on the random sample behind the horizon curve? Research only.

``holding_horizon.decide`` plans a hold from ``exit_lab.py --horizon-curve``. That curve is an estimate made with three
random choices, all with fixed seeds: which 4,000 signals per strategy and side are read (seed 7), which random session
of the same stock each one is compared with (seed 5), and the month-block bootstrap behind the p-values (seed 11).
RULES_REVIEW section 47 saw the plan of three shorts move with the seed. This lab measures it for every strategy and
side of the curve. It reads the price store, the lab's saved signals and the archived nights, and writes only to
``--out``. No score, limit, strategy parameter or order.

**Protocol, written on 2026-12-23 before the first run on the store.**

* **Rows:** the 22 strategy x side pairs of the live curve, on its own signal files (the ``lab`` filter). *Live* = not in
  ``paper_session.shadow_only_strategies`` (14 pairs); the verdict is about those. The other 8 are reported.
* **Plan:** what the real ``holding_horizon`` code returns (``load_curve``, ``load_estimates``, ``decide`` with the swing
  longs and their catalog range), in sessions; ``None`` = same day. The whole curve of 242 cells is rebuilt each time, so
  the FDR family is the live one.
* **Control, must pass first:** the fast rebuild equals ``exit_lab.collect`` + ``summarize`` on a small store (unit test),
  and seeds 7 / 5 / 11 on the full store give section 47's plans for seed 7 (gap_fade short 7, overextension short 60,
  failed_breakout short 60, momentum, rsi2 and volatility compression shorts same day).
* **Draws:** 200 for the live design, 100 for a design that still draws signals or entries, 200 where only the bootstrap
  is left. Draw r uses seeds 1000 + r for all three choices, so no seed of section 47 is counted again.
* **Measure:** ``moves`` = the chance that two independent draws give different plans, 1 - sum(share of each plan ^ 2),
  without replacement. **Unstable = moves > 10%.** Also reported: the plans with their shares, and the same measure on
  the class of ``holding_horizon.rules_class`` (same day / week / month / quarter), which picks the exit rules.
* **Where it comes from** (live design, 100 draws each): only the signals redrawn, only the entries, only the bootstrap.
* **Designs, in order of how little they change:**
  1. ``live``: 4,000 signals, one random entry each, 1,000 bootstrap samples.
  2. ``large``: 16,000 signals, one random entry.
  3. ``all``: every signal, one random entry.
  4. ``sample_mean``: 4,000 signals, each against the **mean** of every session of its stock instead of one drawn session
     (what the random entry estimates, without the draw).
  5. ``all_mean``: every signal against that mean; only the bootstrap is random.
  6. ``all_mean_10k``: the same with 10,000 bootstrap samples.
* **Choice, fixed now:** the recommendation is the first design in that order with moves <= 10% on all 14 live pairs; if
  none has it, the one with the smallest largest value. The hold a design gives is **not** a reason to choose it. It is
  reported, because adopting a design can change live plans.
* **Past refreshes:** (a) the plans as they were frozen in the archived nights (``output/runs``), every change of a plan by
  date; (b) the live seeds on the store cut at each refresh date, to see if the archived numbers come back; (c) the same
  cuts with ``all_mean_10k``, which has no draw left: a plan that changed in (a) but not in (c) moved because of the draw.
* **A stable answer is not a proven one:** for ``all_mean`` the months of the five years are resampled 200 times and the plan
  read again. This is the uncertainty no sampling removes. Descriptive, no threshold.
* Nothing here is out of sample and nothing is searched: the grid, the FDR level, the year rule and ``decide`` stay as is.

Correction after the run: the curve has 23 pairs (253 cells) and 9 shadow-only ones, not 22 (242) and 8. Results: RULES_REVIEW 48.
Since 2026-12-26 ``exit_lab.py --horizon-curve`` is the design ``all_mean`` with a rule for price breaks; ``live`` here is
the curve as it was before.

    horizon_sample_lab.py prepare --prices <price_history> --signals <files> --out <dir>   (about 1 minute)
    horizon_sample_lab.py control|run|months --out <dir>                                  (run: about 8 minutes)
    horizon_sample_lab.py refresh --days <last session of each refresh> --out <dir>
    horizon_sample_lab.py archive --runs <output/runs> --out <dir>, then report --out <dir>
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import pandas as pd

import exit_lab
import holding_horizon
import price_history_store as phs
import strategy_tiers

HORIZONS = exit_lab.HORIZONS
LIVE_SEEDS = (7, 5, 11)  # signals, random entries, bootstrap: exit_lab.main
FIRST_SEED = 1000
UNSTABLE = 0.10
EVERY = 10 ** 9
# design -> (signals per strategy and side, against the stock's mean session, bootstrap samples, draws)
DESIGNS = {"live": (exit_lab.MAX_PER_GROUP, False, exit_lab.BOOT, 200), "large": (16000, False, exit_lab.BOOT, 100),
           "all": (EVERY, False, exit_lab.BOOT, 100), "sample_mean": (exit_lab.MAX_PER_GROUP, True, exit_lab.BOOT, 100),
           "all_mean": (EVERY, True, exit_lab.BOOT, 200), "all_mean_10k": (EVERY, True, 10000, 200)}
SOURCES = {"only_signals": 100, "only_entries": 100, "only_bootstrap": 100}
_DATA: dict[str, Any] = {}


# ---------------------------------------------------------------- the store as arrays

def low_priority() -> None:
    if sys.platform == "win32":  # below-normal priority: the owner's machine has other work
        import ctypes

        kernel = ctypes.WinDLL("kernel32")  # its own handle: a restype set on ctypes.windll reaches every module
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x4000)


def _start_prepare(prices: str) -> None:
    low_priority()
    _DATA.update(prices=Path(prices), spy=phs.load("SPY", Path(prices))["Close"].astype(float))


def stock(symbol: str) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """(sessions, usable, long excess over SPY per horizon x session) of one stock, with ``exit_lab.collect``'s rules:
    NaN where the ATR, the future session or SPY is unknown. A short's excess is the same number with the other sign."""
    frame = phs.load(symbol, _DATA["prices"])
    if frame is None or len(frame) < 80:
        return None
    frame = frame[["Open", "High", "Low", "Close"]].dropna()
    c, atr = frame["Close"].to_numpy(float), exit_lab._atr_pct(frame)
    usable = np.isfinite(atr) & (atr > 0)
    bench = _DATA["spy"].reindex(frame.index).to_numpy(float)
    excess = np.full((len(HORIZONS), len(c)), np.nan)
    for row, h in enumerate(HORIZONS.values()):
        if len(c) > h:
            excess[row, :-h] = ((c[h:] / c[:-h] - 1) - (bench[h:] / bench[:-h] - 1)) * 100
    excess[:, ~usable] = np.nan
    return frame.index.to_numpy("datetime64[D]"), usable, excess


def _stocks(symbols: list[str]) -> list[Any]:
    return [stock(symbol) for symbol in symbols]


def prepare(prices: Path, files: list[Path], out: Path, workers: int) -> None:
    """The store and the signals as flat arrays: every design is then a selection of rows."""
    kinds = {"strategy": "category", "symbol": "category", "side": "category"}
    signals = pd.concat([pd.read_csv(f, usecols=[*kinds, "date"], parse_dates=["date"], dtype=kinds) for f in files],
                        ignore_index=True)
    names = signals["symbol"].astype(object)  # the ticker "NA" is read as a missing symbol, here as in exit_lab.main:
    symbols = sorted(names.dropna().unique())  # its signals take a place in the sample and are then left out
    chunks = [symbols[k:k + 50] for k in range(0, len(symbols), 50)]
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers, initializer=_start_prepare, initargs=(str(prices),)) as pool:
            stocks = [item for part in pool.map(_stocks, chunks) for item in part]
    else:
        _start_prepare(str(prices))
        stocks = _stocks(symbols)
    lengths = np.array([0 if s is None else len(s[0]) for s in stocks])
    starts = np.r_[0, np.cumsum(lengths)]
    known = [s for s in stocks if s is not None]
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "excess.npy", np.concatenate([s[2].astype(np.float32) for s in known], axis=1))
    np.save(out / "sessions.npy", np.concatenate([s[0] for s in known]))
    np.save(out / "usable.npy", np.concatenate([s[1] for s in known]))
    np.save(out / "starts.npy", starts)
    code = pd.Categorical(names, categories=symbols).codes.astype(np.int32)
    dates = signals["date"].to_numpy("datetime64[D]")
    row = np.full(len(signals), -1, dtype=np.int64)  # -1: the stock or the session is not in the store
    order = np.argsort(code, kind="stable")
    bounds = np.searchsorted(code[order], np.arange(len(symbols) + 1))
    for k, item in enumerate(stocks):
        if item is not None:
            mine = order[bounds[k]:bounds[k + 1]]
            at = pd.Index(item[0]).get_indexer(dates[mine])
            row[mine] = np.where(at >= 0, at + starts[k], -1)
    names = signals["strategy"].astype(str) + "|" + signals["side"].astype(str)
    pairs = sorted(names.unique(), key=lambda name: tuple(name.split("|")))
    month = dates.astype("datetime64[M]").astype(np.int64)
    np.savez(out / "signals.npz", stock=code, row=row, pair=pd.Categorical(names, categories=pairs).codes.astype(np.int8),
             month=(month - month.min()).astype(np.int16))
    (out / "meta.json").write_text(json.dumps({"pairs": pairs, "first_month": int(month.min()), "symbols": len(symbols),
                                               "with_history": len(known), "signals": len(signals),
                                               "last_session": str(max(s[0][-1] for s in known))}), encoding="utf-8")


def load(out: Path) -> dict[str, Any]:
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    signals = np.load(out / "signals.npz")
    data = {"excess": np.load(out / "excess.npy", mmap_mode="r"), "sessions": np.load(out / "sessions.npy"),
            "starts": np.load(out / "starts.npy"), "pairs": meta["pairs"], **{k: signals[k] for k in signals.files}}
    data["usable_rows"] = np.flatnonzero(np.load(out / "usable.npy"))
    data["usable_starts"] = np.searchsorted(data["usable_rows"], data["starts"])
    months = int(data["month"].max()) + 1
    data["years"] = 1970 + (meta["first_month"] + np.arange(months)) // 12
    data["last_row"] = None  # the whole history
    data["usable_count"] = np.diff(data["usable_starts"])
    return data


def cut(data: dict[str, Any], day: str) -> dict[str, Any]:
    """The same store as it was after the session ``day``: later sessions do not exist, as outcomes or as entries."""
    keep = data["sessions"] <= np.datetime64(day)
    before = np.r_[0, np.cumsum(keep)]
    usable_before = np.r_[0, np.cumsum(keep[data["usable_rows"]])]
    return {**data, "last_row": data["starts"][:-1] + np.diff(before[data["starts"]]) - 1,
            "usable_count": np.diff(usable_before[data["usable_starts"]])}


def outcome(data: dict[str, Any], column: int, rows: np.ndarray, stocks: np.ndarray) -> np.ndarray:
    values = data["excess"][column][rows].astype(float)
    if data["last_row"] is not None:
        values[rows + list(HORIZONS.values())[column] > data["last_row"][stocks]] = np.nan
    return values


# ---------------------------------------------------------------- one curve

def choose(data: dict[str, Any], size: int, seed: int) -> np.ndarray:
    """The signals ``exit_lab.main`` keeps: shuffled, then the first ``size`` of each strategy and side."""
    if size >= len(data["pair"]):
        return np.arange(len(data["pair"]))
    shuffled = pd.Series(np.arange(len(data["pair"]))).sample(frac=1.0, random_state=seed).to_numpy()
    pair = pd.Series(data["pair"][shuffled])
    return shuffled[(pair.groupby(pair).cumcount() < size).to_numpy()]


def in_store(data: dict[str, Any], chosen: np.ndarray) -> np.ndarray:
    """The chosen signals the store knows, stock by stock: the order in which ``collect`` draws the entries."""
    chosen = chosen[np.argsort(data["stock"][chosen], kind="stable")]
    stocks, rows = data["stock"][chosen], data["row"][chosen]
    known = (rows >= 0) & (data["usable_count"][stocks] > 0)
    if data["last_row"] is not None:
        known &= rows <= data["last_row"][stocks]
    return chosen[known]


def entries(data: dict[str, Any], chosen: np.ndarray, seed: int) -> np.ndarray:
    """One random session of the same stock per signal (the stream of ``collect``'s one-by-one draws)."""
    stocks = data["stock"][chosen]
    draw = np.random.default_rng(seed).integers(0, data["usable_count"][stocks])
    return data["usable_rows"][data["usable_starts"][stocks] + draw]


def stock_means(data: dict[str, Any]) -> np.ndarray:
    """Per horizon and stock, the mean over its usable sessions: what a random entry is worth on average."""
    rows = data["usable_rows"]
    stocks = np.repeat(np.arange(len(data["starts"]) - 1), np.diff(data["usable_starts"]))
    out = []
    for column in range(len(HORIZONS)):
        values = outcome(data, column, rows, stocks)
        known = np.isfinite(values)
        size = len(data["starts"]) - 1
        count = np.bincount(stocks[known], minlength=size)
        out.append(np.where(count > 0, np.bincount(stocks[known], values[known], size) / np.maximum(count, 1), np.nan))
    return np.array(out)


def tally(data: dict[str, Any], chosen: np.ndarray, drawn: np.ndarray | None, means: np.ndarray | None = None
          ) -> tuple[np.ndarray, np.ndarray]:
    """Sum and count of the paired differences, pair x horizon x month: all that the curve's statistics need."""
    pairs, months = len(data["pairs"]), len(data["years"])
    stocks, rows = data["stock"][chosen], data["row"][chosen]
    key = data["pair"][chosen].astype(np.int64) * months + data["month"][chosen]
    sign = np.array([1.0 if name.endswith("|long") else -1.0 for name in data["pairs"]])[data["pair"][chosen]]
    sums, counts = np.zeros((pairs, len(HORIZONS), months)), np.zeros((pairs, len(HORIZONS), months))
    for column in range(len(HORIZONS)):
        base = means[column][stocks] if drawn is None else outcome(data, column, drawn, stocks)
        diff = sign * (outcome(data, column, rows, stocks) - base)
        known = np.isfinite(diff)
        sums[:, column] = np.bincount(key[known], diff[known], pairs * months).reshape(pairs, months)
        counts[:, column] = np.bincount(key[known], minlength=pairs * months).reshape(pairs, months)
    return sums, counts


def results(data: dict[str, Any], sums: np.ndarray, counts: np.ndarray, rng: np.random.Generator, boot: int,
            years: np.ndarray | None = None) -> list[dict[str, Any]]:
    """The curve's entries from the monthly sums: ``exit_lab.summarize`` for the fixed hold, cell by cell in its order
    (so the same bootstrap stream gives the same p-values), with its own FDR step."""
    years = data["years"] if years is None else years
    columns = {name: k for k, name in enumerate(HORIZONS)}
    out = []
    for pair, name in enumerate(data["pairs"]):
        strategy, side = name.split("|")
        for cls in sorted(columns):
            seen = counts[pair, columns[cls]] > 0
            s, n = sums[pair, columns[cls]][seen], counts[pair, columns[cls]][seen]
            entry: dict[str, Any] = {"strategy": strategy, "side": side, "class": cls, "rule": "fixed", "n": int(n.sum())}
            if len(s) >= 12:
                pick = rng.integers(0, len(s), size=(boot, len(s)))
                resampled = s[pick].sum(1) / n[pick].sum(1)
                mean, spread = float(s.sum() / n.sum()), float(np.std(resampled)) or 1e-9
                by_year = [(s[years[seen] == y].sum(), n[years[seen] == y].sum()) for y in np.unique(years[seen])]
                by_year = [total / size for total, size in by_year if size >= exit_lab.MIN_YEAR_PAIRS]
                entry.update({"edge_vs_random_pct": round(mean, 3),
                              "edge_ci": [round(float(v), 3) for v in np.percentile(resampled, [2.5, 97.5])],
                              "edge_p": float(math.erfc(abs(mean / spread) / math.sqrt(2))), "years": len(by_year),
                              "years_positive": int(sum(value > 0 for value in by_year))})
            out.append(entry)
    exit_lab._bh_verdicts(out, "edge_p", "edge_vs_random_pct", "edge_q", "edge_verdict",
                          ("edge", "worse than random", "no clear edge"))
    return out


plans = exit_lab.plans  # what the traders' own rule plans from a curve


# ---------------------------------------------------------------- the draws

def _start(out: str) -> None:
    low_priority()
    _DATA.update(load(Path(out)))


def draws(task: tuple[str, int, int]) -> list[dict[str, Any]]:
    """The plans of one design (or one source of chance) for the draws first..last-1."""
    name, first, last = task
    size, against_mean, boot, _ = DESIGNS.get(name, DESIGNS["live"])
    fixed = None
    if name == "only_signals":
        everyone = in_store(_DATA, np.arange(len(_DATA["pair"])))
        one_entry = np.zeros(len(_DATA["pair"]), dtype=np.int64)
        one_entry[everyone] = entries(_DATA, everyone, LIVE_SEEDS[1])  # each signal keeps its entry in every sample
    if name in ("only_entries", "only_bootstrap"):
        chosen = in_store(_DATA, choose(_DATA, size, LIVE_SEEDS[0]))
    if name == "only_bootstrap":
        fixed = tally(_DATA, chosen, entries(_DATA, chosen, LIVE_SEEDS[1]))
    means = stock_means(_DATA) if against_mean else None
    if against_mean and size == EVERY:
        fixed = tally(_DATA, in_store(_DATA, choose(_DATA, size, 0)), None, means)
    out = []
    for draw in range(first, last):
        seed = FIRST_SEED + draw
        if fixed is not None:
            totals = fixed
        elif name == "only_entries":
            totals = tally(_DATA, chosen, entries(_DATA, chosen, seed))
        else:
            mine = in_store(_DATA, choose(_DATA, size, seed))
            drawn = one_entry[mine] if name == "only_signals" else None if against_mean else entries(_DATA, mine, seed)
            totals = tally(_DATA, mine, drawn, means)
        rng = np.random.default_rng(seed if name not in ("only_signals", "only_entries") else LIVE_SEEDS[2])
        out.append({"design": name, "draw": draw, "plans": plans(results(_DATA, *totals, rng, boot))})
    return out


def live_curve(data: dict[str, Any], seeds: tuple[int, int, int] = LIVE_SEEDS) -> list[dict[str, Any]]:
    """``exit_lab.main --horizon-curve`` with its own seeds."""
    chosen = in_store(data, choose(data, exit_lab.MAX_PER_GROUP, seeds[0]))
    totals = tally(data, chosen, entries(data, chosen, seeds[1]))
    return results(data, *totals, np.random.default_rng(seeds[2]), exit_lab.BOOT)


def drawless_curve(data: dict[str, Any], seed: int = LIVE_SEEDS[2]) -> list[dict[str, Any]]:
    """Every signal against its stock's mean session, 10,000 bootstrap samples (``all_mean_10k``)."""
    chosen = in_store(data, np.arange(len(data["pair"])))
    return results(data, *tally(data, chosen, None, stock_means(data)), np.random.default_rng(seed), 10000)


def months(task: tuple[int, int]) -> list[dict[str, Any]]:
    """The plans of ``all_mean`` when the months themselves are resampled: the uncertainty of five years of data."""
    sums, counts = tally(_DATA, in_store(_DATA, np.arange(len(_DATA["pair"]))), None, stock_means(_DATA))
    out = []
    for draw in range(*task):
        rng = np.random.default_rng(FIRST_SEED + draw)
        pick = rng.integers(0, len(_DATA["years"]), len(_DATA["years"]))
        found = results(_DATA, sums[:, :, pick], counts[:, :, pick], rng, exit_lab.BOOT, _DATA["years"][pick])
        out.append({"design": "months", "draw": draw, "plans": plans(found)})
    return out


# ---------------------------------------------------------------- reading them

def moves(values: list[Any]) -> float:
    """The chance that two different draws disagree."""
    n = len(values)
    return 1 - sum(k * (k - 1) for k in Counter(values).values()) / (n * (n - 1)) if n > 1 else math.nan


def holding_class(sessions: int | None) -> str:
    return "same day" if sessions is None else holding_horizon.rules_class(sessions)


def recommended(table: dict[str, dict[str, float]], live: list[str]) -> str:
    """The protocol's choice: the first design with moves <= 10% on every live pair, else the smallest worst case."""
    worst = {name: max(table[name][pair] for pair in live) for name in DESIGNS}
    return next((name for name in DESIGNS if worst[name] <= UNSTABLE), min(worst, key=worst.get))


def archived_plans(root: Path) -> list[dict[str, Any]]:
    """The plans frozen in the archived nights: one row per night, strategy and side."""
    rows = []
    for path in sorted(root.glob("*/artifacts/*_strategy_latest.json")):
        if path.name.split("_")[0] not in ("yankos", "periklis"):
            continue
        seen: dict[str, tuple[Any, ...]] = {}
        for item in json.loads(path.read_text(encoding="utf-8-sig")).get("results") or []:
            plan = item.get("paper_trade_plan") or {}
            horizon = plan.get("holding_horizon")
            if horizon:
                seen[f"{plan['playbook_id']}|{plan['direction']}"] = (
                    horizon.get("sessions"), horizon.get("edge_pct"), horizon.get("n"), horizon.get("basis"))
        rows += [{"run": path.parts[-3], "agent": path.name.split("_")[0], "pair": pair, "sessions": s, "edge_pct": e,
                  "n": n, "basis": b} for pair, (s, e, n, b) in seen.items()]
    return rows


def summary(rows: list[dict[str, Any]], shadow: set[str]) -> str:
    """Per design: the plans with their shares, and the chance that two draws disagree."""
    by_design: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_design.setdefault(row["design"], []).append(row["plans"])
    pairs = sorted(rows[0]["plans"])
    live = [p for p in pairs if p.replace("|", ":") not in shadow]
    table = {name: {p: moves([d[p]["sessions"] for d in found]) for p in pairs} for name, found in by_design.items()}
    lines = []
    for name, found in by_design.items():
        lines += ["", f"## {name} ({len(found)} draws)", "", "| strategy | live | moves | class moves | plans |", "|" + "---|" * 5]
        for p in sorted(pairs, key=lambda p: (p not in live, p)):
            sessions = [d[p]["sessions"] for d in found]
            shares = ", ".join(f"{'day' if s is None else s}: {k / len(found):.0%}" for s, k in Counter(sessions).most_common())
            lines.append(f"| {p.replace('|', ' ')} | {'yes' if p in live else 'no'} | {table[name][p]:.0%} | "
                         f"{moves([holding_class(s) for s in sessions]):.0%} | {shares} |")
        lines.append(f"\nunstable live pairs: {sum(table[name][p] > UNSTABLE for p in live)} of {len(live)}, "
                     f"largest moves {max(table[name][p] for p in live):.1%}")
    if set(DESIGNS) <= set(by_design):
        lines += ["", f"**Protocol's choice: {recommended(table, live)}**"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("prepare", "control", "run", "months", "refresh", "archive", "report"))
    parser.add_argument("--prices", type=Path, help="data/price_history (prepare)")
    parser.add_argument("--signals", type=Path, nargs="+", help="the strategy lab's signal files (prepare)")
    parser.add_argument("--runs", type=Path, help="output/runs (archive)")
    parser.add_argument("--days", nargs="+", help="last stored session at each past refresh (refresh)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    started, workers = time.perf_counter(), min(args.workers, 4)
    if args.command == "prepare":
        prepare(args.prices, args.signals, args.out, workers)
        print((args.out / "meta.json").read_text(encoding="utf-8"))
    elif args.command == "control":
        for name, plan in plans(live_curve(load(args.out))).items():
            print(name, plan)
    elif args.command in ("run", "months"):
        if args.command == "run":
            wanted = {**{name: design[3] for name, design in DESIGNS.items()}, **SOURCES}
            job: Any = draws
            tasks: list[Any] = [(name, k, min(k + 25, n)) for name, n in wanted.items() for k in range(0, n, 25)]
        else:
            job, tasks = months, [(k, k + 25) for k in range(0, 200, 25)]
        with ProcessPoolExecutor(max_workers=workers, initializer=_start, initargs=(str(args.out),)) as pool:
            rows = [row for part in pool.map(job, tasks) for row in part]
        (args.out / f"{args.command}.json").write_text(json.dumps(rows), encoding="utf-8")
    elif args.command == "refresh":
        data = load(args.out)
        found = {day: {"live": live_curve(cut(data, day)), "drawless": drawless_curve(cut(data, day))} for day in args.days}
        (args.out / "refresh.json").write_text(json.dumps(
            {day: {kind: {"plans": plans(curve), "results": curve} for kind, curve in kinds.items()}
             for day, kinds in found.items()}), encoding="utf-8")
    elif args.command == "archive":
        (args.out / "archive.json").write_text(json.dumps(archived_plans(args.runs)), encoding="utf-8")
    else:
        rows = [row for name in ("run", "months") if (args.out / f"{name}.json").is_file()
                for row in json.loads((args.out / f"{name}.json").read_text(encoding="utf-8"))]
        text = summary(rows, strategy_tiers.shadow_only())
        (args.out / "report.md").write_text(text, encoding="utf-8")
        print(text)
    print(f"[{args.command}] {time.perf_counter() - started:.0f} s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
