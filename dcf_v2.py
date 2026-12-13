"""A second DCF for Petros, measured over five years against today's. Research only: nothing live reads it.

Owner 2026-12-14 («καντα», proposal 5 of docs/agent_reviews/2026-12-12/petros.md; RULES_REVIEW section 39). Today's
``deterministic_valuation`` discounts every company at 11% and values one trailing year of free cash flow, so it is the
same multiple (about 13.4x) for everybody. Its WACC is not computed live: the run's rows carry no beta and no risk-free
rate.

What changes, all fixed before the first run:

* **discount** - the company's WACC, held within ``WACC_BOUNDS``: cost of equity = ``RISK_FREE`` + beta x ``ERP``; beta
  = Dimson on the 250 sessions up to the day (``tier_beta_check.beta``, at least 120); debt at ``RISK_FREE`` +
  ``DEBT_SPREAD`` after ``TAX``; weights from the market cap and the gross debt. The risk-free rate is a policy
  constant, not an observation: no dated history of it is stored here, and as one number for every company it barely
  moves their order on a day.
* **cash flow** - the mean of the trailing year and the one or two fiscal years before it (never overlapping); with no
  earlier year it is unknown, not today's one-year figure;
* **shares** - the market cap x diluted / basic weighted shares of the newest period that reports both; not reported
  stays marked (``diluted_known``) and the basic count is used;
* **timing** - cash flows at mid-year, the terminal value with them (4.5 years).

Growth (5%, five years) and terminal growth (2.5%) are today's, so the comparison is of the four changes only. Unknown
cash, debt, beta, market cap or a cash flow not in US dollars gives no value.

**The test (pre-registered 2026-12-14, before the first run).** The month starts of ``fundamental_lab`` (facts filed by
the day, forward return minus the day's median company), on the companies BOTH valuations cover. The new DCF passes
when at ``MAIN_HORIZON`` sessions its rank IC exceeds today's with the 95% month-block interval of the difference above
0, and it passes the lab's own gate (``fundamental_lab.verdict``: right sign at 20 and 60, t >= 2, not carried by
micro caps). Only then is a nightly shadow built. ``wacc_only`` (today's DCF with only the discount changed) is
descriptive. Survivorship: today's companies only.

    dcf_v2.py [--root <repo>] [--limit N] [--workers N]   # output/strategy_lab/dcf_v2_latest.json/.md
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timezone
import gzip
import json
from pathlib import Path
import statistics
from typing import Any

import deterministic_valuation
import fundamental_factors
import fundamental_lab as lab
import sec_fundamental_ratios as sfr
import tier_beta_check

ROOT = Path(__file__).resolve().parent
RISK_FREE = 0.0425
ERP = 0.05
DEBT_SPREAD = 0.02
TAX = 0.21
WACC_BOUNDS = (0.07, 0.15)
GROWTH, TERMINAL = 0.05, 0.025
MAX_DILUTION = 3.0  # diluted above three times basic is a unit error in the filing, not dilution
DILUTED = "WeightedAverageNumberOfDilutedSharesOutstanding"
BASIC = "WeightedAverageNumberOfSharesOutstandingBasic"
TODAY, NEW, WACC_ONLY = "petros_dcf_upside", "dcf_v2_upside", "dcf_wacc_only_upside"
SIGNS = {TODAY: 1, NEW: 1, WACC_ONLY: 1}
PASSED = "v2 ordered better"
VERDICT_GR = {PASSED: "η νέα DCF ταξινομεί καλύτερα από τη σημερινή", "no clear gain": "καμία σαφής βελτίωση",
              "insufficient": "δεν φτάνει το δείγμα"}


def wacc(beta: float | None, market_cap: float | None, debt: float | None) -> float | None:
    if beta is None or debt is None or debt < 0 or not market_cap or market_cap <= 0:
        return None
    capital = market_cap + debt
    raw = market_cap / capital * (RISK_FREE + beta * ERP) + debt / capital * (RISK_FREE + DEBT_SPREAD) * (1 - TAX)
    return min(max(raw, WACC_BOUNDS[0]), WACC_BOUNDS[1])


def normalised_fcf(raw: dict[str, Any], day: date) -> float | None:
    """Mean of the trailing year's free cash flow and of the one or two fiscal years that ended before it began."""
    ocf_facts = sfr._facts(raw, lab.GIANNIS_OCF, day)
    capex_facts = sfr._facts(raw, lab.GIANNIS_CAPEX, day)
    ocf, capex = sfr.flow(ocf_facts), sfr.flow(capex_facts)
    if not ocf or not capex or not sfr._near(ocf["end"], capex["end"]) or \
            ocf["unit"] != "USD" or capex["unit"] != "USD" or (day - ocf["end"]).days > sfr.MAX_PERIOD_AGE_DAYS:
        return None

    def annual(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [f for f in facts if f["start"] and 340 <= (f["end"] - f["start"]).days <= 380 and f["unit"] == "USD"]

    began = sfr._years_back(ocf["end"])
    years: dict[date, float] = {}
    for flow in annual(ocf_facts):
        gap = (began - flow["end"]).days
        spent = next((c for c in annual(capex_facts) if sfr._near(c["end"], flow["end"])), None)
        if -6 <= gap <= 3 * 365 and spent is not None:
            years[flow["end"]] = flow["val"] - spent["val"]
    earlier = [years[end] for end in sorted(years, reverse=True)[:2]]
    return statistics.fmean([ocf["ttm"] - capex["ttm"], *earlier]) if earlier else None


def dilution(raw: dict[str, Any], day: date) -> float | None:
    """Diluted over basic weighted shares of the newest period filed by ``day`` with both; None when not reported."""
    def periods(concept: str) -> dict[tuple[str, str], tuple[str, float]]:
        found: dict[tuple[str, str], tuple[str, float]] = {}
        units = (((raw.get("facts") or {}).get("us-gaap") or {}).get(concept) or {}).get("units") or {}
        for fact in units.get("shares") or []:
            filed, value = str(fact.get("filed") or "")[:10], fact.get("val")
            if fact.get("form") not in sfr.FORMS or not filed or filed > day.isoformat() or not fact.get("end") or \
                    not isinstance(value, (int, float)) or value <= 0:
                continue
            key = (str(fact["end"])[:10], str(fact.get("start") or ""))
            if key not in found or filed > found[key][0]:
                found[key] = (filed, float(value))
        return found

    diluted, basic = periods(DILUTED), periods(BASIC)
    both = sorted(set(diluted) & set(basic))
    if not both or (day - date.fromisoformat(both[-1][0])).days > sfr.MAX_PERIOD_AGE_DAYS:
        return None
    ratio = diluted[both[-1]][1] / basic[both[-1]][1]
    return max(ratio, 1.0) if ratio <= MAX_DILUTION else None


def upside(*, fcf: float | None, cash: float | None, debt: float | None, market_cap: float | None,
           discount: float | None, diluted: float | None = None, mid_year: bool = True) -> float | None:
    if fcf is None or fcf <= 0 or cash is None or debt is None or discount is None or not market_cap or market_cap <= 0:
        return None
    enterprise = deterministic_valuation.dcf_value(fcf, GROWTH, discount, TERMINAL)
    if mid_year:
        enterprise *= (1 + discount) ** 0.5  # every flow, and the terminal value with them, half a year sooner
    return (enterprise + cash - debt) / (market_cap * (diluted or 1.0)) - 1.0


def company_rows(task: tuple[Any, ...]) -> list[dict[str, Any]]:
    ticker, facts_path, price_path, starts, finra, spy_days, spy = task
    rows = lab.company_rows((ticker, facts_path, price_path, starts, None, None, finra))
    if not rows:
        return []
    raw = json.loads(gzip.decompress(Path(facts_path).read_bytes()))
    closes = dict(zip(*lab.load_prices(Path(price_path))))
    index = {d: k for k, d in enumerate(spy_days)}
    out = []
    for row in rows:
        day, f = date.fromisoformat(row["date"]), row["factors"]
        cash, debt, cap = f.get("cash_raw"), f.get("debt_raw"), row["market_cap"]
        at = index.get(day)
        rate = wacc(None if at is None else tier_beta_check.beta(closes, spy_days, spy, at), cap, debt)
        ratio = dilution(raw, day)
        out.append({"ticker": ticker, "date": row["date"], "forward": row["forward"], "market_cap": cap,
                    "factors": {TODAY: f.get(TODAY),
                                NEW: upside(fcf=normalised_fcf(raw, day), cash=cash, debt=debt, market_cap=cap,
                                            discount=rate, diluted=ratio),
                                WACC_ONLY: upside(fcf=f.get("fcf_ttm"), cash=cash, debt=debt, market_cap=cap,
                                                  discount=rate, mid_year=False)},
                    "wacc": rate, "diluted_known": ratio is not None})
    return out


def tasks(root: Path, limit: int | None = None) -> list[tuple[Any, ...]]:
    import finra_short_interest
    import periodic_filing

    prices, facts = root / "data" / "price_history", root / "cache" / "sec_companyfacts"
    mapping = periodic_filing.ticker_to_cik(root / "cache" / "sec_company_tickers_exchange.json")
    finra = finra_short_interest.load(root / finra_short_interest.STORE.relative_to(finra_short_interest.ROOT))
    spy_days, spy = lab.load_prices(prices / "SPY.csv.gz")
    starts = [d.isoformat() for d in lab.month_starts(spy_days)]
    out = []
    for price in sorted(prices.glob("*.csv.gz")):
        ticker = price.name[:-len(".csv.gz")]
        cik = mapping.get(ticker.upper())
        path = facts / f"CIK{int(cik):010d}.json.gz" if cik else None
        if path is not None and path.exists():
            out.append((ticker, str(path), str(price), starts, finra.rows(ticker) or None, spy_days, spy))
    return out[:limit] if limit else out


def ic_difference(rows: list[dict[str, Any]], horizon: int, new: str = NEW) -> dict[str, Any]:
    """Per date, on the companies both valuations cover: the new rank IC minus today's, with a month-block interval."""
    by_date: dict[str, list[tuple[float, float, float]]] = {}
    for row in rows:
        a, b, excess = row["factors"].get(new), row["factors"].get(TODAY), row["excess"].get(horizon)
        if a is not None and b is not None and excess is not None:
            by_date.setdefault(row["date"], []).append((a, b, excess))
    pairs = []
    for day in sorted(by_date):
        if len(by_date[day]) < 30:
            continue
        ranks = [fundamental_factors.percentiles(list(column)) for column in zip(*by_date[day])]
        try:
            pairs.append((statistics.correlation(ranks[0], ranks[2]), statistics.correlation(ranks[1], ranks[2])))
        except statistics.StatisticsError:  # a constant column says nothing about the order
            continue
    if len(pairs) < 6:
        return {"dates": len(pairs), "new_ic": None, "today_ic": None, "difference": None, "ci95": None}
    mean, low, high, t = lab._block_interval([a - b for a, b in pairs])
    return {"dates": len(pairs), "new_ic": round(statistics.fmean(p[0] for p in pairs), 4),
            "today_ic": round(statistics.fmean(p[1] for p in pairs), 4),
            "difference": round(mean, 4), "ci95": [round(low, 4), round(high, 4)], "t": round(t, 2)}


def analyse(rows: list[dict[str, Any]]) -> dict[str, Any]:
    lab.add_excess(rows)
    common = [r for r in rows if r["factors"][NEW] is not None and r["factors"][TODAY] is not None]
    lab._quintiles(common, SIGNS)
    reports: dict[str, Any] = {}
    for name in SIGNS:
        reports[name] = {str(h): lab.factor_report(common, name, h, SIGNS) for h in lab.HORIZONS}
        reports[name]["verdict"] = lab.verdict(reports[name])
    paired = {str(h): ic_difference(rows, h) for h in lab.HORIZONS}
    main = paired[str(lab.MAIN_HORIZON)]
    if main["difference"] is None:
        verdict = "insufficient"
    else:
        verdict = PASSED if main["ci95"][0] > 0 and reports[NEW]["verdict"].startswith("passes") else "no clear gain"
    rates = sorted(r["wacc"] for r in common)
    return {"observations": len(rows), "common": len(common),
            "coverage": {n: round(sum(r["factors"][n] is not None for r in rows) / len(rows), 3) if rows else None
                         for n in SIGNS},
            "diluted_known": round(sum(r["diluted_known"] for r in common) / len(common), 3) if common else None,
            "wacc": {"p5": round(rates[len(rates) // 20], 4), "median": round(statistics.median(rates), 4),
                     "p95": round(rates[len(rates) * 19 // 20], 4),
                     "at_bounds": round(sum(r in WACC_BOUNDS for r in rates) / len(rates), 3)} if rates else None,
            "paired": paired, "wacc_only_paired": {str(h): ic_difference(rows, h, WACC_ONLY) for h in lab.HORIZONS},
            "reports": reports, "verdict": verdict}


def render(payload: dict[str, Any]) -> str:
    def v(x: Any, form: str = "+.3f") -> str:
        return "άγνωστο" if x is None else format(x, form) if form else str(x)

    a = payload["analysis"]
    cover = a["coverage"]
    lines = [f"# Η νέα DCF του Petros απέναντι στη σημερινή ({payload['generated_at'][:10]})", "",
             f"Συμπέρασμα: **{VERDICT_GR[a['verdict']]}**. Μόνο έρευνα, τίποτα ζωντανό δεν τη διαβάζει.", "",
             f"{payload['companies']} εταιρείες, {a['observations']} παρατηρήσεις αρχής μήνα, {payload['first_date']} έως "
             f"{payload['last_date']}. Σύγκριση στις {a['common']} όπου υπάρχουν και οι δύο αποτιμήσεις.", "",
             "| συνεδρίες | IC νέας | IC σημερινής | διαφορά [95%] | μόνο WACC: διαφορά [95%] |", "|---|---:|---:|---|---|"]
    for h, p in a["paired"].items():
        w = a["wacc_only_paired"][h]
        lines.append(f"| {h} | {v(p['new_ic'])} | {v(p['today_ic'])} | {v(p['difference'])} {v(p['ci95'], '')} | "
                     f"{v(w['difference'])} {v(w['ci95'], '')} |")
    lines += ["", f"- Κάλυψη: νέα {v(cover[NEW], '.0%')}, σημερινή {v(cover[TODAY], '.0%')}.",
              f"- Το κριτήριο του lab για τη νέα: {a['reports'][NEW]['verdict']}. Για τη σημερινή, στα ίδια ονόματα: "
              f"{a['reports'][TODAY]['verdict']}."]
    if a["wacc"]:
        lines.append(f"- WACC: διάμεσος {a['wacc']['median']:.1%}, 5%–95%: {a['wacc']['p5']:.1%}–{a['wacc']['p95']:.1%}, "
                     f"πάνω στα όρια {a['wacc']['at_bounds']:.0%}. Diluted γνωστό: {v(a['diluted_known'], '.0%')}.")
    lines += ["", f"Επιτόκιο χωρίς κίνδυνο {RISK_FREE:.2%} σταθερό (παραδοχή, όχι παρατήρηση). Survivorship: μόνο οι "
                  "σημερινές εταιρείες. Κριτήριο ορισμένο πριν το πρώτο τρέξιμο."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--limit", type=int, help="only the first N companies: coverage only, writes nothing")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args(argv)
    rows: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for part in pool.map(company_rows, tasks(args.root, args.limit), chunksize=8):
            rows.extend(part)
    analysis = analyse(rows)
    if args.limit:
        print(json.dumps({k: analysis[k] for k in ("observations", "common", "coverage", "wacc", "diluted_known")}))
        return 0
    payload = {"schema": "ecosystem.petros_dcf_v2_lab.v1", "generated_at": datetime.now(timezone.utc).isoformat(),
               "companies": len({r["ticker"] for r in rows}), "first_date": min((r["date"] for r in rows), default=None),
               "last_date": max((r["date"] for r in rows), default=None), "analysis": analysis,
               "active_decisions_changed": False}
    out = args.root / "output" / "strategy_lab"
    out.mkdir(parents=True, exist_ok=True)
    (out / "dcf_v2_latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "dcf_v2_latest.md").write_text(render(payload), encoding="utf-8")
    print(json.dumps({"verdict": analysis["verdict"], "paired": analysis["paired"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
