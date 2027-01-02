"""Judge of the insider-buying confirmatory test: do micro caps an opportunistic insider bought do better? Research only.

The rules were written and committed before any result (owner 2026-12-29):
``docs/superpowers/specs/2026-12-29-insider-buying-confirmatory-test-design.md``. This file only carries them out; nothing
here reaches a score, a limit or an order. The monthly company lists, the prices and the sizes are the FINRA test's.

    insider_confirm_test.py freeze       # the company list of every month that has started (Jarvis, every pass)
    insider_confirm_test.py status       # months matured and frozen; never a return
    insider_confirm_test.py calibrate    # the spent months must give the rules' table again (~3 min)
    insider_confirm_test.py judge        # once, after the last month has matured; written once, then only read
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import statistics
import sys
from typing import Any, Callable, Iterable

import finra_confirm_test as fct
import finra_short_interest as fsi
import fundamental_lab as fl
import insider_transactions as it

ROOT = Path(__file__).resolve().parent
RULES = "docs/superpowers/specs/2026-12-29-insider-buying-confirmatory-test-design.md"
OUT = Path("output") / "strategy_lab" / "insider_confirm"
SCHEMA = "ecosystem.insider_confirm.v1"
CODE = ("insider_confirm_test.py", "insider_transactions.py", *fct.CODE)
MONTHS = fct._months("2027-01", 24)
CRITICAL_T = 1.895  # one-sided 5%, 7 degrees of freedom
HORIZON, SIDE_HORIZON, BLOCK = fct.HORIZON, fct.SIDE_HORIZON, fct.BLOCK
MIN_EFFECT_PCT = 3.0
MIN_BOUGHT, MIN_KNOWN, MAX_NO_OUTCOME = 20, 0.95, 0.05
# the rules' own table on the spent months: (value, tolerance)
EXPECTED = {"all": (3.03, 0.4), "micro": (5.63, 0.6), "large": (0.70, 0.4)}

Row = dict[str, Any]


def _micro(row: Row) -> bool:
    return row["market_cap"] is not None and row["market_cap"] < fl.LARGE_CAP


def _large(row: Row) -> bool:
    return row["market_cap"] is not None and row["market_cap"] >= fl.LARGE_CAP


POPULATIONS: dict[str, Callable[[Row], bool]] = {"all": lambda row: True, "micro": _micro, "large": _large}


# ---------------------------------------------------------------- the rows


def one_class_per_company(rows: list[Row]) -> list[Row]:
    """The shortest symbol of each company on each day, then the first alphabetically."""
    chosen: dict[tuple[str, str], Row] = {}
    for row in sorted(rows, key=lambda r: (r["date"], r["cik"], len(r["ticker"]), r["ticker"])):
        chosen.setdefault((row["date"], row["cik"]), row)
    return list(chosen.values())


def add_insiders(rows: list[Row], source: Any) -> None:
    """The buyers known on the evening before the month-start; None where the filings read do not cover that day."""
    for row in rows:
        known = source.factors(row["cik"], date.fromisoformat(row["date"]) - timedelta(days=1))
        row["opp_buyers"], row["buyers"] = known["insider_opp_buyers_90d"], known["insider_buyers_90d"]


def prepared(rows: list[Row], members: dict[str, dict[str, str]], source: Any) -> list[Row]:
    ciks = {month: {fsi.key(t): str(int(cik)) for t, cik in found.items()} for month, found in members.items()}
    for row in rows:
        row["cik"] = ciks[row["date"][:7]][fsi.key(row["ticker"])]
    rows = one_class_per_company(rows)
    fl.add_excess(rows)  # again: the day's median and clipping without the second share classes
    add_insiders(rows, source)
    return rows


# ---------------------------------------------------------------- the months and the verdict


def groups(rows: list[Row], keep: Callable[[Row], bool] = _micro, field: str = "opp_buyers") -> dict[str, dict[str, Any]]:
    """Per month the companies with a buyer and the rest, chosen without reading any outcome."""
    out: dict[str, dict[str, Any]] = defaultdict(lambda: {"bought": [], "rest": [], "companies": 0, "size_unknown": 0})
    for row in rows:
        month = out[row["date"][:7]]
        month["size_unknown"] += row["market_cap"] is None
        if keep(row):
            month["companies"] += 1
            if row[field] is not None:
                month["bought" if row[field] > 0 else "rest"].append(row)
    return dict(sorted(out.items()))


def monthly(rows: list[Row]) -> list[dict[str, Any]]:
    return [{"month": month, "bought": len(g["bought"]), "rest": len(g["rest"]), "micro": g["companies"],
             "size_unknown": g["size_unknown"],
             "no_outcome_bought": sum(r["excess"].get(HORIZON) is None for r in g["bought"]),
             "diff_pct": fct._gap(g["bought"], g["rest"]),
             "median_diff_pct": fct._gap(g["bought"], g["rest"], middle=statistics.median)}
            for month, g in groups(rows).items()]


def shortfalls(months: list[dict[str, Any]], has_stopped: bool) -> list[str]:
    """Why the data cannot carry a verdict (rules: decided before the result is looked at)."""
    reasons = []
    if [m["month"] for m in months] != list(MONTHS):
        reasons.append(f"{len(months)} months have data, not the {len(MONTHS)} registered ones")
    for m in months:
        if m["bought"] < MIN_BOUGHT:
            reasons.append(f"{m['month']}: {m['bought']} companies with a buyer, fewer than {MIN_BOUGHT}")
        if not m["micro"] or (m["bought"] + m["rest"]) / m["micro"] < MIN_KNOWN:
            reasons.append(f"{m['month']}: insiders known for {m['bought'] + m['rest']} of {m['micro']} micro caps")
    bought, missing = sum(m["bought"] for m in months), sum(m["no_outcome_bought"] for m in months)
    if bought and missing / bought > MAX_NO_OUTCOME:
        reasons.append(f"{missing} of {bought} observations with a buyer have no outcome")
    if not has_stopped:
        reasons.append("the data hold no company that stopped trading")
    return reasons


def verdict(months: list[dict[str, Any]], *, has_stopped: bool = True) -> dict[str, Any]:
    reasons = shortfalls(months, has_stopped)
    if reasons:
        return {"verdict": "insufficient", "reasons": reasons}
    diffs = [m["diff_pct"] for m in months]
    blocks = [statistics.fmean(diffs[i:i + BLOCK]) for i in range(0, len(diffs), BLOCK)]
    mean, error = statistics.fmean(diffs), statistics.stdev(blocks) / len(blocks) ** 0.5
    t = mean / error if error else float("inf") if mean > 0 else 0.0
    half = len(diffs) // 2
    halves = [statistics.fmean(diffs[:half]), statistics.fmean(diffs[half:])]
    median = statistics.fmean(m["median_diff_pct"] for m in months)
    conditions = {"effect": mean >= MIN_EFFECT_PCT, "t": t >= CRITICAL_T, "median": median > 0, "halves": min(halves) > 0}
    return {"verdict": "passed" if all(conditions.values()) else "failed", "conditions": conditions,
            "mean_diff_pct": round(mean, 3), "t": round(t, 3) if error else None, "critical_t": CRITICAL_T,
            "blocks": len(blocks), "median_diff_pct": round(median, 3), "halves_pct": [round(h, 3) for h in halves]}


def average_gap(rows: list[Row], keep: Callable[[Row], bool] = _micro, *, field: str = "opp_buyers",
                horizon: int = HORIZON) -> float | None:
    gaps = [fct._gap(g["bought"], g["rest"], horizon) for g in groups(rows, keep, field).values()]
    known = [gap for gap in gaps if gap is not None]
    return round(statistics.fmean(known), 3) if known else None


def side_reports(rows: list[Row], candidates: dict[str, set[str]]) -> dict[str, Any]:
    """Written next to the verdict; none of it decides anything."""
    bought = {m: {fsi.key(r["ticker"]) for r in g["bought"]} for m, g in groups(rows).items()}
    return {
        "diff_20_sessions_pct": average_gap(rows, horizon=SIDE_HORIZON),
        "all_companies_pct": average_gap(rows, POPULATIONS["all"]),
        "from_300m_pct": average_gap(rows, _large),
        "micro_price_1_or_more_pct": average_gap(rows, lambda r: _micro(r) and r["price"] is not None and r["price"] >= 1),
        "micro_fell_last_20_sessions_pct": average_gap(rows, lambda r: _micro(r) and r["move20"] is not None and r["move20"] < 0),
        "any_insider_buyer_pct": average_gap(rows, field="buyers"),
        "without_stopped_pct": average_gap(rows, lambda r: _micro(r) and not r["stopped"]),
        "trader_candidates": {"candidates": sum(map(len, candidates.values())),
                              "in_bought_group": sum(len(bought.get(m, set()) & {fsi.key(t) for t in names})
                                                     for m, names in candidates.items())}}


# ---------------------------------------------------------------- stores, calibration, judging


def freeze_all(root: Path, calendar: list[date]) -> dict[str, Any]:
    """Every started month's list, in the FINRA test's own files. One that cannot be written is named and does not stop
    the others."""
    companies, failed = {}, {}
    for month, start in fct.month_starts(calendar, MONTHS).items():
        try:
            companies[month] = len(fct.freeze_members(root, month, start)["members"])
        except (OSError, ValueError, sqlite3.Error) as exc:
            failed[month] = str(exc)
    result = {"schema": SCHEMA, "at": _now(), "companies": companies, "not_frozen": failed}
    _write(root / OUT / "freeze_latest.json", result)
    return result


def store_rows(root: Path, starts: dict[str, date], members: dict[str, dict[str, str]], calendar: list[date],
               workers: int) -> list[Row]:
    rows = fct.store_rows(root, starts, members, calendar, workers)
    return prepared(rows, members, it.InsiderSource(root / "cache" / "sec_insider" / "insider_index.json.gz"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def code_sha() -> str:
    return hashlib.sha256("".join(fct._text_sha(ROOT / name) for name in CODE).encode()).hexdigest()


def calibration(rows: list[Row]) -> dict[str, Any]:
    """The rules' table on the spent months, measured again by this code."""
    lines = {}
    for name, (expected, tolerance) in EXPECTED.items():
        value = average_gap(rows, POPULATIONS[name])
        lines[name] = {"measured": value, "expected": expected, "tolerance": tolerance,
                       "ok": value is not None and abs(value - expected) <= tolerance}
    return {"ok": all(line["ok"] for line in lines.values()), "observations": len(rows), "lines": lines}


