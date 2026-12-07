"""Fundamental rules lab: does passing each of Babis's fundamental rules predict a better return? Research only.

Owner 2026-11-03 (rules review, part 2 - F1-F5, docs/RULES_REVIEW.md): the technical rules were judged on five years
of evidence; the eight fundamental rules of ``scanner_config.json`` (roe, margins, growth, debt, current ratio,
forward P/E) are fixed levels without any. This lab replays them point in time on the stored SEC companyfacts
(``cache/sec_companyfacts``, every filing with its ``filed`` date) and the five-year daily prices
(``data/price_history``):

* on the first session of every month, for every company with both, the ratios are computed with only the facts
  filed by that day (``sec_fundamental_ratios.compute_ratios``; an income statement or balance sheet older than
  ``MAX_PERIOD_AGE_DAYS`` is unknown, as live);
* the forward return over ``HORIZONS`` sessions from that day's close, minus the median of all companies that day
  (the cross-section is the baseline: no SPY, no look at the market's direction), clipped to that day's
  1st-99th percentile so a reverse split or a bad print cannot dominate a mean;
* per rule: the excess of the companies that pass against those that fail, per date and then averaged over the
  dates, with a 95% interval from a block bootstrap over months and the share of years where passing was better;
  plus the excess by decile of the metric, so the level of the threshold can be judged, not only its direction.

Forward P/E has no history (analyst estimates): the trailing P/E stands in for it - market cap / trailing net income.
The market cap is the day's own: the share count filed by that day x the close put back on that count's basis (review
2026-12-08: today's count stood in when it differed by more than 1.8x, so later dilution made small companies large).
The splits in between are measured by ``volume_splits`` (FINRA's volume as traded against the store's adjusted volume);
where a split cannot be measured the size is unknown; without FINRA reports, ``split_factor`` reads the share counts.
The day's traded price (the low-price penalty, Babis's sub-$1 flag) comes from the same measure.
A negative P/E (losses) is its own group, never "below 35".
F3 (filing recency): the excess by days since the last 10-Q/10-K was filed. Unknown stays unknown: a company without
a value is in neither group. Survivorship: the price store holds today's companies only, so the delisted ones are
missing - the results compare survivors with survivors.

Fundamental factors (owner 2026-11-15, docs/FUNDAMENTAL_FACTORS_PLAN.md, phase 1): the same observations also carry
the six factors of ``fundamental_factors.py`` and the two composites ranked per date; per factor, the rank IC (signed
in the literature's direction, t from the month blocks), best against worst quintile, each leg against the rest, large
against micro caps and within the companies today's rules already score >= 60, with the phase-2 verdict.

    fundamental_lab.py                    # output/strategy_lab/fundamental_rules_latest.json/.md + fundamental_factors_latest.md
    fundamental_lab.py --paper-positions  # the closed paper positions by the composites they opened with (read-only)

Giannis's score piece by piece (owner 2026-12-04, RULES_REVIEW section 18): the pieces of the live score that can be
rebuilt from the facts filed by each month start (rule base, liquidity points, low-price and stale-report penalties,
the partial score in the live tiers' limits) and Giannis v2 (``giannis_v2.py``), written to
``output/strategy_lab/giannis_components_latest.md``.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timezone
import gzip
import json
from pathlib import Path
import random
import sys
from typing import Any

import fundamental_factors
import finra_short_interest
import giannis_v2
import insider_transactions

ROOT = Path(__file__).resolve().parent
PRICES = ROOT / "data" / "price_history"
FACTS = ROOT / "cache" / "sec_companyfacts"
TICKERS = ROOT / "cache" / "sec_company_tickers_exchange.json"
CONFIG = ROOT / "scanner_config.json"
OUT = ROOT / "output" / "strategy_lab"
SCHEMA = "ecosystem.fundamental_rules_lab.v1"
HORIZONS = (20, 60, 120)
MAIN_HORIZON = 60
BOOTSTRAP = 2000
BLOCK_MONTHS = 3
SPLIT_RATIO = 1.8
CLIP = 0.01  # forward returns are clipped to the day's 1st-99th percentile (bad prints, reverse splits)
PE_BUCKETS = ((None, 0.0, "negative (losses)"), (0.0, 15.0, "0-15"), (15.0, 25.0, "15-25"), (25.0, 35.0, "25-35"),
              (35.0, 50.0, "35-50"), (50.0, 100.0, "50-100"), (100.0, None, ">100"))
RECENCY_BUCKETS = ((0, 30, "0-30"), (31, 60, "31-60"), (61, 100, "61-100"), (101, 200, "101-200"), (201, None, ">200"))
SHARES = ("EntityCommonStockSharesOutstanding",)
REPORT_FORMS = frozenset({"10-K", "10-Q", "20-F", "40-F", "10-KT", "10-QT"})


def load_prices(path: Path) -> tuple[list[date], list[float]]:
    days, closes = [], []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        next(fh, None)
        for line in fh:
            parts = line.rstrip().split(",")
            try:
                day, close = date.fromisoformat(parts[0]), float(parts[4])
            except (IndexError, ValueError):
                continue
            if close > 0:
                days.append(day)
                closes.append(close)
    return days, closes


def load_volumes(path: Path) -> dict[date, float]:
    """The store's daily volumes, split-adjusted like its closes."""
    out: dict[date, float] = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        header = [name.strip().lower() for name in next(fh, "").split(",")]
        if "volume" not in header:
            return out
        column = header.index("volume")
        for line in fh:
            parts = line.rstrip().split(",")
            try:
                out[date.fromisoformat(parts[0])] = float(parts[column])
            except (IndexError, ValueError):
                continue
    return out


def month_starts(days: list[date]) -> list[date]:
    out, seen = [], set()
    for day in days:
        if (day.year, day.month) not in seen:
            seen.add((day.year, day.month))
            out.append(day)
    return out[1:]  # the first month of the store may start mid-month


def _shares(raw: dict[str, Any], as_of: date | None) -> float | None:
    point = _shares_point(raw, as_of)
    return point[2] if point else None


def _shares_point(raw: dict[str, Any], as_of: date | None) -> tuple[str, str, float] | None:
    """The newest cover-page share count: (filed, the date it counts, shares)."""
    points = []
    for concept in SHARES:
        for rows in (((raw.get("facts") or {}).get("dei") or {}).get(concept) or {}).get("units", {}).values():
            for fact in rows or []:
                filed = str(fact.get("filed") or "")[:10]
                if isinstance(fact.get("val"), (int, float)) and fact["val"] > 0 and filed and \
                        (as_of is None or filed <= as_of.isoformat()):
                    points.append((filed, str(fact.get("end") or ""), float(fact["val"])))
    return max(points) if points else None


def _last_report(raw: dict[str, Any], as_of: date) -> date | None:
    """Date the last 10-Q/10-K (or foreign equivalent) was filed by ``as_of``, read from the facts' filings."""
    return _last_report_with_form(raw, as_of)[0]


def _last_report_with_form(raw: dict[str, Any], as_of: date) -> tuple[date | None, str | None]:
    latest, form = None, None
    for taxonomy in ("us-gaap", "ifrs-full"):
        for name in ("Assets", "Revenues", "NetIncomeLoss", "ProfitLoss"):
            for rows in (((raw.get("facts") or {}).get(taxonomy) or {}).get(name) or {}).get("units", {}).values():
                for fact in rows or []:
                    filed = str(fact.get("filed") or "")[:10]
                    if fact.get("form") in REPORT_FORMS and filed and filed <= as_of.isoformat() and \
                            (latest is None or filed > latest):
                        latest, form = filed, fact.get("form")
    return (date.fromisoformat(latest) if latest else None), form


def company_rows(task: tuple[str, str, str, list[str]]) -> list[dict[str, Any]]:
    """Every month-start observation of one company: ratios point in time and forward returns."""
    import sec_fundamental_ratios as sfr

    ticker, facts_path, price_path, starts, *rest = task
    insider_trades, insider_coverage, finra_rows = (list(rest) + [None, None, None])[:3]
    try:
        raw = json.loads(gzip.decompress(Path(facts_path).read_bytes()))
        days, closes = load_prices(Path(price_path))
    except (OSError, EOFError, ValueError):
        return []
    index = {d: k for k, d in enumerate(days)}
    splits = volume_splits(finra_rows, load_volumes(Path(price_path))) if finra_rows else None
    latest = _shares_point(raw, None)
    piotroski_cache: dict[str, float | None] = {}
    out = []
    for text in starts:
        day = date.fromisoformat(text)
        k = index.get(day)
        if k is None:
            continue
        ratios = sfr.compute_ratios(raw, day)
        values = dict(ratios["values"])
        periods = ratios["periods"]
        for metric, end in (("income", periods.get("income_statement_end")), ("balance", periods.get("balance_sheet_end"))):
            if end is None or (day - end).days > sfr.MAX_PERIOD_AGE_DAYS:
                keys = sfr.FLOW_METRICS if metric == "income" else sfr.BALANCE_METRICS
                values.update({key: None for key in keys})
        income = sfr.flow(sfr._facts(raw, sfr.CONCEPTS["net_income"], day))
        point = _shares_point(raw, day)
        shares = point[2] if point else None  # as filed, like FINRA's positions
        price_split, count_split = day_splits(raw, day, point, splits, latest)
        market_cap = real_price(closes[k], count_split) * shares if shares and count_split else None
        pe = None
        if income and income["ttm"] and market_cap and income.get("end") and (day - income["end"]).days <= sfr.MAX_PERIOD_AGE_DAYS:
            pe = market_cap / income["ttm"]
        values["trailing_pe"] = pe
        report, report_form = _last_report_with_form(raw, day)
        forward = {h: (closes[k + h] / closes[k] - 1.0) if k + h < len(closes) else None for h in HORIZONS}
        factors = fundamental_factors.compute(raw, day)
        kpis = sector_kpis(raw, day)  # owner 2026-12-04: the sector agents' numeric KPIs
        giannis = giannis_pieces(raw, day, real_price(closes[k], price_split) if price_split else None,
                                 (day - report).days if report else None, report_form, piotroski_cache)
        # Form 4 open-market trades (insider_transactions.py): unknown when the index does not cover the day
        insider = insider_transactions.factors(insider_trades, day, insider_coverage)
        # FINRA short interest (finra_short_interest.py): only reports published by the day; unknown otherwise
        finra = finra_short_interest.factors(finra_rows, day, shares)
        finra = {name: finra[name] for name in finra_short_interest.FACTOR_NAMES}
        inputs = (values.get("debt_to_equity"), values.get("current_ratio"), giannis.get("ocf_ttm"),
                  giannis.get("fcf_ttm"), giannis.get("real_price"))
        level, _, known = babis_risk(*inputs)
        giannis["babis_risk_level"], giannis["babis_risk_known"] = level, known
        # review 2026-12-04: a flag whose own input is unknown is unknown (None), not "without the flag" - the level
        # still treats it as live does (no flag), but the flag-by-flag comparison must not count it as clean
        giannis.update({f"babis_flag_{name}": value for name, value in babis_checks(*inputs).items()})
        giannis["petros_dcf_upside"] = dcf_upside(giannis.get("fcf_ttm"), giannis.get("cash_raw"),
                                                  giannis.get("debt_raw"), market_cap)
        out.append({"ticker": ticker, "date": text, "values": values,
                    "days_since_report": (day - report).days if report else None, "forward": forward,
                    "factors": {**factors["values"], **insider, **finra, **giannis, **kpis},
                    "factor_partial": sorted(factors["partial"]),
                    "market_cap": market_cap})
    return out


