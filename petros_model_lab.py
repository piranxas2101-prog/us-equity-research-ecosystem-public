"""Would a model like Petros's fundamental-only one have worked over five years? Research only, read-only inputs.

Owner's yes 2026-12-29; the test, its limits and its pass mark were written before the results in docs/RULES_REVIEW.md
section 54. The observations are ``fundamental_lab``'s month starts (facts filed by the day, unknown stays unknown);
the model and the target are the live ones; every month is scored by a model fitted only on months whose label had
ended before it. Nothing reads the output: no score, verdict, limit or order.

    petros_model_lab.py [--data-root <main folder>] [--limit N]   # output/strategy_lab/petros_model_lab_latest.json/.md
"""
from __future__ import annotations

import argparse
from bisect import bisect_left
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timezone
import json
from pathlib import Path
import random
import sys
from typing import Any, Callable, Iterator

from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

import fundamental_factors
import fundamental_lab as fl
import periodic_filing
import sec_fundamental_ratios as sfr

SCHEMA = "ecosystem.petros_model_lab.v1"
MIN_RULE_SCORE = 55.0  # the shortlist's stay level
TARGET_RETURN = 0.02
MIN_TRAIN_MONTHS = 12
MIN_MONTH_ROWS = 100
SHORT_MEMORY_MONTHS = 3
MIN_AUC = 0.53
MIN_YEAR_MONTHS = 6
YEARS_SHARE = 2 / 3
# the live flags of petros_features except the price one, which Petros may not see
FLAGS = ("high_debt_to_equity", "weak_current_ratio", "negative_ocf", "negative_fcf")
TIERS = ((None, 4.5), (4.5, 6.0), (6.0, 7.5), (7.5, None))
LEVELS = ("Low", "Medium", "High")


def concept_reader() -> Callable[[dict[str, Any], str, date], list[dict[str, Any]]]:
    """``sfr._concept_facts`` with each company's facts parsed once instead of once per month: same rows, same order."""
    parsed: dict[str, list[tuple[Any, str, dict[str, Any]]]] = {}
    owner: list[Any] = [None]

    def read(raw: dict[str, Any], concept: str, as_of: date) -> list[dict[str, Any]]:
        if owner[0] is not raw:
            owner[0] = raw
            parsed.clear()
        if concept not in parsed:
            rows = parsed[concept] = []
            for taxonomy in ("us-gaap", "ifrs-full"):
                units = (((raw.get("facts") or {}).get(taxonomy) or {}).get(concept) or {}).get("units", {})
                for unit, facts in units.items():
                    if len(str(unit)) != 3:
                        continue
                    for fact in facts or []:
                        end, filed = sfr._day(fact.get("end")), sfr._day(fact.get("filed"))
                        if fact.get("form") not in sfr.FORMS or end is None or filed is None \
                                or not isinstance(fact.get("val"), (int, float)):
                            continue
                        rows.append(((fact.get("start"), fact.get("end"), unit), str(fact.get("filed")),
                                     {"start": sfr._day(fact.get("start")), "end": end, "val": float(fact["val"]),
                                      "unit": unit, "filed": filed}))
        found: dict[Any, tuple[str, dict[str, Any]]] = {}
        for key, filed_text, fact in parsed[concept]:
            if fact["filed"] <= as_of and fact["end"] <= as_of and (key not in found or filed_text > found[key][0]):
                found[key] = (filed_text, fact)
        return [fact for _, fact in found.values()]

    return read


@contextmanager
def only_what_is_used() -> Iterator[None]:
    """``fundamental_lab`` without the parts this test never reads (its factors, sector KPIs, Piotroski, group tables),
    so the observations it does read come from the lab's own formulas in a fraction of the time."""
    swaps = [(sfr, "_concept_facts", concept_reader()),
             (fl.fundamental_factors, "compute", lambda raw, day: {"values": {}, "partial": []}),
             (fl, "sector_kpis", lambda raw, day: {}), (fl, "piotroski_share", lambda *a, **k: None),
             (fl, "spread", lambda *a, **k: {}), (fl, "deciles", lambda *a, **k: []),
             (fl, "by_bucket", lambda *a, **k: [])]
    before = [(module, name, getattr(module, name)) for module, name, _ in swaps]
    try:
        for module, name, value in swaps:
            setattr(module, name, value)
        yield
    finally:
        for module, name, value in before:
            setattr(module, name, value)


def company_rows(task: tuple[Any, ...]) -> list[dict[str, Any]]:
    with only_what_is_used():
        return fl.company_rows(task)