def _calibration_file(root: Path) -> dict[str, Any]:
    try:
        return json.loads((root / OUT / "calibration.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def calibrate(root: Path, workers: int) -> dict[str, Any]:
    calendar = [d for d in fct.store_calendar(root) if d <= fct.SPENT_LAST_CLOSE]
    starts, ciks = fct.month_starts(calendar, fct.SPENT.months), fct._cik_map(root)
    rows = store_rows(root, starts, {m: ciks for m in starts}, calendar, workers)
    result = {"schema": SCHEMA, "at": _now(), "code_sha256": code_sha(), "commit": fct._commit(), **calibration(rows)}
    if result["ok"] or _calibration_file(root).get("ok") is not True:  # a failed one never replaces a passed one
        _write(root / OUT / "calibration.json", result)
    return result


def calibrated(root: Path) -> bool:
    done = _calibration_file(root)
    return done.get("ok") is True and done.get("code_sha256") == code_sha()


def status(root: Path, calendar: list[date]) -> dict[str, Any]:
    starts, frozen = fct.month_starts(calendar, MONTHS), fct.load_members(root)
    return {"months": len(MONTHS), "months_started": len(starts),
            "months_matured": sum(fct.matured(calendar, s) for s in starts.values()),
            "frozen": [m for m in MONTHS if m in frozen], "not_frozen": [m for m in starts if m not in frozen],
            "calibrated": calibrated(root)}


def judge(root: Path, calendar: list[date], load: Callable[[dict[str, date], dict[str, Any]], list[Row]],
          candidates: Callable[[Iterable[str]], dict[str, set[str]]]) -> dict[str, Any]:
    """The one verdict: an existing one is only read, and no row is loaded before every month has matured."""
    path = root / OUT / "verdict.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    starts = fct.month_starts(calendar, MONTHS)
    ready = sum(fct.matured(calendar, s) for s in starts.values())
    if ready < len(MONTHS):
        return {"status": "waiting", "months_matured": ready, "months": len(MONTHS)}
    if not calibrated(root):
        done = _calibration_file(root)
        return {"status": "not_calibrated", "calibrated_commit": done.get("commit") if done.get("ok") is True else None,
                "do_first": "judge from a copy of the calibrated commit, with --root on the live folder"}
    frozen = fct.load_members(root)
    missing = [m for m in MONTHS if m not in frozen]
    if missing:
        return {"status": "months_not_frozen", "months": missing}
    rows = load(starts, {m: frozen[m]["members"] for m in MONTHS})
    months = monthly(rows)
    result = verdict(months, has_stopped=any(r["stopped"] for r in rows))
    payload: dict[str, Any] = {"schema": SCHEMA, "status": "judged", "judged_at": _now(), "rules": RULES,
                               "rules_sha256": fct._text_sha(ROOT / RULES), "code_sha256": code_sha(),
                               "commit": fct._commit(), "result": result}
    if result["verdict"] == "insufficient":
        months = [{k: v for k, v in m.items() if not k.endswith("diff_pct")} for m in months]
    else:
        payload["side_reports"] = side_reports(rows, candidates(MONTHS))
    payload["by_month"] = months
    fct._write_once(path, payload)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("freeze", "status", "calibrate", "judge"))
    parser.add_argument("--root", type=Path, default=ROOT, help="the folder that holds data/, cache/ and output/")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    root, code = args.root, 0
    if args.command == "calibrate":
        result = calibrate(root, args.workers)
        code = 0 if result["ok"] else 1
    else:
        calendar = fct.store_calendar(root)
        if args.command == "freeze":
            result = freeze_all(root, calendar)
            if result["not_frozen"]:
                code = 1
                print("not frozen: " + "; ".join(f"{m}: {why}" for m, why in result["not_frozen"].items()), file=sys.stderr)
        elif args.command == "status":
            result = status(root, calendar)
        else:
            result = judge(root, calendar, lambda starts, members: store_rows(root, starts, members, calendar, args.workers),
                           lambda months: fct.ledger_candidates(root, months))
            code = 2 if result["status"] in ("not_calibrated", "months_not_frozen") else 0
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