def collect(limit: int | None = None, workers: int = 4) -> list[dict[str, Any]]:
    import periodic_filing

    mapping = periodic_filing.ticker_to_cik(TICKERS)
    insider = insider_transactions.InsiderSource()
    finra = finra_short_interest.load()
    tasks = []
    calendar: list[date] = []
    for price in sorted(PRICES.glob("*.csv.gz")):
        ticker = price.name[:-len(".csv.gz")]
        cik = mapping.get(ticker.upper())
        facts = FACTS / f"CIK{int(cik):010d}.json.gz" if cik else None
        if facts is None or not facts.exists():
            continue
        if not calendar:
            days, _ = load_prices(PRICES / "SPY.csv.gz") if (PRICES / "SPY.csv.gz").exists() else load_prices(price)
            calendar = month_starts(days)
        tasks.append((ticker, str(facts), str(price), [d.isoformat() for d in calendar],
                      insider.trades(cik) if insider.coverage else None, insider.coverage,
                      finra.rows(ticker) or None))
    if limit:
        tasks = tasks[:limit]
    rows: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for part in pool.map(company_rows, tasks, chunksize=8):
            rows.extend(part)
    return rows


def add_excess(rows: list[dict[str, Any]]) -> None:
    """Forward return minus the same date's median of all companies (the cross-section baseline)."""
    by_date: dict[tuple[str, int], list[float]] = defaultdict(list)
    for row in rows:
        for h, value in row["forward"].items():
            if value is not None:
                by_date[(row["date"], h)].append(value)
    bounds = {}
    for key, values in by_date.items():
        values.sort()
        n = len(values)
        bounds[key] = (values[n // 2], values[int(n * CLIP)], values[min(n - 1, int(n * (1 - CLIP)))])
    for row in rows:
        row["excess"] = {}
        for h, v in row["forward"].items():
            if v is None:
                row["excess"][h] = None
                continue
            median, low, high = bounds[(row["date"], h)]
            row["excess"][h] = min(max(v, low), high) - median  # a reverse split or bad print never dominates


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def spread(rows: list[dict[str, Any]], group_a, group_b, horizon: int, seed: int = 7) -> dict[str, Any]:
    """Mean over dates of (mean excess of group A - of group B), a month-block bootstrap interval, years positive."""
    per_date: dict[str, tuple[list[float], list[float]]] = defaultdict(lambda: ([], []))
    n_a = n_b = 0
    for row in rows:
        value = row["excess"].get(horizon)
        if value is None:
            continue
        if group_a(row):
            per_date[row["date"]][0].append(value)
            n_a += 1
        elif group_b(row):
            per_date[row["date"]][1].append(value)
            n_b += 1
    dates = sorted(d for d, (a, b) in per_date.items() if len(a) >= 5 and len(b) >= 5)
    diffs = [_mean(per_date[d][0]) - _mean(per_date[d][1]) for d in dates]
    hits = [_mean([1.0 if x > 0 else 0.0 for x in per_date[d][0]]) - _mean([1.0 if x > 0 else 0.0 for x in per_date[d][1]])
            for d in dates]
    if not diffs:
        return {"dates": 0, "n_pass": n_a, "n_fail": n_b, "spread_pct": None}
    rng = random.Random(seed)
    boots = []
    for _ in range(BOOTSTRAP):
        sample: list[float] = []
        while len(sample) < len(diffs):
            start = rng.randrange(len(diffs))
            sample += diffs[start:start + BLOCK_MONTHS]
        boots.append(_mean(sample[:len(diffs)]))
    boots.sort()
    years: dict[str, list[float]] = defaultdict(list)
    for d, x in zip(dates, diffs):
        years[d[:4]].append(x)
    positive = sum(1 for v in years.values() if _mean(v) > 0)
    return {"dates": len(dates), "n_pass": n_a, "n_fail": n_b, "spread_pct": round(_mean(diffs) * 100, 2),
            "ci95_pct": [round(boots[int(0.025 * BOOTSTRAP)] * 100, 2), round(boots[int(0.975 * BOOTSTRAP)] * 100, 2)],
            "years_positive": f"{positive}/{len(years)}",
            "beat_median_diff_pts": round(_mean(hits) * 100, 1)}


def by_bucket(rows: list[dict[str, Any]], key, buckets, horizon: int) -> list[dict[str, Any]]:
    out = []
    for low, high, label in buckets:
        values = [r["excess"][horizon] for r in rows if r["excess"].get(horizon) is not None
                  and (v := key(r)) is not None and (low is None or v >= low) and (high is None or v < high)]
        out.append({"bucket": label, "n": len(values), "mean_excess_pct": round(_mean(values) * 100, 2) if values else None,
                    "share_above_median": round(sum(1 for v in values if v > 0) / len(values), 3) if values else None})
    return out


def deciles(rows: list[dict[str, Any]], metric: str, horizon: int) -> list[dict[str, Any]]:
    known = sorted((r["values"][metric], r["excess"][horizon]) for r in rows
                   if r["values"].get(metric) is not None and r["excess"].get(horizon) is not None)
    out = []
    for q in range(10):
        part = known[q * len(known) // 10:(q + 1) * len(known) // 10]
        if part:
            out.append({"decile": q + 1, "from": round(part[0][0], 4), "to": round(part[-1][0], 4), "n": len(part),
                        "mean_excess_pct": round(_mean([e for _, e in part]) * 100, 2)})
    return out


def analyse(rows: list[dict[str, Any]], rules: list[dict[str, Any]]) -> dict[str, Any]:
    import operator

    ops = {">=": operator.ge, "<=": operator.le}
    results = {}
    for rule in rules:
        metric = "trailing_pe" if rule["metric"] == "forward_pe" else rule["metric"]
        level, compare = rule["value"], ops[rule["operator"]]
        invalid = rule.get("invalid_at_or_below")

        def passed(r, metric=metric, level=level, compare=compare, invalid=invalid):
            v = r["values"].get(metric)
            return v is not None and not (invalid is not None and v <= invalid) and compare(v, level)

        def failed(r, metric=metric, passed=passed):
            return r["values"].get(metric) is not None and not passed(r)

        results[rule["metric"]] = {
            "measured_as": metric, "rule": f"{rule['metric']} {rule['operator']} {level}",
            "pass_vs_fail": {str(h): spread(rows, passed, failed, h) for h in HORIZONS},
            "unknown_share": round(sum(1 for r in rows if r["values"].get(metric) is None) / len(rows), 3),
            "deciles_60": deciles(rows, metric, MAIN_HORIZON)}
    weights = {r["metric"]: r["weight"] for r in rules}
    total = sum(weights.values())

    def score(r):
        known = [m for m in weights if r["values"].get("trailing_pe" if m == "forward_pe" else m) is not None]
        if len(known) < len(weights) - 2:
            return None
        got = 0.0
        for rule in rules:
            m = "trailing_pe" if rule["metric"] == "forward_pe" else rule["metric"]
            v = r["values"].get(m)
            if v is not None and not (rule.get("invalid_at_or_below") is not None and v <= rule["invalid_at_or_below"]) \
                    and ops[rule["operator"]](v, rule["value"]):
                got += rule["weight"]
        return got / total * 100

    for r in rows:
        r["score"] = score(r)
    score_buckets = ((0, 20, "0-20"), (20, 40, "20-40"), (40, 60, "40-60"), (60, 80, "60-80"), (80, 101, "80-100"))
    return {
        "rules": results,
        "score_buckets": {str(h): by_bucket(rows, lambda r: r["score"], score_buckets, h) for h in HORIZONS},
        "score_high_vs_low_60": spread(rows, lambda r: (r["score"] or -1) >= 70, lambda r: r["score"] is not None
                                       and r["score"] < 40, MAIN_HORIZON),
        "pe_buckets": {str(h): by_bucket(rows, lambda r: (v if (v := r["values"].get("trailing_pe")) is None or v > 0
                                                          else -1.0), PE_BUCKETS, h) for h in HORIZONS},
        "negative_pe_vs_0_35": spread(rows, lambda r: (r["values"].get("trailing_pe") or 1) < 0,
                                      lambda r: 0 < (r["values"].get("trailing_pe") or -1) <= 35, MAIN_HORIZON),
        "days_since_report": {str(h): by_bucket(rows, lambda r: r["days_since_report"], RECENCY_BUCKETS, h)
                              for h in HORIZONS},
    }


# --- Fundamental factors (owner 2026-11-15, docs/FUNDAMENTAL_FACTORS_PLAN.md, phase 1) ---------------------------
FACTOR_SIGNS = {"cfo_to_assets": 1, "cash_op_profit": 1, "net_equity_finance": -1, "net_external_finance": -1,
                "d_roa": 1, "asset_growth": -1, "long_quality": 1, "avoid": -1,  # the literature's direction
                # insiders buying on the open market predicts, selling much less (Lakonishok-Lee 2001)
                "insider_buyers_90d": 1, "insider_net_buy_180d": 1,
                # only the insiders who do not trade the same month every year (Cohen-Malloy-Pomorski 2012)
                "insider_opp_buyers_90d": 1, "insider_opp_sellers_90d": -1,
                # FINRA short interest: more shorting, lower returns (Asquith-Pathak-Ritter 2005; days to cover:
                # Hong-Li-Ni-Scheinkman-Yan 2016); shorts rising, the same direction (owner 2026-12-01)
                "short_interest_pct_shares": -1, "days_to_cover": -1, "short_interest_change_pct": -1}
# Sparse events (most companies have none): quintiles do not form, so the groups are "has one" against "has none"
EVENT_FACTORS = {"insider_buyers_90d", "insider_opp_buyers_90d", "insider_opp_sellers_90d"}
LARGE_CAP = 3e8  # below ~$300 million = micro caps, where most anomalies live and trading costs are highest
SIGNIFICANT_T = 2.0  # phase 2 gate; promotion asks for t >= 3 (Harvey-Liu-Zhu)


def add_factor_ranks(rows: list[dict[str, Any]]) -> None:
    """Per date: the run-style composites and every factor's quintile (1 = lowest value, 5 = highest)."""
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[row["date"]].append(row)
    for day_rows in by_date.values():
        combos = fundamental_factors.composites({"values": r.get("factors") or {}} for r in day_rows)
        for row, combo in zip(day_rows, combos):
            row.setdefault("factors", {})
            row["factors"] = {**row["factors"], "long_quality": (combo or {}).get("long_quality"),
                              "avoid": (combo or {}).get("avoid")}
        for name in FACTOR_SIGNS:
            ranks = fundamental_factors.percentiles([r["factors"].get(name) for r in day_rows])
            for row, rank in zip(day_rows, ranks):
                row.setdefault("quintile", {})[name] = None if rank is None else min(5, int(rank * 5) + 1)


def _block_interval(series: list[float], seed: int = 11) -> tuple[float, float, float, float]:
    """Mean, 95% month-block bootstrap interval and a t-like ratio (mean / bootstrap standard error)."""
    rng = random.Random(seed)
    boots = []
    for _ in range(BOOTSTRAP):
        sample: list[float] = []
        while len(sample) < len(series):
            start = rng.randrange(len(series))
            sample += series[start:start + BLOCK_MONTHS]
        boots.append(_mean(sample[:len(series)]))
    boots.sort()
    mean = _mean(series)
    centre = _mean(boots)
    se = (sum((b - centre) ** 2 for b in boots) / (len(boots) - 1)) ** 0.5
    return mean, boots[int(0.025 * BOOTSTRAP)], (boots[int(0.975 * BOOTSTRAP)]), (mean / se if se else 0.0)


def rank_ic(rows: list[dict[str, Any]], name: str, horizon: int,
            signs: dict[str, int] | None = None) -> dict[str, Any]:
    """Mean over dates of the Spearman correlation between the factor and the excess return, signed so that the
    literature's direction is positive; with a month-block interval and t (overlapping horizons are handled by the
    blocks, not by pretending months are independent)."""
    by_date: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for row in rows:
        value, excess = row["factors"].get(name), row["excess"].get(horizon)
        if value is not None and excess is not None:
            by_date[row["date"]].append((value, excess))
    ics = []
    for pairs in (by_date[d] for d in sorted(by_date)):
        if len(pairs) < 30:
            continue
        a = fundamental_factors.percentiles([p[0] for p in pairs])
        b = fundamental_factors.percentiles([p[1] for p in pairs])
        ma, mb = _mean(a), _mean(b)
        cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
        var = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
        if var:
            ics.append((signs or FACTOR_SIGNS)[name] * cov / var)
    if len(ics) < 6:
        return {"dates": len(ics), "ic": None}
    mean, low, high, t = _block_interval(ics)
    return {"dates": len(ics), "ic": round(mean, 4), "ci95": [round(low, 4), round(high, 4)], "t": round(t, 2)}


def factor_report(rows: list[dict[str, Any]], name: str, horizon: int,
                  signs: dict[str, int] | None = None) -> dict[str, Any]:
    """Best quintile against worst (in the literature's direction), each leg against the rest, by size."""
    good, bad = (5, 1) if (signs or FACTOR_SIGNS)[name] > 0 else (1, 5)

    def q(r):
        if name in EVENT_FACTORS:  # 5 = at least one event, 1 = none, None = unknown
            value = (r.get("factors") or {}).get(name)
            return None if value is None else 5 if value > 0 else 1
        return (r.get("quintile") or {}).get(name)

    known = [r for r in rows if q(r) is not None]
    large = [r for r in known if (r.get("market_cap") or 0) >= LARGE_CAP]
    small = [r for r in known if r.get("market_cap") is not None and r["market_cap"] < LARGE_CAP]
    scored = [r for r in known if (r.get("score") or -1) >= 60]  # the companies today's rules already like
    return {
        "coverage": round(len(known) / len(rows), 3) if rows else 0.0,
        "partial_share": round(sum(1 for r in known if name in (r.get("factor_partial") or [])) / len(known), 3) if known else None,
        "best_vs_worst": spread(rows, lambda r: q(r) == good, lambda r: q(r) == bad, horizon),
        "long_leg": spread(rows, lambda r: q(r) == good, lambda r: q(r) not in (None, good), horizon),
        "short_leg": spread(rows, lambda r: q(r) not in (None, bad), lambda r: q(r) == bad, horizon),
        "large_caps": spread(large, lambda r: q(r) == good, lambda r: q(r) == bad, horizon),
        "micro_caps": spread(small, lambda r: q(r) == good, lambda r: q(r) == bad, horizon),
        "within_rules_score_60": spread(scored, lambda r: q(r) == good, lambda r: q(r) == bad, horizon),
        "rank_ic": rank_ic(rows, name, horizon, signs),
    }


def verdict(report: dict[str, Any]) -> str:
    """Phase-2 gate: right sign at 20 and 60 sessions, |t| >= 2 on the rank IC at 60, not carried by micro caps."""
    ic20, ic60 = report["20"]["rank_ic"].get("ic"), report["60"]["rank_ic"]
    large = report["60"]["large_caps"].get("spread_pct")
    if ic20 is None or ic60.get("ic") is None:
        return "insufficient"
    if ic20 > 0 and ic60["ic"] > 0 and ic60["t"] >= SIGNIFICANT_T and (large or 0) > 0:
        return "passes (to shadow)"
    if ic60["ic"] < 0 and ic60["t"] <= -SIGNIFICANT_T:
        return "reversed"
    return "no edge"


def analyse_factors(rows: list[dict[str, Any]]) -> dict[str, Any]:
    add_factor_ranks(rows)
    out = {}
    for name in FACTOR_SIGNS:
        report = {str(h): factor_report(rows, name, h) for h in HORIZONS}
        report["verdict"] = verdict(report)
        out[name] = report
    return out


def render_factors(payload: dict[str, Any]) -> str:
    f = payload["factors"]
    lines = [f"# Θεμελιώδεις παράγοντες: εργαστήριο ({payload['generated_at'][:10]})", "",
             f"{payload['companies']} εταιρείες, {payload['observations']} παρατηρήσεις αρχής μήνα, {payload['first_date']} έως "
             f"{payload['last_date']}. Μόνο ό,τι είχε κατατεθεί στην SEC ως εκείνη τη μέρα. Υπέρβαση = απόδοση μείον τη διάμεσο "
             "όλων των εταιρειών της ίδιας μέρας. Μόνο έρευνα: τίποτα δεν αλλάζει σκορ, όρια ή εντολές.", "",
             "Κατεύθυνση: κάθε παράγοντας μετριέται προς την κατεύθυνση της βιβλιογραφίας (π.χ. λιγότερη έκδοση μετοχών = "
             "καλύτερο). Θετικό = η βιβλιογραφία επιβεβαιώνεται στο δικό σου σύμπαν.", "",
             "Όριο για shadow: σωστό πρόσημο σε 20 και 60 συνεδριάσεις, t ≥ 2 στο rank IC των 60, θετικό και στις μεγάλες "
             "εταιρείες (≥ $300 εκ.). Για πρόταση προαγωγής: t ≥ 3.", "",
             f"## Σύνοψη, {MAIN_HORIZON} συνεδριάσεις", "",
             "| παράγοντας | κάλυψη | rank IC (t) | καλύτερο − χειρότερο 20% | long πλευρά | short πλευρά | μεγάλες | micro | μέσα σε σκορ ≥ 60 | απόφαση |",
             "|---|---|---|---|---|---|---|---|---|---|"]

    def cell(s):
        return "—" if s.get("spread_pct") is None else f"{s['spread_pct']:+.2f}% [{s['ci95_pct'][0]}, {s['ci95_pct'][1]}] {s['years_positive']}"

    for name, report in f.items():
        r = report[str(MAIN_HORIZON)]
        ic = r["rank_ic"]
        ic_text = "—" if ic.get("ic") is None else f"{ic['ic']:+.3f} ({ic['t']})"
        lines.append(f"| {name} | {r['coverage']:.0%} | {ic_text} | {cell(r['best_vs_worst'])} | {cell(r['long_leg'])} | "
                     f"{cell(r['short_leg'])} | {cell(r['large_caps'])} | {cell(r['micro_caps'])} | "
                     f"{cell(r['within_rules_score_60'])} | **{report['verdict']}** |")
    lines += ["", "## Rank IC ανά ορίζοντα (t)", "", "| παράγοντας | " + " | ".join(f"{h} συν." for h in HORIZONS) + " |",
              "|---|" + "---|" * len(HORIZONS)]
    for name, report in f.items():
        lines.append(f"| {name} | " + " | ".join(
            "—" if report[str(h)]["rank_ic"].get("ic") is None else f"{report[str(h)]['rank_ic']['ic']:+.3f} ({report[str(h)]['rank_ic']['t']})"
            for h in HORIZONS) + " |")
    lines += ["", "Σημειώσεις:",
              "- Survivorship: οι τιμές έχουν μόνο τις σημερινές εταιρείες· όσες διαγράφηκαν λείπουν. Αυτό ευνοεί τις κακές "
              "μετοχές, άρα η short πλευρά μάλλον υποτιμάται.",
              "- Το beta δεν αφαιρείται: η βάση είναι η διάμεσος της ίδιας μέρας, όχι το SPY.",
              "- `insider_opp_*`: μόνο τα «ευκαιριακά» στελέχη (όχι τον ίδιο μήνα κάθε χρόνο, Cohen-Malloy-Pomorski 2012)· "
              "για τα σπάνια γεγονότα (`insider_*buyers*`, `*sellers*`) οι ομάδες είναι «έχει» έναντι «δεν έχει», όχι πεμπτημόρια.",
              "- `insider_*`: αγορές (P) και πωλήσεις (S) στο χρηματιστήριο από Form 4 (insider_transactions.py). "
              "Μηδέν αγοραστές μέσα στην περίοδο που καλύπτουν τα αρχεία της SEC είναι γνωστό μηδέν· έξω από αυτήν, άγνωστο.",
              "- `short_interest_pct_shares`, `days_to_cover`, `short_interest_change_pct`: το short interest της FINRA "
              "(finra_short_interest.py, μέσω OpenBB), δύο φορές τον μήνα· κάθε αναφορά μετρά από 8 εργάσιμες μετά την "
              "ημερομηνία της (όταν έχει δημοσιευτεί). Χωρίς αναφορά, με παλιά αναφορά ή με αναφορά split, άγνωστο.",
              "- `cash_op_profit` είναι προσέγγιση (λειτουργικά κέρδη μείον accruals), όχι η ακριβής κατασκευή Ball et al.",
              "- Τα στοιχεία χρηματοδότησης που μια εταιρεία δεν ανέφερε δεν γίνονται μηδέν· το «μερικό» μετρά πόσες "
              "τιμές χτίστηκαν χωρίς κάποιο από αυτά."]
    lines += ["", "Μερικές τιμές (χωρίς κάποιο προαιρετικό στοιχείο): " + ", ".join(
        f"{name} {report[str(MAIN_HORIZON)]['partial_share']:.0%}" for name, report in f.items()
        if report[str(MAIN_HORIZON)].get("partial_share") is not None)]
    return "\n".join(lines) + "\n"


# --- Giannis's score, piece by piece (owner 2026-12-04, RULES_REVIEW section 18) ---------------------------------
# The live score (giannis_rule_based_from_shortlist.score_row) adds to the rule base (the only piece with five-year
# evidence until now) liquidity points, a catalyst, smart money and penalties. The pieces that can be rebuilt from
# the SEC facts filed by each month start are rebuilt the live way; the catalyst (8-K items), smart money and the
# risk level cannot (no local history) and are left out, said so in the report. "Giannis v2" is the score from the
# proven parts only, defined before this lab first ran (pre-registered 2026-12-04): the mean of the day's percentiles
# of the rule score, long_quality, avoid (reversed) and the Piotroski share, with at least three of the four known.
GIANNIS_CASH = ("CashAndCashEquivalentsAtCarryingValue",
                "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash", "CashAndCashEquivalents")
GIANNIS_CAPEX = ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
                 "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities")
GIANNIS_OCF = ("NetCashProvidedByUsedInOperatingActivities",
               "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
               "CashFlowsFromUsedInOperatingActivities")
MIN_PIOTROSKI_KNOWN = giannis_v2.MIN_PIOTROSKI_KNOWN
V2_PARTS = giannis_v2.PARTS
GIANNIS_SIGNS = {"giannis_base": 1, "giannis_liquidity": 1, "giannis_price_penalty": -1, "giannis_stale_penalty": -1,
                 "giannis_partial": 1, "piotroski_share": 1, "giannis_v2": 1}
PARTIAL_TIERS = ((None, 4.5, "Avoid (< 4.5)"), (4.5, 6.0, "Speculative (4.5-6)"), (6.0, 7.5, "Selective (6-7.5)"),
                 (7.5, None, "Core (>= 7.5)"))


# Petros (owner 2026-12-04, after Giannis): his fundamental-only verdict is Giannis's score minus penalties, and only
# candidate / manual_review (score >= 6.25, not High risk, common stock) pass the readiness gate to the traders. The
# gate is rebuilt on the partial score; his valuation (deterministic_valuation, base scenario) on the SEC facts.
PETROS_GATE = 6.25
PETROS_SIGNS = {"petros_dcf_upside": 1}


def dcf_upside(fcf: float | None, cash: float | None, debt: float | None, market_cap: float | None) -> float | None:
    """Petros's base DCF (5% growth, 11% discount, 2.5% terminal) as upside over the market cap. Unknown cash, debt or
    market cap is unknown (the live valuation reads them as 0 - noted in RULES_REVIEW section 19); a non-positive FCF
    is not assessed, as live."""
    import deterministic_valuation

    if fcf is None or fcf <= 0 or cash is None or debt is None or not market_cap or market_cap <= 0:
        return None
    equity = deterministic_valuation.dcf_value(fcf, 0.05, 0.11, 0.025) + cash - debt
    return equity / market_cap - 1.0


def liquidity_points(cash: float | None, debt: float | None, ocf: float | None, fcf: float | None) -> float | None:
    """The live liquidity points (0-4): net cash 1.5, FCF 1, OCF 1, cash 0.5. As live, an unknown input gives no
    points; with nothing known at all the points are unknown."""
    if cash is None and debt is None and ocf is None and fcf is None:
        return None
    points = 0.0
    if cash is not None and debt is not None and cash - debt > 0:
        points += 1.5
    points += 1.0 if fcf is not None and fcf > 0 else 0.0
    points += 1.0 if ocf is not None and ocf > 0 else 0.0
    points += 0.5 if cash is not None and cash > 0 else 0.0
    return min(points, 4.0)


def price_penalty(price: float | None) -> float | None:
    if price is None:
        return None
    return 1.4 if price < 1.0 else 0.5 if price < 2.0 else 0.0


def stale_penalty(days_since_report: int | None, form: str | None) -> float | None:
    """The live 1.2 for a periodic report older than its form allows (``periodic_filing.freshness_limit``)."""
    import periodic_filing

    if days_since_report is None:
        return None
    return 1.2 if days_since_report > periodic_filing.freshness_limit(form) else 0.0


def _counts_by_filing(raw: dict[str, Any]) -> list[tuple[str, float]]:
    """(filed, shares) of every filing's cover page, oldest first; the largest count of a filing, as ``_shares``."""
    by_filing: dict[str, float] = {}
    for concept in SHARES:
        for rows in (((raw.get("facts") or {}).get("dei") or {}).get(concept) or {}).get("units", {}).values():
            for fact in rows or []:
                filed = str(fact.get("filed") or "")[:10]
                if isinstance(fact.get("val"), (int, float)) and fact["val"] > 0 and filed:
                    by_filing[filed] = max(by_filing.get(filed, 0.0), float(fact["val"]))
    return sorted(by_filing.items())


def split_factor(raw: dict[str, Any], day: date) -> float:
    """How much the share count was multiplied by splits filed after ``day``: the product of the jumps between
    consecutive cover-page share counts that exceed a split's ratio (review 2026-12-04). Comparing the day's count with
    today's in one step would read years of dilution as a split - exactly the penny stocks that dilute and then
    reverse-split - so the steps are taken one filing at a time; gradual dilution never crosses the ratio."""
    ordered = _counts_by_filing(raw)
    before = [value for filed, value in ordered if filed <= day.isoformat()]
    if not before:
        return 1.0
    factor, previous = 1.0, before[-1]
    for filed, value in ordered:
        if filed <= day.isoformat():
            continue
        ratio = value / previous
        if not 1 / SPLIT_RATIO < ratio < SPLIT_RATIO:
            factor *= ratio
        previous = value
    return factor


MIN_ADJUSTED_VOLUME = 200  # shares in a FINRA window; after many reverse splits the store rounds volumes to nothing
MAX_WINDOW_DAYS = 20  # FINRA settles twice a month; a longer gap is a missing report
SAME_SPLIT = 1.25  # ratios closer than this are the same split basis (feeds differ by a few percent)
MAX_SHRINK = 10.0  # no company retires nine tenths of its shares: a count this far above today's is a filing mistake

Split = tuple[str, str, float]  # window start (exclusive), window end, factor


def _same_split(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and 1 / SAME_SPLIT < a / b < SAME_SPLIT


def volume_splits(finra_rows: list[list[Any]], volumes: dict[date, float]) -> list[Split]:
    """(start, end, split factor) per FINRA report that measures it: the store's adjusted volume over the volume as
    traded, which is what turns an adjusted close into the traded one. Unlike the share counts it does not mistake
    issued shares for a split (review 2026-12-08). Left out: an adjusted volume rounded away, a ratio that agrees with
    neither neighbour, and the window a split fell in (FINRA flags it and restates the whole window's volume)."""
    fsi = finra_short_interest
    days = sorted(volumes)
    reports = [(date.fromisoformat(str(r[fsi.SETTLEMENT])[:10]), fsi._number(r[fsi.ADV]), bool(r[fsi.SPLIT]))
               for r in fsi.same_issuer(finra_rows)]
    measured: list[tuple[str, str, float | None, bool]] = []
    for (start, _, _), (end, traded, flagged) in zip(reports, reports[1:]):
        if not days or start < days[0] or (end - start).days > MAX_WINDOW_DAYS:
            continue
        window = [volumes[d] for d in days[bisect_right(days, start):bisect_right(days, end)]]
        known = window and traded and sum(window) >= MIN_ADJUSTED_VOLUME
        ratio = sum(window) / len(window) / traded if known else None
        measured.append((start.isoformat(), end.isoformat(), 1.0 if _same_split(ratio, 1.0) else ratio, flagged))
    ratios = [None] + [ratio for _, _, ratio, _ in measured] + [None]
    return [(start, end, ratio) for k, (start, end, ratio, flagged) in enumerate(measured)
            if ratio is not None and not flagged
            and (_same_split(ratio, ratios[k]) or _same_split(ratio, ratios[k + 2]))]


def split_on(splits: list[Split], day: str) -> float | None:
    """The factor on ``day``: its own window's, else the one the nearest windows on both sides agree on (unknown when
    they differ: the split fell in between). Before the first or after the last window, the nearest one."""
    before = after = None
    for start, end, factor in splits:
        if start < day <= end:
            return factor
        if end < day:
            before = factor
        elif after is None:
            after = factor
    if before is None or after is None:
        return after if before is None else before
    return after if _same_split(before, after) else None


def _measured_split(raw: dict[str, Any], splits: list[Split], day: str, since: str) -> float | None:
    """``split_on``; a day before the FINRA history (it starts at a rename, or with the price store) takes the first
    window's factor only when no share count jumps by a split's ratio from the one filed on ``since`` (the newest by
    that day) to the first one filed after the history starts."""
    if not splits:
        return None
    first = splits[0][0]
    if day <= first:
        counts = _counts_by_filing(raw)
        stretch = [value for filed, value in counts if since <= filed <= first]
        stretch += [value for filed, value in counts if filed > max(first, since)][:1]
        if any(not 1 / SPLIT_RATIO < b / a < SPLIT_RATIO for a, b in zip(stretch, stretch[1:])):
            return None
    return split_on(splits, day)


def day_splits(raw: dict[str, Any], day: date, point: tuple[str, str, float] | None, splits: list[Split] | None,
               latest: tuple[str, str, float] | None) -> tuple[float | None, float | None]:
    """(the factor of the day's price, the factor of the share count's own date). ``splits`` None: no FINRA reports for
    the ticker, the share counts stand in. Unknown: nothing measured, or a count impossibly above today's (filed in
    thousands, or a split nobody measured) - today's count only rejects a value, it never replaces one."""
    if splits is None:
        on_day = on_count = split_factor(raw, day)
    else:
        since = point[0] if point else day.isoformat()
        on_day = _measured_split(raw, splits, day.isoformat(), since)
        on_count = _measured_split(raw, splits, point[1][:10] or point[0], since) if point else None
    if point and latest and on_count:
        # only a yardstick for the rejection: an unmeasured newest window is taken on the store's own basis (1.0)
        today = latest[2] * ((split_on(splits, latest[1][:10] or latest[0]) or 1.0) if splits else 1.0)
        if point[2] * on_count > MAX_SHRINK * today:
            on_count = None
    return on_day, on_count


def real_price(close: float, factor: float) -> float:
    """The day's traded price: the store's closes are split-adjusted, so the splits filed later are undone."""
    return close * factor


def giannis_inputs(raw: dict[str, Any], day: date) -> dict[str, float | None]:
    """Cash, debt, operating and free cash flow (TTM) with only the facts filed by ``day``; older than a period
    allows is unknown, never zero."""
    import sec_fundamental_ratios as sfr

    def fresh(end: date | None) -> bool:
        return end is not None and (day - end).days <= sfr.MAX_PERIOD_AGE_DAYS

    cash = sfr.instant(sfr._facts(raw, GIANNIS_CASH, day))
    debt = sfr.instant(sfr._facts(raw, sfr.CONCEPTS["debt"], day))
    ocf = sfr.flow(sfr._facts(raw, GIANNIS_OCF, day))
    capex = sfr.flow(sfr._facts(raw, GIANNIS_CAPEX, day))
    out: dict[str, float | None] = {
        "cash": cash["val"] if cash and fresh(cash["end"]) else None,
        "debt": debt["val"] if debt and fresh(debt["end"]) else None,
        "ocf": ocf["ttm"] if ocf and ocf.get("ttm") is not None and fresh(ocf["end"]) else None,
        "fcf": None}
    if out["ocf"] is not None and capex and capex.get("ttm") is not None and sfr._near(capex["end"], ocf["end"]):
        out["fcf"] = out["ocf"] - capex["ttm"]
    return out


def _filed_by(raw: dict[str, Any], day: date, concepts: set[str]) -> dict[str, Any]:
    """The company's facts for ``concepts`` as they stood on ``day`` (filed by then)."""
    limit = day.isoformat()
    facts: dict[str, Any] = {}
    for taxonomy in ("us-gaap", "ifrs-full"):
        table = ((raw.get("facts") or {}).get(taxonomy) or {})
        kept = {}
        for concept in concepts & set(table):
            units = {unit: [row for row in rows or [] if str(row.get("filed") or "")[:10] <= limit]
                     for unit, rows in (table[concept].get("units") or {}).items()}
            kept[concept] = {"units": units}
        facts[taxonomy] = kept
    return {"facts": facts}


def piotroski_share(raw: dict[str, Any], day: date, min_known: int = MIN_PIOTROSKI_KNOWN,
                    cache: dict[str, float | None] | None = None) -> float | None:
    """Signals passed / signals known of Piotroski's F-score, from the annual reports filed by ``day``."""
    import quality_factors

    concepts = {name for names in quality_factors.CONCEPTS.values() for name in names}
    annual = [str(row.get("filed") or "")[:10]
              for taxonomy in ("us-gaap", "ifrs-full")
              for concept in ("Assets", "NetIncomeLoss", "ProfitLoss")
              for rows in ((((raw.get("facts") or {}).get(taxonomy) or {}).get(concept) or {}).get("units") or {}).values()
              for row in rows or [] if row.get("form") in quality_factors.FORMS]
    latest = max((f for f in annual if f and f <= day.isoformat()), default=None)
    if latest is None:
        return None
    key = f"{latest}|{min_known}"
    if cache is not None and key in cache:
        result = cache[key]
    else:
        score = (quality_factors.compute(_filed_by(raw, day, concepts), today=day) or {}).get("piotroski") or {}
        known, passed = score.get("known"), score.get("passed")
        result = passed / known if known is not None and known >= min_known and passed is not None else None
        if cache is not None:
            cache[key] = result
    if result is not None and (day - date.fromisoformat(latest)).days > quality_factors.MAX_AGE_DAYS:
        return None
    return result


def giannis_pieces(raw: dict[str, Any], day: date, price: float | None, days_since_report: int | None,
                   report_form: str | None, cache: dict[str, float | None] | None = None) -> dict[str, Any]:
    """The rebuildable pieces of the live score for one company on one day (the rule base is added later).
    ``price`` is the day's traded price, not the store's split-adjusted close (``day_splits``)."""
    inputs = giannis_inputs(raw, day)
    cash, debt, ocf, fcf = (inputs[k] for k in ("cash", "debt", "ocf", "fcf"))
    return {"giannis_liquidity_raw": liquidity_points(cash, debt, ocf, fcf),
            "giannis_price_penalty_raw": price_penalty(price),
            "giannis_stale_penalty_raw": stale_penalty(days_since_report, report_form),
            "piotroski_share": piotroski_share(raw, day, cache=cache),
            "liquidity_net_cash": None if cash is None or debt is None else cash - debt > 0,
            "liquidity_fcf": None if fcf is None else fcf > 0, "liquidity_ocf": None if ocf is None else ocf > 0,
            "liquidity_cash": None if cash is None else cash > 0, "real_price": price,
            "fcf_ttm": fcf, "cash_raw": cash, "debt_raw": debt, "ocf_ttm": ocf}


def add_giannis(rows: list[dict[str, Any]]) -> None:
    """After ``analyse`` (the rule score): base points and the partial score, the live formulas."""
    for row in rows:
        f = row.setdefault("factors", {})
        score = row.get("score")
        base = None if score is None else min(max(score / 25.0, 0.0), 4.0)
        f["giannis_base"] = base
        f["giannis_liquidity"] = f.get("giannis_liquidity_raw")
        f["giannis_price_penalty"] = f.get("giannis_price_penalty_raw")
        f["giannis_stale_penalty"] = f.get("giannis_stale_penalty_raw")
        parts = (base, f.get("giannis_liquidity_raw"), f.get("giannis_price_penalty_raw"),
                 f.get("giannis_stale_penalty_raw"))
        f["giannis_partial"] = None if None in parts else round(
            min(max(parts[0] + parts[1] - parts[2] - parts[3], 0.0), 10.0), 3)
        f["rules_score"] = score
        f["petros_gate"] = None if f["giannis_partial"] is None else f["giannis_partial"] >= PETROS_GATE


v2_scores = giannis_v2.v2_scores  # the same function the live shadow calls on a night's rows


def add_v2(rows: list[dict[str, Any]]) -> None:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[row["date"]].append(row)
    for day_rows in by_date.values():
        items = [{**(r.get("factors") or {}), "rules_score": r.get("score")} for r in day_rows]
        for row, value in zip(day_rows, v2_scores(items)):
            row.setdefault("factors", {})["giannis_v2"] = value


def write_v2_table(rows: list[dict[str, Any]], path: Path) -> None:
    """Every known Giannis v2 by company and month start (trader_v2_lab.py joins the traders' signals to it)."""
    lines = ["ticker,date,v2"] + [f"{r['ticker']},{r['date']},{v}" for r in rows
                                  if (v := (r.get("factors") or {}).get("giannis_v2")) is not None]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(("\n".join(lines) + "\n").encode("utf-8")))


def _quintiles(rows: list[dict[str, Any]], names: Any) -> None:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[row["date"]].append(row)
    for day_rows in by_date.values():
        for name in names:
            ranks = fundamental_factors.percentiles([(r.get("factors") or {}).get(name) for r in day_rows])
            for row, rank in zip(day_rows, ranks):
                row.setdefault("quintile", {})[name] = None if rank is None else min(5, int(rank * 5) + 1)


def _price_below(row: dict[str, Any], level: float) -> bool | None:
    price = (row.get("factors") or {}).get("real_price")
    return None if price is None else price < level  # unknown price: in neither group


# Babis (owner 2026-12-04, after Petros): he keeps the shortlist by membership (enter at a stage-1 rule score of 70,
# stay until below 55, docs/SHORTLIST_MEMBERSHIP.md) and sets the risk level that bars Core and Petros's gate
# (monitor_core.evaluate_risk_level: debt/equity > 150, current ratio < 1, OCF < 0, FCF < 0, price < $1; three or more
# flags High, one or two Medium). Both are rebuilt here; as live, an unknown input raises no flag.
BABIS_FLAGS = ("high_debt_to_equity", "weak_current_ratio", "negative_ocf", "negative_fcf", "sub_1usd_price")
BABIS_ENTRY, BABIS_EXIT = 70.0, 55.0


def babis_checks(dte: float | None, current_ratio: float | None, ocf: float | None, fcf: float | None,
                 price: float | None) -> dict[str, bool | None]:
    """Each flag of the live rule: True, False, or None when its input is unknown."""
    return {"high_debt_to_equity": None if dte is None else dte > 150,
            "weak_current_ratio": None if current_ratio is None else current_ratio < 1.0,
            "negative_ocf": None if ocf is None else ocf < 0, "negative_fcf": None if fcf is None else fcf < 0,
            "sub_1usd_price": None if price is None else price < 1.0}


def babis_risk(dte: float | None, current_ratio: float | None, ocf: float | None, fcf: float | None,
               price: float | None) -> tuple[str | None, list[str], int]:
    """(level, flags, inputs known): the live rule; None when no input is known at all."""
    checks = babis_checks(dte, current_ratio, ocf, fcf, price)
    known = sum(v is not None for v in checks.values())
    flags = [name for name in BABIS_FLAGS if checks[name]]
    if not known:
        return None, [], 0
    return ("High" if len(flags) >= 3 else "Medium" if flags else "Low"), flags, known


def analyse_babis(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def level(r):
        return (r.get("factors") or {}).get("babis_risk_level")

    def score(r):
        return r.get("score")

    def flag(name, value):
        return lambda r: (r.get("factors") or {}).get(f"babis_flag_{name}") is value

    levels = (("Low", "Low"), ("Medium", "Medium"), ("High", "High"))
    return {
        "risk_levels": {str(h): [{"bucket": label, "n": len(v), "mean_excess_pct": round(_mean(v) * 100, 2) if v else None}
                                 for label, wanted in levels
                                 for v in [[r["excess"][h] for r in rows if level(r) == wanted
                                            and r["excess"].get(h) is not None]]] for h in HORIZONS},
        "low_vs_high": {str(h): spread(rows, lambda r: level(r) == "Low", lambda r: level(r) == "High", h)
                        for h in HORIZONS},
        "low_vs_medium": {str(h): spread(rows, lambda r: level(r) == "Low", lambda r: level(r) == "Medium", h)
                          for h in HORIZONS},
        "flags": {name: {str(h): spread(rows, flag(name, False), flag(name, True), h) for h in HORIZONS}
                  for name in BABIS_FLAGS},
        "membership": {
            "member_vs_band": {str(h): spread(rows, lambda r: (score(r) or -1) >= BABIS_ENTRY,
                                              lambda r: score(r) is not None and 40 <= score(r) < BABIS_ENTRY, h)
                               for h in HORIZONS},
            "member_vs_below_40": {str(h): spread(rows, lambda r: (score(r) or -1) >= BABIS_ENTRY,
                                                  lambda r: score(r) is not None and score(r) < 40, h)
                                   for h in HORIZONS},
            "band_vs_below_55": {str(h): spread(rows, lambda r: score(r) is not None and BABIS_EXIT <= score(r) < BABIS_ENTRY,
                                                lambda r: score(r) is not None and score(r) < BABIS_EXIT, h)
                                 for h in HORIZONS}},
    }


def render_babis(payload: dict[str, Any]) -> str:
    b = payload["babis"]

    def cell(s):
        return "—" if s.get("spread_pct") is None else \
            f"{s['spread_pct']:+.2f}% [{s['ci95_pct'][0]}, {s['ci95_pct'][1]}] {s['years_positive']}"

    lines = [f"# Ο Babis στα πέντε χρόνια: επίπεδο ρίσκου και μέλη της λίστας ({str(payload['generated_at'])[:10]})", "",
             f"{payload['companies']} εταιρείες, {payload['observations']} παρατηρήσεις αρχής μήνα, {payload['first_date']} "
             f"έως {payload['last_date']}. Μόνο ό,τι είχε κατατεθεί στην SEC ως εκείνη τη μέρα. Υπέρβαση = απόδοση μείον "
             "τη διάμεσο όλων των εταιρειών της ίδιας μέρας. Μόνο έρευνα: τίποτα δεν αλλάζει.", "",
             "Επίπεδο ρίσκου όπως το ζωντανό (monitor_core.evaluate_risk_level): χρέος/ίδια > 150, current ratio < 1, "
             "λειτουργική ροή < 0, ελεύθερη ροή < 0, τιμή < $1· 3+ σημάδια High, 1-2 Medium. Άγνωστο στοιχείο δεν δίνει "
             "σημάδι (όπως ζωντανά).", "", "## Επίπεδο ρίσκου, μέση υπέρβαση %", "",
             "| επίπεδο | " + " | ".join(f"{h} συν." for h in HORIZONS) + " |", "|---|" + "---|" * len(HORIZONS)]
    for k, bucket in enumerate(b["risk_levels"][str(HORIZONS[0])]):
        lines.append(f"| {bucket['bucket']} | " + " | ".join(
            "—" if (x := b["risk_levels"][str(h)][k])["mean_excess_pct"] is None else f"{x['mean_excess_pct']:+.2f} (n {x['n']})"
            for h in HORIZONS) + " |")
    m = str(MAIN_HORIZON)
    lines += ["", f"- Low έναντι High ({m} συν.): {cell(b['low_vs_high'][m])}",
              f"- Low έναντι Medium ({m} συν.): {cell(b['low_vs_medium'][m])}", "",
              f"## Κάθε σημάδι: χωρίς έναντι με ({m} συν.)", ""]
    lines += [f"- {name}: {cell(by_h[m])} (χωρίς {by_h[m].get('n_pass')}, με {by_h[m].get('n_fail')})"
              for name, by_h in b["flags"].items()]
    mem = b["membership"]
    lines += ["", f"## Η λίστα: είσοδος στο {BABIS_ENTRY:g}, έξοδος κάτω από {BABIS_EXIT:g} ({m} συν.)", "",
              f"- Μέλη (≥ {BABIS_ENTRY:g}) έναντι 40-{BABIS_ENTRY:g}: {cell(mem['member_vs_band'][m])}",
              f"- Μέλη έναντι < 40: {cell(mem['member_vs_below_40'][m])}",
              f"- Ζώνη παραμονής ({BABIS_EXIT:g}-{BABIS_ENTRY:g}) έναντι < {BABIS_EXIT:g}: {cell(mem['band_vs_below_55'][m])}",
              "", "Survivorship: μόνο οι σημερινές εταιρείες. Η ταξινόμηση (κλάδοι, τύποι) δεν κρίνεται εδώ."]
    return "\n".join(lines) + "\n"


# The sector agents (owner 2026-12-04, after Babis): their packets are filled for most of the shortlist but nothing
# downstream reads them. Their numeric KPIs are tested here, point in time, in the direction the literature gives
# (fixed before the first run): less stock-based pay per unit of revenue, a longer cash runway for a company burning
# cash, inventory growing no faster than sales (Thomas-Zhang), growing remaining performance obligations and premiums.
# Each also within its Babis subcategory (sector.subcategory of today's route; a ranked comparison of like with like).
ROUTES = ROOT / "output" / "all_listed_universe_routes_latest.json"
SECTOR_KPI_SIGNS = {"sbc_to_revenue": -1, "cash_runway_years": 1, "inventory_vs_sales": -1, "rpo_growth": 1,
                    "premium_growth": 1}
SBC = ("ShareBasedCompensation", "AllocatedShareBasedCompensationExpense")
INVENTORY = ("InventoryNet",)
RPO = ("RevenueRemainingPerformanceObligation",)
PREMIUMS = ("PremiumsEarnedNet",)
MIN_SUB_ROWS = 20


def sector_kpis(raw: dict[str, Any], day: date) -> dict[str, float | None]:
    """The five KPIs with only the facts filed by ``day``; a statement older than a period allows is unknown."""
    import sec_fundamental_ratios as sfr

    def fresh(end: date | None) -> bool:
        return end is not None and (day - end).days <= sfr.MAX_PERIOD_AGE_DAYS

    def flow(concepts):
        built = sfr.flow(sfr._facts(raw, concepts, day))
        return built if built and fresh(built["end"]) else None

    def yoy(concepts):
        facts = sfr._facts(raw, concepts, day)
        now = sfr.instant(facts)
        if not now or not fresh(now["end"]):
            return None, None
        before = fundamental_factors._instant_at(facts, sfr._years_back(now["end"]))
        return now, (now["val"] / before - 1.0 if before and before > 0 else None)

    out: dict[str, float | None] = {name: None for name in SECTOR_KPI_SIGNS}
    revenue = flow(sfr.CONCEPTS["revenue"])
    sbc = flow(SBC)
    if revenue and sbc and revenue["ttm"] and revenue["ttm"] > 0 and sfr._near(sbc["end"], revenue["end"]):
        out["sbc_to_revenue"] = sbc["ttm"] / revenue["ttm"]
    cash = sfr.instant(sfr._facts(raw, GIANNIS_CASH, day))
    ocf = flow(GIANNIS_OCF)
    # review 2026-12-04: the cash at the end of the same period as the burn - an older balance (both may be up to
    # 15 months "fresh") would overstate the runway of a company that has been burning since
    if cash and ocf and ocf["ttm"] is not None and ocf["ttm"] < 0 and fundamental_factors._near(cash["end"], ocf["end"]):
        out["cash_runway_years"] = cash["val"] / -ocf["ttm"]
    inventory, inventory_growth = yoy(INVENTORY)
    # the same year for both growths (review 2026-12-04)
    if inventory_growth is not None and revenue and revenue.get("growth") is not None             and fundamental_factors._near(inventory["end"], revenue["end"]):
        out["inventory_vs_sales"] = inventory_growth - revenue["growth"]
    out["rpo_growth"] = yoy(RPO)[1]
    premiums = flow(PREMIUMS)
    out["premium_growth"] = premiums.get("growth") if premiums else None
    return out


def _subcategory(row: dict[str, Any]) -> str | None:
    parts = str(row.get("node") or "").split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 and parts[0] else None


def add_sector_ranks(rows: list[dict[str, Any]]) -> None:
    """Per date and subcategory: each KPI's percentile among like companies (``<kpi>_in_sub``)."""
    groups: dict[tuple[str, str | None], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(row["date"], _subcategory(row))].append(row)
    for (_, subcategory), group in groups.items():
        for name in SECTOR_KPI_SIGNS:
            values = [(r.get("factors") or {}).get(name) for r in group]
            # review 2026-12-04: a rank among two or three companies is noise (0 and 1); fewer than MIN_SUB_ROWS
            # known values that day leaves the within-subcategory rank unknown
            enough = subcategory is not None and sum(v is not None for v in values) >= MIN_SUB_ROWS
            ranks = fundamental_factors.percentiles(values) if enough else [None] * len(group)
            for row, rank in zip(group, ranks):
                row.setdefault("factors", {})[f"{name}_in_sub"] = rank


def analyse_sector_kpis(rows: list[dict[str, Any]]) -> dict[str, Any]:
    signs = {**SECTOR_KPI_SIGNS, **{f"{k}_in_sub": s for k, s in SECTOR_KPI_SIGNS.items()}}
    _quintiles(rows, signs)
    factors = {}
    for name in signs:
        report = {str(h): factor_report(rows, name, h, signs) for h in HORIZONS}
        report["verdict"] = verdict(report)
        factors[name] = report
    by_sub: dict[str, dict[str, Any]] = {}
    for name in SECTOR_KPI_SIGNS:
        cells: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            if (row.get("factors") or {}).get(name) is not None and _subcategory(row):
                cells[_subcategory(row)].append(row)
        by_sub[name] = {sub_name: {"rows": len(members), **rank_ic(members, name, MAIN_HORIZON, SECTOR_KPI_SIGNS)}
                        for sub_name, members in sorted(cells.items()) if len(members) >= MIN_SUB_ROWS * 6}
    return {"factors": factors, "by_subcategory": by_sub}


def render_sector_kpis(payload: dict[str, Any]) -> str:
    s = payload["sector_kpis"]
    names = {"sbc_to_revenue": "πληρωμές με μετοχές / έσοδα (λιγότερο = καλύτερο)",
             "cash_runway_years": "χρόνια μετρητών όσων καίνε ταμείο (περισσότερα = καλύτερα)",
             "inventory_vs_sales": "αύξηση αποθεμάτων μείον αύξηση πωλήσεων (λιγότερο = καλύτερο)",
             "rpo_growth": "αύξηση ανεκτέλεστων συμβολαίων (RPO)", "premium_growth": "αύξηση ασφαλίστρων"}

    def cell(x):
        return "—" if x.get("spread_pct") is None else \
            f"{x['spread_pct']:+.2f}% [{x['ci95_pct'][0]}, {x['ci95_pct'][1]}] {x['years_positive']}"

    def ic_text(ic):
        return "—" if ic.get("ic") is None else f"{ic['ic']:+.3f} ({ic['t']})"

    lines = [f"# Τα KPIs των agents των κλάδων στα πέντε χρόνια ({str(payload['generated_at'])[:10]})", "",
             f"{payload['companies']} εταιρείες, {payload['observations']} παρατηρήσεις αρχής μήνα, {payload['first_date']} "
             f"έως {payload['last_date']}. Μόνο ό,τι είχε κατατεθεί στην SEC ως εκείνη τη μέρα. Υπέρβαση = απόδοση μείον "
             "τη διάμεσο όλων των εταιρειών της ίδιας μέρας. Κατεύθυνση από τη βιβλιογραφία, ορισμένη πριν το πρώτο τρέξιμο. "
             "«μέσα στην υποκατηγορία» = σειρά ανάμεσα σε όμοιες εταιρείες (σημερινή κατηγοριοποίηση του Babis). "
             "Μόνο έρευνα: τίποτα δεν αλλάζει.", "",
             f"## {MAIN_HORIZON} συνεδριάσεις", "",
             "| KPI | κάλυψη | rank IC (t) | καλύτερο − χειρότερο 20% | μεγάλες | απόφαση | μέσα στην υποκατηγορία: IC (t) | απόφαση |",
             "|---|---|---|---|---|---|---|---|"]
    for name in SECTOR_KPI_SIGNS:
        r, w = s["factors"][name], s["factors"][f"{name}_in_sub"]
        m, mw = r[str(MAIN_HORIZON)], w[str(MAIN_HORIZON)]
        lines.append(f"| {names[name]} | {m['coverage']:.0%} | {ic_text(m['rank_ic'])} | {cell(m['best_vs_worst'])} | "
                     f"{cell(m['large_caps'])} | **{r['verdict']}** | {ic_text(mw['rank_ic'])} | **{w['verdict']}** |")
    lines += ["", f"## Ανά υποκατηγορία (rank IC {MAIN_HORIZON} συν., t)", ""]
    for name, cells in s["by_subcategory"].items():
        shown = [f"{sub_name} {ic_text(c)}" for sub_name, c in cells.items() if c.get("ic") is not None]
        lines.append(f"- {names[name]}: " + ("; ".join(shown) if shown else "κανένα αρκετό δείγμα"))
    lines += ["", "Survivorship: μόνο οι σημερινές εταιρείες και η σημερινή κατηγοριοποίηση. Τα ποιοτικά πεδία των πακέτων "
                  "(μοντέλο, κίνδυνοι, catalysts) δεν μετριούνται με αποδόσεις."]
    return "\n".join(lines) + "\n"


def analyse_petros(rows: list[dict[str, Any]]) -> dict[str, Any]:
    _quintiles(rows, PETROS_SIGNS)
    dcf = {str(h): factor_report(rows, "petros_dcf_upside", h, PETROS_SIGNS) for h in HORIZONS}
    dcf["verdict"] = verdict(dcf)

    def gate(value):
        return lambda r: (r.get("factors") or {}).get("petros_gate") is value

    def assessed(value):
        def test(r):
            fcf = (r.get("factors") or {}).get("fcf_ttm")
            return fcf is not None and (fcf > 0) is value
        return test

    return {"dcf_upside": dcf,
            "gate_pass_vs_blocked": {str(h): spread(rows, gate(True), gate(False), h) for h in HORIZONS},
            "dcf_assessed_vs_not": {str(h): spread(rows, assessed(True), assessed(False), h) for h in HORIZONS}}


def analyse_giannis(rows: list[dict[str, Any]]) -> dict[str, Any]:
    _quintiles(rows, GIANNIS_SIGNS)
    pieces = {}
    for name in GIANNIS_SIGNS:
        report = {str(h): factor_report(rows, name, h, GIANNIS_SIGNS) for h in HORIZONS}
        report["verdict"] = verdict(report)
        pieces[name] = report

    def condition(key):
        return {str(h): spread(rows, lambda r: (r.get("factors") or {}).get(key) is True,
                               lambda r: (r.get("factors") or {}).get(key) is False, h) for h in HORIZONS}

    return {
        "pieces": pieces,
        "liquidity_conditions": {name: condition(f"liquidity_{name}") for name in ("net_cash", "fcf", "ocf", "cash")},
        "price": {"under_2": {str(h): spread(rows, lambda r: _price_below(r, 2.0) is True,
                                              lambda r: _price_below(r, 2.0) is False, h)
                              for h in HORIZONS}},
        "partial_tiers": {str(h): by_bucket(rows, lambda r: (r.get("factors") or {}).get("giannis_partial"),
                                            PARTIAL_TIERS, h) for h in HORIZONS},
        "v2_quintiles": {str(h): by_bucket(rows, lambda r: (r.get("quintile") or {}).get("giannis_v2"),
                                           ((1, 2, "1 (χειρότερο)"), (2, 3, "2"), (3, 4, "3"), (4, 5, "4"),
                                            (5, 6, "5 (καλύτερο)")), h) for h in HORIZONS},
        "petros": analyse_petros(rows),
        "not_rebuilt": ["catalyst (8-K items: no local history)", "smart money (institution ownership, short float)",
                        "risk level (Babis)", "flags and unknown-data penalties"],
    }


def render_giannis(payload: dict[str, Any]) -> str:
    g = payload["giannis"]
    names = {"giannis_base": "βάση κανόνων (0-4)", "giannis_liquidity": "ρευστότητα (0-4)",
             "giannis_price_penalty": "ποινή χαμηλής τιμής", "giannis_stale_penalty": "ποινή παλιάς αναφοράς",
             "giannis_partial": "μερικό σκορ (ό,τι ξαναχτίζεται)", "piotroski_share": "Piotroski (ποσοστό σημάτων)",
             "giannis_v2": "Giannis v2 (μόνο τα αποδεδειγμένα)"}

    def cell(s):
        return "—" if s.get("spread_pct") is None else \
            f"{s['spread_pct']:+.2f}% [{s['ci95_pct'][0]}, {s['ci95_pct'][1]}] {s['years_positive']}"

    lines = [f"# Το σκορ του Giannis κομμάτι-κομμάτι: εργαστήριο πέντε ετών ({str(payload['generated_at'])[:10]})", "",
             f"{payload['companies']} εταιρείες, {payload['observations']} παρατηρήσεις αρχής μήνα, {payload['first_date']} "
             f"έως {payload['last_date']}. Μόνο ό,τι είχε κατατεθεί στην SEC ως εκείνη τη μέρα. Υπέρβαση = απόδοση μείον "
             "τη διάμεσο όλων των εταιρειών της ίδιας μέρας. Μόνο έρευνα: τίποτα δεν αλλάζει σκορ, όρια ή εντολές.", "",
             "Δεν ξαναχτίζονται (χωρίς τοπικό ιστορικό): " + "; ".join(g["not_rebuilt"]) + ".", "",
             f"## Κάθε κομμάτι, {MAIN_HORIZON} συνεδριάσεις (θετικό = όπως το περιμένει ο Giannis)", "",
             "| κομμάτι | κάλυψη | rank IC (t) | καλύτερο − χειρότερο 20% | μεγάλες | micro | απόφαση |",
             "|---|---|---|---|---|---|---|"]
    for name, report in g["pieces"].items():
        r = report[str(MAIN_HORIZON)]
        ic = r["rank_ic"]
        ic_text = "—" if ic.get("ic") is None else f"{ic['ic']:+.3f} ({ic['t']})"
        lines.append(f"| {names.get(name, name)} | {r['coverage']:.0%} | {ic_text} | {cell(r['best_vs_worst'])} | "
                     f"{cell(r['large_caps'])} | {cell(r['micro_caps'])} | **{report['verdict']}** |")
    lines += ["", "## Rank IC ανά ορίζοντα (t)", "", "| κομμάτι | " + " | ".join(f"{h} συν." for h in HORIZONS) + " |",
              "|---|" + "---|" * len(HORIZONS)]
    for name, report in g["pieces"].items():
        lines.append(f"| {names.get(name, name)} | " + " | ".join(
            "—" if report[str(h)]["rank_ic"].get("ic") is None
            else f"{report[str(h)]['rank_ic']['ic']:+.3f} ({report[str(h)]['rank_ic']['t']})" for h in HORIZONS) + " |")
    lines += ["", f"## Οι όροι της ρευστότητας, ναι έναντι όχι ({MAIN_HORIZON} συνεδριάσεις)", ""]
    labels = {"net_cash": "καθαρά μετρητά > 0 (1.5)", "fcf": "ελεύθερη ταμειακή ροή > 0 (1)",
              "ocf": "λειτουργική ταμειακή ροή > 0 (1)", "cash": "μετρητά > 0 (0.5)"}
    for name, by_h in g["liquidity_conditions"].items():
        s = by_h[str(MAIN_HORIZON)]
        lines.append(f"- {labels[name]}: {cell(s)} (ναι {s.get('n_pass')}, όχι {s.get('n_fail')})")
    s = g["price"]["under_2"][str(MAIN_HORIZON)]
    lines.append(f"- τιμή κάτω από $2 έναντι πάνω: {cell(s)} (κάτω {s.get('n_pass')}, πάνω {s.get('n_fail')})")
    for title, key in (("Το μερικό σκορ στα όρια των κατηγοριών του Giannis", "partial_tiers"),
                       ("Giannis v2 ανά πεμπτημόριο", "v2_quintiles")):
        lines += ["", f"## {title}, μέση υπέρβαση %", "", "| ομάδα | " + " | ".join(f"{h} συν." for h in HORIZONS) + " |",
                  "|---|" + "---|" * len(HORIZONS)]
        for k, bucket in enumerate(g[key][str(HORIZONS[0])]):
            lines.append(f"| {bucket['bucket']} | " + " | ".join(
                "—" if (b := g[key][str(h)][k])["mean_excess_pct"] is None else f"{b['mean_excess_pct']:+.2f} (n {b['n']})"
                for h in HORIZONS) + " |")
    p = g.get("petros") or {}
    if p:
        r = p["dcf_upside"][str(MAIN_HORIZON)]
        ic = r["rank_ic"]
        lines += ["", f"## Petros, {MAIN_HORIZON} συνεδριάσεις", "",
                  f"- Η αποτίμησή του (DCF, βασικό σενάριο, ως περιθώριο πάνω από την κεφαλαιοποίηση): rank IC "
                  f"{'—' if ic.get('ic') is None else f'{ic['ic']:+.3f} ({ic['t']})'} · καλύτερο − χειρότερο 20% "
                  f"{cell(r['best_vs_worst'])} · μεγάλες {cell(r['large_caps'])} · κάλυψη {r['coverage']:.0%} · "
                  f"**{p['dcf_upside']['verdict']}**",
                  f"- Η πύλη του (μερικό σκορ ≥ {PETROS_GATE}) περνά έναντι μπλοκάρει: "
                  f"{cell(p['gate_pass_vs_blocked'][str(MAIN_HORIZON)])}",
                  f"- Με αποτίμηση (θετική FCF) έναντι χωρίς: {cell(p['dcf_assessed_vs_not'][str(MAIN_HORIZON)])}"]
    lines += ["", "Το μερικό σκορ λείπει το catalyst (±2), το smart money (-0.5 έως +1) και τις ποινές ρίσκου/άγνωστων: "
                  "τα απόλυτα όρια δεν είναι ίδια με τα ζωντανά, η σειρά όμως δείχνει αν οι κατηγορίες ταξινομούν.",
              "Survivorship: μόνο οι σημερινές εταιρείες· οι τιμές πριν από split διορθώνονται με τις μετοχές της ημέρας."]
    return "\n".join(lines) + "\n"


# --- Phase 3 check on the system's own trades: would the composites have kept us out of the losers? ------------
POSITIONS = ROOT / "data" / "paper_positions_closed.jsonl"


def _company_factors(task: tuple[str, str, list[str]]) -> tuple[str, dict[str, Any]]:
    ticker, facts_path, days = task
    try:
        raw = json.loads(gzip.decompress(Path(facts_path).read_bytes()))
    except (OSError, EOFError, ValueError):
        return ticker, {}
    return ticker, {d: fundamental_factors.compute(raw, date.fromisoformat(d))["values"] for d in days}


def positions_check(path: Path = POSITIONS, workers: int = 4) -> dict[str, Any]:
    """Closed paper positions grouped by the composites they had on the day they opened (read-only).

    Each position's factors are computed with the facts filed by its opening session and ranked against every company
    with stored facts on that same day, as a run would rank them. Descriptive only: a few hundred trades over a few
    weeks are not a test, they show whether the filter would have cut more losers than winners."""
    import periodic_filing

    try:
        positions = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return {"positions": 0, "reason": f"{path.name} not found"}
    positions = [p for p in positions if p.get("symbol") and p.get("opened_session") and
                 isinstance(p.get("exit_plpc"), (int, float)) and p.get("direction") in ("long", "short")]
    days = sorted({p["opened_session"] for p in positions})
    mapping = periodic_filing.ticker_to_cik(TICKERS)
    tasks = []
    for ticker, cik in mapping.items():
        facts = FACTS / f"CIK{int(cik):010d}.json.gz"
        if facts.exists():
            tasks.append((ticker, str(facts), days))
    by_day: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for ticker, per_day in pool.map(_company_factors, tasks, chunksize=32):
            for day, values in per_day.items():
                if any(v is not None for v in values.values()):
                    by_day[day][ticker] = values
    combos_by_day = {}
    for day, companies in by_day.items():
        tickers = list(companies)
        combos_by_day[day] = dict(zip(tickers, fundamental_factors.composites({"values": companies[t]} for t in tickers)))
    groups: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for p in positions:
        combo = combos_by_day.get(p["opened_session"], {}).get(str(p["symbol"]).upper()) or {}
        for name in ("long_quality", "avoid"):
            label = fundamental_factors.quintile_label(combo.get(name)) or "unknown"
            groups[(p["direction"], name, label)].append(float(p["exit_plpc"]) * 100.0)
    table = []
    for (direction, name, label), values in sorted(groups.items()):
        table.append({"direction": direction, "composite": name, "bucket": label, "n": len(values),
                      "mean_result_pct": round(_mean(values), 2),
                      "win_rate": round(sum(1 for v in values if v > 0) / len(values), 2)})
    return {"positions": len(positions), "first_session": days[0] if days else None,
            "last_session": days[-1] if days else None, "table": table}


def render_positions(check: dict[str, Any]) -> str:
    lines = ["# Θεμελιώδεις δείκτες και τα δικά μας paper trades", "",
             f"{check['positions']} κλεισμένες θέσεις, {check.get('first_session')} έως {check.get('last_session')}. "
             "Οι δείκτες όπως ήταν την ημέρα που άνοιξε η θέση, ταξινομημένοι απέναντι σε όλες τις εταιρείες εκείνης της "
             "μέρας. Μόνο περιγραφή: λίγες εβδομάδες δεν είναι δοκιμή. Τίποτα δεν αλλάζει σε traders ή εντολές.", "",
             "Τι ψάχνουμε: long σε «avoid top 20%» ή short σε «long_quality top 20%» να πήγαν χειρότερα από τα υπόλοιπα.", "",
             "| κατεύθυνση | δείκτης | ομάδα | θέσεις | μέσο αποτέλεσμα % | κερδοφόρες |", "|---|---|---|---|---|---|"]
    for row in check.get("table", []):
        lines.append(f"| {row['direction']} | {row['composite']} | {row['bucket']} | {row['n']} | "
                     f"{row['mean_result_pct']:+.2f} | {row['win_rate']:.0%} |")
    return "\n".join(lines) + "\n"


def render(payload: dict[str, Any]) -> str:
    a = payload["analysis"]
    lines = [f"# Fundamental rules lab ({payload['generated_at'][:10]})", "",
             f"{payload['companies']} companies, {payload['observations']} month-start observations, "
             f"{payload['first_date']} to {payload['last_date']}. Excess = forward return minus the same day's median "
             "of all companies. Research only.", "",
             f"## Pass against fail, {MAIN_HORIZON} sessions", "",
             "| rule | measured as | pass | fail | spread % | 95% | years better | beat-median diff (pts) | unknown |", "|---|---|---|---|---|---|---|---|---|"]
    for name, r in a["rules"].items():
        s = r["pass_vs_fail"][str(MAIN_HORIZON)]
        lines.append(f"| {r['rule']} | {r['measured_as']} | {s['n_pass']} | {s['n_fail']} | {s.get('spread_pct')} | "
                     f"{s.get('ci95_pct')} | {s.get('years_positive')} | {s.get('beat_median_diff_pts')} | {r['unknown_share']} |")
    lines += ["", "## Composite rule score (share of weights passed), mean excess %", "",
              "| score | " + " | ".join(f"{h} sessions" for h in HORIZONS) + " |", "|---|" + "---|" * len(HORIZONS)]
    for k, bucket in enumerate(a["score_buckets"][str(HORIZONS[0])]):
        lines.append(f"| {bucket['bucket']} | " + " | ".join(
            f"{a['score_buckets'][str(h)][k]['mean_excess_pct']} (n {a['score_buckets'][str(h)][k]['n']})" for h in HORIZONS) + " |")
    lines += ["", f"Score >= 70 against < 40, {MAIN_HORIZON} sessions: {a['score_high_vs_low_60']}", "",
              "## Trailing P/E (stands in for forward P/E), mean excess %", "",
              "| P/E | " + " | ".join(f"{h} sessions" for h in HORIZONS) + " |", "|---|" + "---|" * len(HORIZONS)]
    for k, bucket in enumerate(a["pe_buckets"][str(HORIZONS[0])]):
        lines.append(f"| {bucket['bucket']} | " + " | ".join(
            f"{a['pe_buckets'][str(h)][k]['mean_excess_pct']} (n {a['pe_buckets'][str(h)][k]['n']})" for h in HORIZONS) + " |")
    lines += ["", f"Negative P/E against P/E 0-35, {MAIN_HORIZON} sessions: {a['negative_pe_vs_0_35']}", "",
              "## Days since the last 10-Q/10-K (F3), mean excess %", "",
              "| days | " + " | ".join(f"{h} sessions" for h in HORIZONS) + " |", "|---|" + "---|" * len(HORIZONS)]
    for k, bucket in enumerate(a["days_since_report"][str(HORIZONS[0])]):
        lines.append(f"| {bucket['bucket']} | " + " | ".join(
            f"{a['days_since_report'][str(h)][k]['mean_excess_pct']} (n {a['days_since_report'][str(h)][k]['n']})"
            for h in HORIZONS) + " |")
    lines += ["", f"## Deciles of each metric, {MAIN_HORIZON} sessions (mean excess %)", ""]
    for name, r in a["rules"].items():
        lines.append(f"- {r['rule']}: " + "; ".join(f"{d['from']}..{d['to']}: {d['mean_excess_pct']}"
                                                    for d in r["deciles_60"]))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, help="only the first N companies (a quick look)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--paper-positions", action="store_true",
                        help="only the check of the closed paper positions against the fundamental composites")
    args = parser.parse_args(argv)
    if args.paper_positions:
        check = positions_check(POSITIONS, args.workers)
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "fundamental_factors_positions_latest.json").write_text(json.dumps(check, indent=2), encoding="utf-8")
        (OUT / "fundamental_factors_positions_latest.md").write_text(render_positions(check), encoding="utf-8")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        print(render_positions(check))
        return 0
    rules = json.loads(CONFIG.read_text(encoding="utf-8"))["fundamental_rules"]
    rows = collect(args.limit, args.workers)
    add_excess(rows)
    payload = {"schema": SCHEMA, "generated_at": datetime.now(timezone.utc).isoformat(),
               "companies": len({r["ticker"] for r in rows}), "observations": len(rows),
               "first_date": min((r["date"] for r in rows), default=None),
               "last_date": max((r["date"] for r in rows), default=None),
               "horizons": HORIZONS, "analysis": analyse(rows, rules)}
    payload["factors"] = analyse_factors(rows)  # after analyse(): it uses the rules score of each row
    add_giannis(rows)  # owner 2026-12-04: Giannis's score piece by piece, and v2 (after the composites)
    add_v2(rows)
    write_v2_table(rows, OUT / "giannis_v2_monthly.csv.gz")  # owner 2026-12-04: the traders' signals x v2
    payload["giannis"] = analyse_giannis(rows)
    payload["babis"] = analyse_babis(rows)  # owner 2026-12-04: Babis's risk level and membership band
    nodes = {}  # owner 2026-12-04: the sector agents' KPIs, also within today's subcategory
    try:
        nodes = {str(r.get("ticker") or "").upper(): r.get("node_id")
                 for r in json.loads(ROUTES.read_text(encoding="utf-8")).get("routes") or [] if isinstance(r, dict)}
    except (OSError, ValueError):
        pass
    for r in rows:
        r["node"] = nodes.get(str(r["ticker"]).upper())
    add_sector_ranks(rows)
    payload["sector_kpis"] = analyse_sector_kpis(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "fundamental_rules_latest.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    (OUT / "fundamental_rules_latest.md").write_text(render(payload), encoding="utf-8")
    (OUT / "fundamental_factors_latest.md").write_text(render_factors(payload), encoding="utf-8")
    (OUT / "giannis_components_latest.md").write_text(render_giannis(payload), encoding="utf-8")
    (OUT / "babis_components_latest.md").write_text(render_babis(payload), encoding="utf-8")
    (OUT / "sector_kpis_latest.md").write_text(render_sector_kpis(payload), encoding="utf-8")
    print(render(payload))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # the Greek report on a cp1253 console
    print(render_factors(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