def collect(root: Path, limit: int | None, workers: int) -> list[dict[str, Any]]:
    mapping = periodic_filing.ticker_to_cik(root / "cache" / "sec_company_tickers_exchange.json")
    finra = fl.finra_short_interest.load(root / "cache" / "finra_short" / "short_interest.json.gz")
    prices = root / "data" / "price_history"
    starts = [d.isoformat() for d in fl.month_starts(fl.load_prices(prices / "SPY.csv.gz")[0])]
    tasks = []
    for price in sorted(prices.glob("*.csv.gz")):
        ticker = price.name[:-len(".csv.gz")]
        cik = mapping.get(ticker.upper())
        facts = root / "cache" / "sec_companyfacts" / f"CIK{int(cik):010d}.json.gz" if cik else None
        if facts is not None and facts.exists():
            tasks.append((ticker, str(facts), str(price), starts, None, None, finra.rows(ticker) or None))
    rows: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for part in pool.map(company_rows, tasks[:limit], chunksize=8):
            rows.extend(part)
    return rows


def features(row: dict[str, Any]) -> list[float]:
    """The live features that have a history; every value that can be missing carries its own known flag."""
    f = row["factors"]
    score = f.get("giannis_partial")
    out = [0.0 if score is None else float(score), float(score is not None)]
    out += [float(score is not None and (low is None or score >= low) and (high is None or score < high))
            for low, high in TIERS]
    out += [float(f.get("babis_risk_level") == level) for level in LEVELS]
    flags = [f.get(f"babis_flag_{name}") for name in FLAGS]
    out.append(float(sum(1 for value in flags if value)))
    for value in flags:
        out += [float(value is True), float(value is not None)]
    return out


