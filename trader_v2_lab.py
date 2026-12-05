"""Traders' signals against Giannis v2: does a technical entry do better on a company v2 rates well? Research only.

Owner 2026-12-04 («Υποψήφια × v2», RULES_REVIEW section 22). The traders' playbooks decide on price and volume;
Giannis v2 (``giannis_v2.py``) is the fundamental score from the proven parts. Here every signal of the strategy lab's
five years (``output/strategy_lab/strategy_lab_signals_latest.csv.gz`` and the legacy playbooks' file; entry at the
signal close, ``x10``/``x20`` = the directional excess over SPY) takes the v2 rank of its company as known at the last
month start on or before the signal (``giannis_v2_monthly.csv.gz``, written by ``fundamental_lab.py``, point in time;
older than ``MAX_AGE_DAYS`` = unknown, left out).

**Hypotheses (pre-registered 2026-12-04, before the first join):** a long signal does better on a company in the top
``TOP`` of v2 than on the rest; a short signal does better on a company in the bottom ``TOP`` than on the rest. Primary
horizon ``PRIMARY`` sessions. Per strategy and side: the month-by-month mean difference (``MIN_PER_GROUP`` signals in
each group that month), a 95% interval from blocks of ``BLOCK_MONTHS`` months, years positive, and a bootstrap p with
Holm across every strategy and side. "passes" = Holm p < 0.05 and positive; the pooled longs and shorts are shown
beside. A pass would be a candidate for a trader-side shadow filter; nothing changes here.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import random
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parent
LAB = ROOT / "output" / "strategy_lab"
SIGNAL_FILES = ("strategy_lab_signals_latest.csv.gz", "strategy_lab_legacy_signals_latest.csv.gz")
V2_FILE = "giannis_v2_monthly.csv.gz"
TOP = 0.40
HORIZONS = (10, 20)
PRIMARY = 20
MAX_AGE_DAYS = 45
MIN_PER_GROUP = 5
BLOCK_MONTHS = 3
BOOTSTRAP = 2000
HYPOTHESES = {"long": f"top {int(TOP * 100)}% of v2 beats the rest",
              "short": f"bottom {int(TOP * 100)}% of v2 beats the rest"}


def join(signals: pd.DataFrame, table: pd.DataFrame) -> pd.DataFrame:
    """Each signal with ``v2_rank`` (its company's percentile among that month start's known v2), or NaN."""
    table = table.dropna(subset=["v2"]).copy()
    table["date"] = pd.to_datetime(table["date"])
    table["v2_rank"] = table.groupby("date")["v2"].rank(pct=True)
    table = table.rename(columns={"ticker": "symbol", "date": "v2_date"})[["symbol", "v2_date", "v2_rank"]]
    sig = signals.copy()
    sig["date"] = pd.to_datetime(sig["date"])
    sig = sig.sort_values("date").reset_index(drop=True)
    table = table.sort_values("v2_date")
    joined = pd.merge_asof(sig, table, left_on="date", right_on="v2_date", by="symbol", direction="backward")
    stale = (joined["date"] - joined["v2_date"]).dt.days > MAX_AGE_DAYS
    joined.loc[stale, "v2_rank"] = float("nan")
    return joined


def _spread(cell: pd.DataFrame, side: str, horizon: int, seed: int = 7) -> dict[str, Any]:
    good = cell["v2_rank"] >= 1 - TOP if side == "long" else cell["v2_rank"] < TOP
    cell = cell.assign(good=good, month=cell["date"].dt.to_period("M").astype(str))
    diffs, months = [], []
    for month, group in cell.groupby("month"):
        a, b = group.loc[group["good"], f"x{horizon}"].dropna(), group.loc[~group["good"], f"x{horizon}"].dropna()
        if len(a) >= MIN_PER_GROUP and len(b) >= MIN_PER_GROUP:
            diffs.append(float(a.mean() - b.mean()))
            months.append(month)
    if len(diffs) < 6:
        return {"months": len(diffs), "spread_pct": None}
    rng = random.Random(seed)
    boots = []
    for _ in range(BOOTSTRAP):
        sample: list[float] = []
        while len(sample) < len(diffs):
            start = rng.randrange(len(diffs))
            sample += (diffs + diffs)[start:start + BLOCK_MONTHS]  # circular: the last months weigh as the others
        boots.append(sum(sample[:len(diffs)]) / len(diffs))
    boots.sort()
    years: dict[str, list[float]] = {}
    for month, d in zip(months, diffs):
        years.setdefault(month[:4], []).append(d)
    mean = sum(diffs) / len(diffs)
    p = min(1.0, 2 * min(sum(b <= 0 for b in boots), sum(b >= 0 for b in boots)) / BOOTSTRAP)
    return {"months": len(diffs), "spread_pct": round(mean, 3),
            "ci95_pct": [round(boots[int(0.025 * BOOTSTRAP)], 3), round(boots[int(0.975 * BOOTSTRAP)], 3)],
            "years_positive": f"{sum(1 for v in years.values() if sum(v) > 0)}/{len(years)}", "p": round(p, 4),
            "signals_good": int(cell["good"].sum()), "signals_rest": int((~cell["good"]).sum())}


def analyse(joined: pd.DataFrame) -> dict[str, Any]:
    known = joined.dropna(subset=["v2_rank"])
    cells = []
    for (strategy, side), cell in known.groupby(["strategy", "side"]):
        cells.append({"strategy": strategy, "side": side, "signals": len(cell),
                      **{str(h): _spread(cell, side, h) for h in HORIZONS}})
    for side in ("long", "short"):
        # review 2026-12-04: several (legacy) playbooks give the very same signal - one stock, one day, one side - so
        # the pooled cell counts each trade once
        cell = known[known["side"] == side].drop_duplicates(subset=["symbol", "date", "side"])
        if len(cell):
            cells.append({"strategy": "all", "side": side, "signals": len(cell),
                          **{str(h): _spread(cell, side, h) for h in HORIZONS}})
    tested = sorted((c for c in cells if c["strategy"] != "all" and c[str(PRIMARY)].get("p") is not None),
                    key=lambda c: c[str(PRIMARY)]["p"])
    m = len(tested)
    running = 0.0
    for k, c in enumerate(tested):  # Holm step-down, kept monotone
        running = max(running, min(1.0, (m - k) * c[str(PRIMARY)]["p"]))
        c["holm_p"] = round(running, 4)
    for c in cells:
        s = c[str(PRIMARY)]
        if s.get("spread_pct") is None:
            c["verdict"] = "insufficient"
        elif c["strategy"] == "all":
            c["verdict"] = "pooled (description)"
        elif c.get("holm_p", 1.0) < 0.05:
            c["verdict"] = "passes" if s["spread_pct"] > 0 else "reversed"
        else:
            c["verdict"] = "no edge"
    return {"schema": "ecosystem.trader_v2_lab.v1", "hypotheses": HYPOTHESES, "top": TOP, "primary": PRIMARY,
            "signals": int(len(joined)), "with_v2": int(len(known)), "cells": cells, "tests": m}


def render(result: dict[str, Any]) -> str:
    def cell(s: dict[str, Any]) -> str:
        return "—" if s.get("spread_pct") is None else \
            f"{s['spread_pct']:+.2f} [{s['ci95_pct'][0]}, {s['ci95_pct'][1]}] {s['years_positive']} ({s['months']} μήνες)"

    lines = [f"# Τα σήματα των traders απέναντι στο Giannis v2 ({str(result.get('generated_at', ''))[:10]})", "",
             f"Σήματα {result['signals']} · με γνωστό v2 {result['with_v2']}. Υποθέσεις (ορισμένες από πριν): long - το "
             f"κορυφαίο {int(TOP * 100)}% του v2 πάει καλύτερα από τα υπόλοιπα· short - το χειρότερο {int(TOP * 100)}% "
             f"πάει καλύτερα. Διαφορά μέσης υπέρβασης SPY (στην κατεύθυνση της θέσης) ανά μήνα, κύριος ορίζοντας "
             f"{PRIMARY} συνεδρίες, Holm σε {result['tests']} τεστ. Μόνο έρευνα: τίποτα δεν αλλάζει.", "",
             "| στρατηγική · κατεύθυνση | σήματα | 10 συν. | 20 συν. | Holm p | απόφαση |", "|---|---|---|---|---|---|"]
    for c in sorted(result["cells"], key=lambda c: (c["strategy"] == "all", c["strategy"], c["side"])):
        lines.append(f"| {c['strategy']} · {c['side']} | {c['signals']} | {cell(c['10'])} | {cell(c['20'])} | "
                     f"{c.get('holm_p', '—')} | **{c['verdict']}** |")
    lines += ["", "Survivorship: μόνο οι σημερινές εταιρείες. Το v2 είναι αυτό της αρχής του μήνα, με ό,τι είχε κατατεθεί "
                  "ως τότε· ένα σήμα χωρίς γνωστό v2 μένει έξω."]
    return "\n".join(lines) + "\n"


def run(lab_dir: Path = LAB, *, write: bool = True) -> dict[str, Any]:
    frames = [pd.read_csv(lab_dir / name, usecols=["strategy", "symbol", "date", "side", "x10", "x20"])
              for name in SIGNAL_FILES if (lab_dir / name).is_file()]
    signals = pd.concat(frames, ignore_index=True)
    result = analyse(join(signals, pd.read_csv(lab_dir / V2_FILE)))
    result["generated_at"] = datetime.now(timezone.utc).isoformat()
    if write:
        (lab_dir / "trader_v2_latest.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        (lab_dir / "trader_v2_latest.md").write_text(render(result), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lab", type=Path, default=LAB)
    args = parser.parse_args(argv)
    result = run(args.lab)
    print(json.dumps({"signals": result["signals"], "with_v2": result["with_v2"],
                      "passes": [f"{c['strategy']}:{c['side']}" for c in result["cells"] if c["verdict"] == "passes"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
