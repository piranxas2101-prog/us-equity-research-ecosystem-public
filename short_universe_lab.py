"""Does the five-year evidence of the shorts come from stocks that cannot be shorted? Research only (RULES_REVIEW 47).

Section 46 found that the edge of two Yankos shorts sits in thin or cheap stocks the broker does not lend. The other
shorts take their holding horizon from the same curve and the same stock filter. This lab repeats the question for
them. It reads the price store and the lab's saved signals and writes only to ``--out``; no score, limit or order.

**Protocol, written on 2026-12-23 before the first run on the store.**

* **Strategies:** the shorts that can still send orders and were not judged in section 46: ``gap_fade``,
  ``momentum_12_1``, ``rsi2_mean_reversion``, ``volatility_compression_breakout``. Left out: the shorts in
  ``paper_session.shadow_only_strategies`` (with ``gap_continuation``), and the SMA5 exit of rsi2, decided apart: rsi2 is
  read on fixed holds only. The two shorts of section 46 run as a **control**: the numbers must come out the same.
* **Signal:** a session whose short score, from today's rule code, reaches the traders' threshold (7.35).
* **Groups:** ``lab`` (price >= 3, 20-day mean dollar volume >= 2M: the horizon curve's filter), ``tradable`` (price
  >= 5, 60-day median dollar volume >= 5M), ``outside`` (in ``lab``, not in ``tradable``).
* **Trade:** in at the next session's open, out at the close of session h, h on the curve's grid (1-60). One open trade
  per stock for each h.
* **Yardstick:** beta-adjusted (252 sessions up to the signal, at least 120) minus the same day's average short of the
  group (at least 200 stocks). One observation per session, circular block bootstrap, blocks of max(21, 2h) sessions.
  Net of ``short_review_lab.round_trip_cost``; no borrow fee, which is not stored.
* **Judged: eight tests, Holm over the eight, two-sided, net edge on** ``tradable``. Per strategy the hold planned today
  and the hold its evidence claims: gap_fade 7 (plan) and 15 (section 32); momentum 1 (same day) and 10 (the catalog's
  "stable edge"); rsi2 1 and 5; volatility_compression 1 and 10 (the last two: ``Strategy.horizon_days``).
* **Reading (``verdict``):** *holds* = mean above 0 with Holm p < 0.05. *No useful edge* = the 95% interval ends below
  +0.5% a trade. *Unproven* = everything else.
* **Horizons:** the horizon curve (``exit_lab.collect`` / ``summarize``, every strategy and side in its FDR family) is
  rebuilt from the same signal files, once as it is and once on signals of ``tradable`` sessions only, and read by
  ``holding_horizon.decide``. The curve samples 4,000 signals per strategy and side, so each is rebuilt with five
  sampling seeds (7 is the live one): a decision counts as changed when at least four of the five differ from the
  ``lab`` decision of seed 7. The curve's own yardstick (excess over SPY, random entry of the same stock) is kept.
* **Descriptive, not judged:** every other horizon and group, the paired gap between ``outside`` and ``tradable``, years,
  and the split by today's broker flag.
* The same five years chose these strategies: nothing here is out of sample. No parameter is searched.

    short_universe_lab.py scan --prices <price_history> --routes <routes.json> --out <dir> [--workers 3]
    short_universe_lab.py samples --prices <price_history> --signals <files> --out <dir>
    short_universe_lab.py curve --prices <price_history> --out <dir> --group lab|tradable --seed 7
    short_universe_lab.py report --out <dir> [--broker short_gate_data_latest.json]
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

import numpy as np
import pandas as pd

import daily_strategies as ds
import exit_lab
import holding_horizon
import price_history_store as phs
import short_review_lab as srl

STRATEGIES = ("gap_fade", "momentum_12_1", "rsi2_mean_reversion", "volatility_compression_breakout")
CONTROL = srl.STRATEGIES  # judged in section 46
HORIZONS = tuple(exit_lab.HORIZONS.values())
GROUPS = ("lab", "tradable", "outside")
JUDGED = (("gap_fade", 7), ("gap_fade", 15), ("momentum_12_1", 1), ("momentum_12_1", 10),
          ("rsi2_mean_reversion", 1), ("rsi2_mean_reversion", 5),
          ("volatility_compression_breakout", 1), ("volatility_compression_breakout", 10))
USEFUL_PCT = 0.5
SEEDS = (7, 8, 9, 10, 11)
_STATE: dict[str, Any] = {}


# ---------------------------------------------------------------- one pass over the store

def groups(close: np.ndarray, dv20: np.ndarray, dv60: np.ndarray) -> dict[str, np.ndarray]:
    """The sessions of each group; a session with an unknown volume is not in a group that asks for it."""
    lab = (close >= 3) & (dv20 >= 2e6)
    tradable = (close >= 5) & (dv60 >= 5e6)
    return {"lab": lab, "tradable": tradable, "outside": lab & ~tradable}


def start(prices: str) -> None:
    if sys.platform == "win32":  # below-normal priority: the owner's machine has other work
        import ctypes

        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    spy = pd.read_csv(Path(prices) / "SPY.csv.gz", index_col="Date", parse_dates=["Date"]).sort_index()
    _STATE.update(prices=Path(prices), index=spy.index, spy_o=spy["Open"].to_numpy(float),
                  spy_c=spy["Close"].to_numpy(float))


def scan_symbol(name: str) -> tuple[pd.DataFrame, dict[str, dict[int, np.ndarray]] | None]:
    """The short signals of one stock with their results, and its beta-adjusted short on every session it spends in
    each group (for the same-day averages)."""
    index = _STATE["index"]
    frame = pd.read_csv(_STATE["prices"] / f"{name}.csv.gz", index_col="Date", parse_dates=["Date"],
                        usecols=["Date", "Open", "High", "Low", "Close", "Volume"]).dropna()
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    frame = frame[frame.index.isin(index)]
    if len(frame) < ds.MIN_HISTORY:
        return pd.DataFrame(), None
    features = ds.features(frame)  # once: ds.score_history computes the same features for every strategy
    full = frame.reindex(index)
    o, c = full["Open"].to_numpy(float), full["Close"].to_numpy(float)
    turnover = frame["Close"].astype(float) * frame["Volume"].astype(float)
    dv20 = turnover.rolling(20).mean().reindex(index).to_numpy(float)
    dv60 = turnover.rolling(60).median().reindex(index).to_numpy(float)
    beta = srl.rolling_beta(frame["Close"].astype(float).pct_change().reindex(index).to_numpy(float),
                            pd.Series(_STATE["spy_c"]).pct_change().to_numpy())
    inside = groups(c, dv20, dv60)
    outcomes = {h: srl.short_outcomes(o, c, _STATE["spy_o"], _STATE["spy_c"], beta, h) for h in HORIZONS}
    average = {g: {h: np.where(inside[g], outcomes[h]["beta"], np.nan) for h in HORIZONS} for g in GROUPS}
    parts = []
    for strategy in (*STRATEGIES, *CONTROL):
        rule = ds.STRATEGIES[strategy]
        score = (rule.score(features)["short"].where(np.arange(len(frame)) >= rule.min_history - 1)
                 .reindex(index).to_numpy(float))
        hits = np.flatnonzero((score >= srl.SHORT_THRESHOLD) & (inside["lab"] | inside["tradable"]))
        if not len(hits):
            continue
        columns: dict[str, Any] = {"strategy": strategy, "symbol": name, "i": hits, "date": index[hits],
                                   "dv60": dv60[hits], **{g: inside[g][hits] for g in GROUPS}}
        for h in HORIZONS:
            columns.update({f"{m}{h}": outcomes[h][m][hits].astype(np.float32) for m in ("raw", "beta")})
        parts.append(pd.DataFrame(columns))
    return (pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()), average


def _chunk(names: list[str]) -> tuple[pd.DataFrame, dict[Any, np.ndarray], list[str]]:
    parts, failed = [], []
    totals: dict[Any, np.ndarray] = {}
    for name in names:
        try:
            events, average = scan_symbol(name)
        except (OSError, ValueError, EOFError) as error:
            failed.append(f"{name}: {type(error).__name__}")
            continue
        if len(events):
            parts.append(events)
        for g in GROUPS if average else ():
            for h in HORIZONS:
                values = average[g][h]
                known = np.isfinite(values)
                total = totals.setdefault((g, h), np.zeros((2, len(values))))
                total[0] += np.where(known, values, 0.0)
                total[1] += known
    return (pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()), totals, failed


def scan(prices: Path, out: Path, names: list[str], workers: int) -> None:
    started = time.perf_counter()
    parts, failed = [], []
    totals: dict[Any, np.ndarray] = {}
    with ProcessPoolExecutor(max_workers=workers, initializer=start, initargs=(str(prices),)) as pool:
        for events, sums, bad in pool.map(_chunk, [names[k:k + 60] for k in range(0, len(names), 60)]):
            parts.append(events)
            failed += bad
            for key, value in sums.items():
                totals[key] = totals.get(key, 0) + value
    start(str(prices))
    out.mkdir(parents=True, exist_ok=True)
    events = pd.concat(parts, ignore_index=True)
    events.to_pickle(out / "events.pkl")
    pd.to_pickle({"index": _STATE["index"], "totals": totals}, out / "baseline.pkl")
    print(json.dumps({"stocks": len(names), "signals": len(events), "failed": failed[:20], "failed_count": len(failed),
                      "last_session": str(_STATE["index"][-1].date()),
                      "seconds": round(time.perf_counter() - started, 1)}))


# ---------------------------------------------------------------- the edge

def costs(volume: np.ndarray) -> np.ndarray:
    """``short_review_lab.round_trip_cost`` of a column; an unknown volume has an unknown cost."""
    return np.select([volume >= 20e6, volume >= 5e6, volume < 5e6], [0.2, 0.5, 1.0], np.nan)


def edges(events: pd.DataFrame, baseline: dict[str, Any], group: str, horizon: int) -> pd.DataFrame:
    """The non-overlapping signals of one strategy in a group: ``edge`` over the same day's average short of the
    group and ``net`` of the round-trip cost. Unknown stays NaN."""
    cell = events[events[group]].sort_values(["symbol", "i"])
    cell = cell[srl.non_overlapping(cell["symbol"], cell["i"], horizon)].copy()
    sums, counts = baseline["totals"][(group, horizon)]
    day = pd.Series(np.where(counts >= srl.MIN_DAY_STOCKS, sums / np.maximum(counts, 1), np.nan), index=baseline["index"])
    cell["edge"] = cell[f"beta{horizon}"].astype(float) - cell["date"].map(day)
    cell["net"] = cell["edge"] - costs(cell["dv60"].to_numpy(float))
    return cell


def paired_gap(first: pd.DataFrame, second: pd.DataFrame) -> pd.Series:
    """Per session with trades in both groups: the mean edge of the first minus that of the second."""
    return (srl.per_session(first, "edge") - srl.per_session(second, "edge")).dropna()


def verdict(test: dict[str, Any], holm_p: float) -> str:
    if test["lo"] is None:
        return "unproven"
    if test["mean"] > 0 and holm_p < 0.05:
        return "holds"
    return "no useful edge" if test["hi"] < USEFUL_PCT else "unproven"


# ---------------------------------------------------------------- the horizon curve on another filter

def tradable_mask(signals: pd.DataFrame, prices: Path) -> pd.Series:
    """True for the signals whose session was in ``tradable``."""
    keep = pd.Series(False, index=signals.index)
    for symbol, part in signals.groupby("symbol", observed=True):
        frame = phs.load(symbol, prices)
        if frame is None:
            continue
        frame = frame[["Close", "Volume"]].dropna()
        turnover = frame["Close"] * frame["Volume"]
        inside = groups(frame["Close"].to_numpy(float), turnover.rolling(20).mean().to_numpy(float),
                        turnover.rolling(60).median().to_numpy(float))["tradable"]
        keep[part.index] = part["date"].isin(frame.index[inside]).to_numpy()
    return keep


def sample(signals: pd.DataFrame, seed: int, size: int, keep: pd.Series | None = None) -> pd.DataFrame:
    """At most ``size`` signals per strategy and side: shuffled and then cut, as ``exit_lab.main`` does, with the
    filter between the two."""
    shuffled = signals.sample(frac=1.0, random_state=seed)
    if keep is not None:
        shuffled = shuffled[keep.reindex(shuffled.index)]
    return shuffled.groupby(["strategy", "side"], observed=True).head(size)


def samples(prices: Path, files: list[Path], out: Path) -> None:
    """The sampled signals of every curve (group x seed), read and filtered once."""
    start(str(prices))
    kinds = {"strategy": "category", "symbol": "category", "side": "category"}
    signals = pd.concat([pd.read_csv(f, usecols=[*kinds, "date"], parse_dates=["date"], dtype=kinds) for f in files],
                        ignore_index=True)
    signals = signals.astype(kinds)  # the files' categories differ, so concat falls back to text
    keep = tradable_mask(signals, prices)
    out.mkdir(parents=True, exist_ok=True)
    for seed in SEEDS:
        for group, mask in (("lab", None), ("tradable", keep)):
            sampled = sample(signals, seed, exit_lab.MAX_PER_GROUP, mask).astype(dict.fromkeys(kinds, str))
            sampled.to_pickle(out / f"sample_{group}_{seed}.pkl")
    print(json.dumps({"signals": len(signals), "tradable": int(keep.sum())}))


def replays(signals: pd.DataFrame, prices: Path, seed: int) -> pd.DataFrame:
    """``exit_lab.collect`` for the ``fixed`` rule on its horizon grid, one stock at a time instead of one trade at a
    time: the same rows, with the same random entries."""
    spy = phs.load("SPY", prices)["Close"].astype(float)
    draw = np.random.default_rng(seed)
    parts, labels = [], []
    for symbol, group in signals.groupby("symbol"):
        frame = phs.load(symbol, prices)
        if frame is None or len(frame) < 80:
            continue
        frame = frame[["Open", "High", "Low", "Close"]].dropna()
        c, atr = frame["Close"].to_numpy(float), exit_lab._atr_pct(frame)
        usable = np.isfinite(atr) & (atr > 0)
        valid = np.flatnonzero(usable)
        bench = spy.reindex(frame.index).to_numpy(float)
        at = frame.index.get_indexer(group["date"])
        group, at = group[at >= 0], at[at >= 0]
        entries = [("signal", at)]
        if len(valid):
            entries.append(("random", np.array([int(draw.choice(valid)) for _ in at], dtype=int)))
        sign = np.where(group["side"] == "long", 1.0, -1.0)
        for kind, k in entries:
            for cls, horizon in exit_lab.HORIZONS.items():
                known = (k + horizon < len(c)) & usable[k]
                known[known] = np.isfinite(bench[k[known]]) & np.isfinite(bench[k[known] + horizon])
                i, s = k[known], sign[known]
                result = s * (c[i + horizon] / c[i] - 1) * 100
                name = np.full(len(i), symbol, dtype=object)
                parts.append((group["strategy"].to_numpy(object)[known], group["side"].to_numpy(object)[known],
                              group["date"].to_numpy()[known], name, result,
                              result - s * (bench[i + horizon] / bench[i] - 1) * 100))
                labels.append((cls, horizon, kind, len(i)))
    out = pd.DataFrame({column: np.concatenate(values) for column, values in
                        zip(("strategy", "side", "date", "symbol", "result", "excess"), zip(*parts))})
    counts = [n for *_, n in labels]
    for column, position in (("class", 0), ("held", 1), ("kind", 2)):
        out[column] = np.repeat(np.array([label[position] for label in labels]), counts)
    out["rule"] = "fixed"
    return out


def curve(prices: Path, out: Path, group: str, seed: int) -> None:
    """The horizon curve of ``exit_lab.main`` on the signals of one group, with one sampling seed."""
    start(str(prices))
    sampled = pd.read_pickle(out / f"sample_{group}_{seed}.pkl")
    rows = replays(sampled, prices, seed=5 if seed == SEEDS[0] else seed)
    report = {"schema": "ecosystem.horizon_curve.v1", "group": group, "seed": seed, "signals": int(len(sampled)),
              "horizons": exit_lab.HORIZONS, "results": exit_lab.summarize(rows)}
    (out / f"curve_{group}_{seed}.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"group": group, "seed": seed, "signals": len(sampled), "replays": len(rows)}))


def decided(report: dict[str, Any], strategy: str) -> int | None:
    """The sessions ``holding_horizon`` plans for a short of the strategy from this curve; None = same day."""
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "curve.json"
        path.write_text(json.dumps(report, default=str), encoding="utf-8")
        loaded = holding_horizon.load_curve(path)
    return holding_horizon.decide(strategy, "short", loaded)["sessions"]


# ---------------------------------------------------------------- report

def _curve_lines(out: Path) -> list[str]:
    lines = ["", "## Horizons of holding_horizon.decide (sessions; day = same day), by sampling seed", "",
             "| strategy | group | " + " | ".join(f"seed {s}" for s in SEEDS) + " |", "|" + "---|" * (len(SEEDS) + 2)]
    for strategy in (*STRATEGIES, *CONTROL):
        for group in ("lab", "tradable"):
            cells = []
            for seed in SEEDS:
                path = out / f"curve_{group}_{seed}.json"
                found = decided(json.loads(path.read_text(encoding="utf-8")), strategy) if path.is_file() else -1
                cells.append("not run" if found == -1 else "day" if found is None else str(found))
            lines.append(f"| {strategy} | {group} | " + " | ".join(cells) + " |")
    return lines


def report(out: Path, broker: Path | None = None) -> str:
    events, baseline = pd.read_pickle(out / "events.pkl"), pd.read_pickle(out / "baseline.pkl")
    lines = [f"signals {len(events)}, sessions {events['date'].min():%Y-%m-%d} to {events['date'].max():%Y-%m-%d}"]
    if broker:
        flags = json.loads(broker.read_text(encoding="utf-8"))["symbols"]
        easy = {phs._path(Path(), k).name[:-7]: bool(v["shortable"] and v["easy_to_borrow"]) for k, v in flags.items()
                if v.get("shortable") is not None and v.get("easy_to_borrow") is not None}
        events["easy"] = events["symbol"].map(easy)
    for strategy in (*STRATEGIES, *CONTROL):
        mine = events[events["strategy"] == strategy]
        inside, outside = int(mine["tradable"].sum()), int(mine["outside"].sum())
        lines += ["", f"## {strategy} short", "", f"signals: tradable {inside} on "
                  f"{mine.loc[mine['tradable'], 'symbol'].nunique()} stocks, outside {outside} on "
                  f"{mine.loc[mine['outside'], 'symbol'].nunique()}", "",
                  "| h | lab edge | tradable: trades / sessions | beta-adj | edge | median edge | net edge | outside edge | "
                  "outside minus tradable |", "|" + "---|" * 9]
        for h in HORIZONS:
            cell = {g: edges(mine, baseline, g, h) for g in GROUPS}
            gap = srl.block_test(paired_gap(cell["outside"], cell["tradable"]).to_numpy(), max(21, 2 * h))
            t = cell["tradable"]
            lines.append(
                f"| {h} | {srl._text(srl.judge(cell['lab'], 'edge', h))} | {t['edge'].notna().sum()} / "
                f"{t.dropna(subset=['edge'])['date'].nunique()} | {srl._text(srl.judge(t, f'beta{h}', h))} | "
                f"{srl._text(srl.judge(t, 'edge', h))} | {t['edge'].median():+.2f} | {srl._text(srl.judge(t, 'net', h))} | "
                f"{srl._text(srl.judge(cell['outside'], 'edge', h))} | {srl._text(gap)} |")
        for h in sorted({h for s, h in JUDGED if s == strategy} | ({10, 20, 60} if strategy in CONTROL else set())):
            cell = edges(mine, baseline, "tradable", h).dropna(subset=["net"])
            days = cell.groupby([cell["date"].dt.year, "date"])["net"].mean().groupby(level=0)
            lines.append(f"- h{h} net edge by year: " + "; ".join(f"{y}: {m:+.2f} ({n})" for y, m, n in
                                                                 zip(days.mean().index, days.mean(), days.size())))
            if broker:
                for group in ("tradable", "outside"):
                    part = edges(mine, baseline, group, h)
                    for flag in (True, False):
                        some = part[part["easy"] == flag]
                        lines.append(f"  - {group}, easy to borrow today = {flag}: {len(some)} trades, edge "
                                     f"{srl._text(srl.judge(some, 'edge', h))}")
    tests = [srl.judge(edges(events[events["strategy"] == s], baseline, "tradable", h), "net", h) for s, h in JUDGED]
    adjusted = srl.holm([1.0 if t["p"] is None else t["p"] for t in tests])
    lines += ["", f"## Judged: net edge on tradable, Holm over {len(JUDGED)}", ""]
    lines += [f"- {s} h{h}: {srl._text(t)}, sessions {t['n']}, p {t['p']}, Holm {p:.4f} -> {verdict(t, p)}"
              for (s, h), t, p in zip(JUDGED, tests, adjusted)]
    return "\n".join(lines + _curve_lines(out)) + "\n"


def company_names(prices: Path, routes: Path) -> list[str]:
    """The stored symbols without the benchmarks and without what the routes call something else than a stock."""
    rows = json.loads(routes.read_text(encoding="utf-8-sig")).get("routes") or []
    other = {phs._path(prices, str(r.get("ticker") or "")).name for r in rows
             if str(r.get("instrument_type") or "").lower() not in {"equity_candidate", ""}}
    return sorted(p.name[:-7] for p in prices.glob("*.csv.gz")
                  if p.name not in other and p.name[:-7] not in phs.BENCHMARKS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("scan", "samples", "curve", "report"))
    parser.add_argument("--prices", type=Path, help="data/price_history (scan, samples, curve)")
    parser.add_argument("--routes", type=Path, help="all_listed_universe_routes_latest.json (scan)")
    parser.add_argument("--signals", type=Path, nargs="+", help="the strategy lab's signal files (samples)")
    parser.add_argument("--group", choices=("lab", "tradable"), default="lab")
    parser.add_argument("--seed", type=int, default=SEEDS[0])
    parser.add_argument("--broker", type=Path, help="short_gate_data_latest.json: the split by today's flag (report)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)
    if args.command == "report":
        text = report(args.out, args.broker)
        (args.out / "report.md").write_text(text, encoding="utf-8")
        print(text)
    elif args.prices is None:
        parser.error(f"{args.command} needs --prices")
    elif args.command == "samples":
        if not args.signals:
            parser.error("samples needs --signals")
        samples(args.prices, args.signals, args.out)
    elif args.command == "curve":
        curve(args.prices, args.out, args.group, args.seed)
    else:
        if args.routes is None:
            parser.error("scan needs --routes")
        names = company_names(args.prices, args.routes)
        scan(args.prices, args.out, names[:args.limit] if args.limit else names, min(args.workers, 4))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