def months_of(rows: list[dict[str, Any]], horizon: int, relative: bool = False) -> list[dict[str, Any]]:
    """Per month start: features, labels and the two single-value scores, for the companies of the shortlist's level."""
    by_date: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        score = row.get("score")
        if score is not None and score >= MIN_RULE_SCORE and row["forward"].get(horizon) is not None:
            by_date.setdefault(row["date"], []).append(row)
    out = []
    for day in sorted(by_date):
        group = by_date[day]
        if len(group) < MIN_MONTH_ROWS:
            continue
        returns = [r["forward"][horizon] for r in group]
        level = sorted(returns)[len(returns) // 2] if relative else TARGET_RETURN
        labels = [int(v > level) if relative else int(v >= level) for v in returns]
        out.append({"date": day, "x": [features(r) for r in group], "y": labels,
                    "partial": [r["factors"].get("giannis_partial") for r in group],
                    "liquidity": [r["factors"].get("babis_flag_weak_current_ratio") for r in group]})
    return out


def known_auc(labels: list[int], values: list[Any]) -> float | None:
    """AUC over the companies whose value is known; None when it cannot be measured."""
    pairs = [(y, float(v)) for y, v in zip(labels, values) if v is not None]
    if len(pairs) < MIN_MONTH_ROWS or len({y for y, _ in pairs}) < 2:
        return None
    return float(roc_auc_score([y for y, _ in pairs], [v for _, v in pairs]))


def matured_before(months: list[dict[str, Any]], day: str, end_of: Callable[[str], str | None]) -> list[dict[str, Any]]:
    return [m for m in months if (end := end_of(m["date"])) is not None and end < day]


def walk_forward(months: list[dict[str, Any]], end_of: Callable[[str], str | None], memory: int | None = None,
                 first: int = MIN_TRAIN_MONTHS) -> list[dict[str, Any]]:
    """Each month scored by a model of the matured months before it (the last ``memory`` of them when given)."""
    out = []
    for month in months:
        past = matured_before(months, month["date"], end_of)
        if len(past) < first:
            continue
        if memory:
            past = past[-memory:]
        y = [v for m in past for v in m["y"]]
        if len(set(y)) < 2 or len(set(month["y"])) < 2:
            continue
        scaler = StandardScaler()
        model = LogisticRegression(class_weight="balanced", max_iter=1000, random_state=42)
        model.fit(scaler.fit_transform([x for m in past for x in m["x"]]), y)
        scores = model.predict_proba(scaler.transform(month["x"]))[:, 1]
        partial_known = [v is not None for v in month["partial"]]
        out.append({"date": month["date"], "n": len(month["y"]), "train_months": len(past),
                    "auc": float(roc_auc_score(month["y"], scores)),
                    # the same companies for both sides of the comparison
                    "auc_on_known": known_auc(month["y"], [s if k else None for s, k in zip(scores, partial_known)]),
                    "partial_auc": known_auc(month["y"], month["partial"])})
    return out


def summary(values: list[float]) -> dict[str, Any]:
    if len(values) < 6:
        return {"months": len(values), "mean": None}
    mean, low, high, _ = fl._block_interval(values)
    return {"months": len(values), "mean": round(mean, 4), "ci95": [round(low, 4), round(high, 4)],
            "months_below_half": sum(1 for v in values if v < 0.5)}


def judge(tested: list[dict[str, Any]]) -> dict[str, Any]:
    """The pre-registered verdict (RULES_REVIEW section 54)."""
    main = summary([m["auc"] for m in tested])
    pairs = [(m["auc_on_known"], m["partial_auc"]) for m in tested
             if m["auc_on_known"] is not None and m["partial_auc"] is not None]
    gain = summary([a - b for a, b in pairs])
    gain.pop("months_below_half", None)
    years: dict[str, list[float]] = {}
    for m in tested:
        years.setdefault(m["date"][:4], []).append(m["auc"])
    counted = {y: round(sum(v) / len(v), 4) for y, v in sorted(years.items()) if len(v) >= MIN_YEAR_MONTHS}
    checks = {"mean_auc": main["mean"] is not None and main["mean"] >= MIN_AUC,
              "interval_above_half": main["mean"] is not None and main["ci95"][0] > 0.5,
              "years": bool(counted) and sum(v > 0.5 for v in counted.values()) >= YEARS_SHARE * len(counted),
              "better_than_partial_score": gain["mean"] is not None and gain["ci95"][0] > 0}
    return {"auc": main, "partial_score_auc": summary([b for _, b in pairs]), "gain_over_partial_score": gain,
            "by_year": counted, "checks": checks, "verdict": "passed" if all(checks.values()) else "failed"}


def rank_correlation(a: list[float], b: list[float]) -> float | None:
    x, y = fundamental_factors.percentiles(a), fundamental_factors.percentiles(b)
    mx, my = sum(x) / len(x), sum(y) / len(y)
    scale = (sum((v - mx) ** 2 for v in x) * sum((v - my) ** 2 for v in y)) ** 0.5
    return sum((u - mx) * (v - my) for u, v in zip(x, y)) / scale if scale else None


def market_link(months: list[dict[str, Any]], spy_return: Callable[[str], float | None], seed: int = 11) -> dict[str, Any]:
    """Second question: does the low-liquidity flag's AUC move with SPY over the same sessions?"""
    pairs = [(auc, move) for m in months
             if (auc := known_auc(m["y"], m["liquidity"])) is not None and (move := spy_return(m["date"])) is not None]
    if len(pairs) < 12:
        return {"months": len(pairs), "rank_correlation": None, "verdict": "not_shown"}
    centre = rank_correlation([p[0] for p in pairs], [p[1] for p in pairs])
    rng, draws = random.Random(seed), []
    for _ in range(fl.BOOTSTRAP):
        sample: list[tuple[float, float]] = []
        while len(sample) < len(pairs):
            start = rng.randrange(len(pairs))
            sample += pairs[start:start + fl.BLOCK_MONTHS]
        value = rank_correlation([p[0] for p in sample[:len(pairs)]], [p[1] for p in sample[:len(pairs)]])
        if value is not None:
            draws.append(value)
    draws.sort()
    low, high = draws[int(0.025 * len(draws))], draws[int(0.975 * len(draws))]
    up, down = [a for a, m in pairs if m > 0], [a for a, m in pairs if m <= 0]
    return {"months": len(pairs), "rank_correlation": None if centre is None else round(centre, 3),
            "ci95": [round(low, 3), round(high, 3)], "flag_auc": summary([p[0] for p in pairs]),
            "flag_auc_spy_up": round(sum(up) / len(up), 4) if up else None, "months_spy_up": len(up),
            "flag_auc_spy_down": round(sum(down) / len(down), 4) if down else None, "months_spy_down": len(down),
            "verdict": "supported" if low > 0 or high < 0 else "not_shown"}


def reversals(tested: list[dict[str, Any]]) -> dict[str, Any]:
    """How often three good months in a row (mean AUC >= 0.55) are followed by three below 0.50."""
    v = [m["auc"] for m in tested]
    good = [k for k in range(len(v) - 5) if sum(v[k:k + 3]) / 3 >= 0.55]
    turned = [k for k in good if sum(v[k + 3:k + 6]) / 3 < 0.5]
    return {"good_quarters": len(good), "followed_by_below_half": len(turned)}


def analyse(rows: list[dict[str, Any]], calendar: list[date], spy: list[float]) -> dict[str, Any]:
    days = [d.isoformat() for d in calendar]

    def shifted(day: str, horizon: int) -> int | None:
        k = bisect_left(days, day)
        return k + horizon if k < len(days) and days[k] == day and k + horizon < len(days) else None

    def end_of(horizon: int) -> Callable[[str], str | None]:
        return lambda day: None if (k := shifted(day, horizon)) is None else days[k]

    def spy_return(day: str) -> float | None:
        k = shifted(day, 20)
        return None if k is None else spy[k] / spy[k - 20] - 1.0

    main = months_of(rows, 20)
    tested = walk_forward(main, end_of(20))
    short = walk_forward(main, end_of(20), memory=SHORT_MEMORY_MONTHS)
    return {"primary": judge(tested), "months": tested, "market": market_link(main, spy_return),
            "descriptive": {
                "above_month_median_20": summary([m["auc"] for m in walk_forward(months_of(rows, 20, True), end_of(20))]),
                "return_target_60": summary([m["auc"] for m in walk_forward(months_of(rows, 60), end_of(60))]),
                "short_memory_20": summary([m["auc"] for m in short]),
                "reversals_expanding": reversals(tested), "reversals_short_memory": reversals(short)}}


def render(payload: dict[str, Any]) -> str:
    a = payload["analysis"]
    p, m, d = a["primary"], a["market"], a["descriptive"]

    def cell(s: dict[str, Any]) -> str:
        return f"{s['mean']} {s['ci95']}, {s['months']} μήνες" if s.get("mean") is not None else f"λίγοι μήνες ({s['months']})"

    lines = ["# Μοντέλο θεμελιωδών του Petros: δοκιμή πέντε ετών", "",
             f"{payload['companies']} εταιρείες, {payload['observations']} παρατηρήσεις, {payload['first_date']} έως "
             f"{payload['last_date']}. Κριτήριο γραμμένο πριν από τα αποτελέσματα: RULES_REVIEW, ενότητα 54.", "",
             f"**Αποτέλεσμα: {'ΠΕΡΑΣΕ' if p['verdict'] == 'passed' else 'ΔΕΝ ΠΕΡΑΣΕ'}**", "",
             f"- AUC μέσα στον μήνα: {cell(p['auc'])} (χρειάζεται {MIN_AUC})",
             f"- Μόνο το μερικό σκορ του Giannis: {cell(p['partial_score_auc'])}",
             f"- Κέρδος του μοντέλου: {cell(p['gain_over_partial_score'])}",
             f"- Ανά έτος: {p['by_year']}", f"- Έλεγχοι: {p['checks']}", "",
             "## Η αγορά και η αδύναμη ρευστότητα", "",
             f"- Συσχέτιση με τον SPY: {m.get('rank_correlation')} {m.get('ci95')}, {m['months']} μήνες: {m['verdict']}",
             f"- AUC της σημαίας με άνοδο του SPY {m.get('flag_auc_spy_up')} ({m.get('months_spy_up')} μήνες), "
             f"με πτώση {m.get('flag_auc_spy_down')} ({m.get('months_spy_down')})", "",
             "## Μόνο περιγραφικά", "",
             f"- Στόχος πάνω από τη διάμεσο του μήνα: {cell(d['above_month_median_20'])}",
             f"- 60 συνεδριάσεις: {cell(d['return_target_60'])}",
             f"- Μνήμη τριών μηνών: {cell(d['short_memory_20'])}",
             f"- Τρεις καλοί μήνες και μετά τρεις κάτω από 0,50: {d['reversals_expanding']}, "
             f"με μνήμη τριών μηνών {d['reversals_short_memory']}", "",
             "Δεν καλύπτει καταλύτες, short interest, αγορές στελεχών, θεσμικούς. Μόνο εταιρείες που υπάρχουν σήμερα."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-root", type=Path, default=fl.ROOT, help="folder with data/ and cache/ (read only)")
    parser.add_argument("--out", type=Path, default=None, help="default: <data-root>/output/strategy_lab")
    parser.add_argument("--limit", type=int, help="only the first N companies (a quick look)")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    root = args.data_root
    rows = collect(root, args.limit, args.workers)
    fl.add_excess(rows)
    with only_what_is_used():  # analyse() only for each row's rule score, the live rules and weights
        fl.analyse(rows, json.loads(fl.CONFIG.read_text(encoding="utf-8"))["fundamental_rules"])
    fl.add_giannis(rows)
    calendar, spy = fl.load_prices(root / "data" / "price_history" / "SPY.csv.gz")
    payload = {"schema": SCHEMA, "generated_at": datetime.now(timezone.utc).isoformat(),
               "companies": len({r["ticker"] for r in rows}), "observations": len(rows),
               "first_date": min((r["date"] for r in rows), default=None),
               "last_date": max((r["date"] for r in rows), default=None), "analysis": analyse(rows, calendar, spy)}
    out = args.out or root / "output" / "strategy_lab"
    out.mkdir(parents=True, exist_ok=True)
    (out / "petros_model_lab_latest.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    text = render(payload)
    (out / "petros_model_lab_latest.md").write_text(text, encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
