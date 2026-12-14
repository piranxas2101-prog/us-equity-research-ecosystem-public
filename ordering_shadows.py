"""Two other orderings of the nightly shortlist, in shadow next to the one they would change. No score, tier, gate or
order changes.

Owner 2026-12-14 («Ναι σε όλες», on the decisions of the 2026-12-12 agent reviews; RULES_REVIEW section 41):

* ``giannis_no_net_cash``: Giannis's live score without the 1.5 points for positive net cash, against the live score.
  The review found the points order the names the wrong way (live rank IC -0.08) and that 99% of Core reaches 7.5 only
  through them. A new definition of Core is looked at only after this test.
* ``sector_kpis_v2``: Giannis v2 together with the two sector KPIs that passed five years with Holm (stock-based pay
  over revenue, less is better; cash runway of a company burning cash), each a percentile within its subcategory,
  against v2 alone. The definitions are the lab's (``fundamental_lab.sector_kpis``), on the facts filed before the
  entry session. Financials are left out: a negative operating cash flow is not a burn there. A rank needs
  ``MIN_SUB_ROWS`` known values that night; a name without a known KPI keeps its v2 rank.

**The test (pre-registered 2026-12-14, before any counted session), the same for both.** Entry sessions from ``SINCE``,
read from the archived runs. Per session: the mean 10-session excess over SPY of the ordering's top 20% minus its
bottom 20%, and the same for the one it stands next to, on the same names. Judged once, on the first ``JUDGE_AT``
sessions with whole windows: the mean difference of the two at least ``MARGIN`` points with its 95% interval above 0
(circular blocks of 10 sessions), and the new ordering's own spread above 0. By ``DEADLINE`` without the sample the
verdict says so. The earlier runs are not read: on the 45 sessions of the autumn, which suggested the first
variant, its spread was 2.43 against 1.56 (in sample, no proof). The first final verdict is locked;
adopting it is the owner's decision, with tests.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import statistics
from typing import Any, Callable

import fundamental_factors
import giannis_v2

ROOT = Path(__file__).resolve().parent
SINCE = date(2026, 12, 15)
JUDGE_AT = 60
MARGIN = 0.5
DEADLINE = date(2027, 4, 30)
NET_CASH_POINTS = 1.5  # giannis_rule_based_from_shortlist.score_row
KPI_SIGNS = {"sbc_to_revenue": -1, "cash_runway_years": 1}
MIN_SUB_ROWS = 20
PASSED = "ordered better"
NO_GAIN = "no clear gain"
INSUFFICIENT = "deadline_insufficient"
VARIANTS = {"giannis_no_net_cash": "Giannis χωρίς τους πόντους για καθαρά μετρητά, δίπλα στο ζωντανό σκορ",
            "sector_kpis_v2": "Giannis v2 μαζί με δύο κλαδικούς δείκτες (αμοιβές σε μετοχές, διάρκεια μετρητών), "
                              "δίπλα στο v2"}
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση μία φορά, στις {JUDGE_AT} συνεδρίες εισόδου με ολόκληρο παράθυρο, "
                            f"ή στις {DEADLINE.isoformat()})",
              INSUFFICIENT: "έφτασε η προθεσμία χωρίς αρκετό δείγμα (απόφαση του ιδιοκτήτη)",
              PASSED: "ταξινόμησε καλύτερα", NO_GAIN: "καμία σαφής βελτίωση"}
Kpis = Callable[[str, "list[date]"], dict[date, dict[str, "float | None"]]]


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None


def without_net_cash(row: dict[str, Any]) -> float | None:
    """The live score rebuilt from its stored pieces without the net-cash points; an unknown piece: unknown."""
    base, liquidity, catalyst, smart, penalty = (_number(row.get(f"score_{name}")) for name in
                                                 ("base", "liquidity", "catalyst", "smart_money", "penalty"))
    if None in (base, liquidity, catalyst, smart, penalty):
        return None
    net_cash = _number(row.get("net_cash"))
    points = NET_CASH_POINTS if net_cash is not None and net_cash > 0 else 0.0
    return round(min(10.0, max(0.0, base + liquidity - points + catalyst + smart - penalty)), 2)


def add_sector_kpis(rows: list[dict[str, Any]]) -> None:
    """``alt`` on every row of one night: the mean of its v2 percentile and its known KPI percentiles (0-1)."""
    groups: dict[str, list[int]] = defaultdict(list)
    for k, row in enumerate(rows):
        parts = str(row.get("node") or "").split(".")
        if len(parts) >= 2 and parts[0] and parts[0] != "financials":
            groups[".".join(parts[:2])].append(k)
    known: list[list[float]] = [[] for _ in rows]
    for members in groups.values():
        for name, sign in KPI_SIGNS.items():
            values = [rows[k].get(name) for k in members]
            if sum(v is not None for v in values) < MIN_SUB_ROWS:
                continue
            for k, rank in zip(members, fundamental_factors.percentiles(values)):
                if rank is not None:
                    known[k].append(rank if sign > 0 else 1.0 - rank)
    for row, rank, kpis in zip(rows, fundamental_factors.percentiles([r.get("v2") for r in rows]), known):
        row["alt"] = None if rank is None else statistics.fmean([rank, *kpis])


def stored_kpis(root: Path) -> Kpis:
    """The lab's KPIs of one ticker on several days, from one read of its stored companyfacts (no network)."""
    import fundamental_lab
    import periodic_filing
    import sector_evidence_sec

    mapping = periodic_filing.ticker_to_cik(root / fundamental_lab.TICKERS.relative_to(fundamental_lab.ROOT))
    unknown = dict.fromkeys(KPI_SIGNS)

    def read(ticker: str, days: list[date]) -> dict[date, dict[str, float | None]]:
        cik = mapping.get(ticker)
        stored = sector_evidence_sec.load_companyfacts(int(cik), root / "cache" / "sec_companyfacts") if cik else None
        if stored is None:
            return {day: unknown for day in days}
        found = {day: fundamental_lab.sector_kpis(stored[0], day) for day in days}
        return {day: {name: values.get(name) for name in KPI_SIGNS} for day, values in found.items()}

    return read


def entries(root: Path, frames: Any, variant: str, kpis: Kpis | None) -> list[tuple[str, list[dict[str, Any]]]]:
    runs = root / "output" / "runs"
    if variant == "giannis_no_net_cash":
        return giannis_v2.archived_entries(runs, frames, "giannis_rule_based_latest.json",
                                           lambda row: row.get("score_final") is not None,
                                           lambda row: {"alt": without_net_cash(row), "ref": row.get("score_final")},
                                           since=SINCE)
    found = giannis_v2.archived_entries(runs, frames, "giannis_rule_based_latest.json",
                                        lambda row: isinstance(row.get("giannis_v2"), dict),
                                        lambda row: {"ticker": str(row.get("ticker") or "").upper(),
                                                     "node": row.get("industry_id"),
                                                     "v2": _number((row.get("giannis_v2") or {}).get("score"))},
                                        since=SINCE)
    kpis = kpis or stored_kpis(root)
    by_ticker: dict[str, list[tuple[date, dict[str, Any]]]] = defaultdict(list)
    for session, rows in found:
        day = date.fromisoformat(session) - timedelta(days=1)  # a filing of the session's own day may come after the open
        for row in rows:
            by_ticker[row["ticker"]].append((day, row))
    for ticker, asked in by_ticker.items():
        values = kpis(ticker, sorted({day for day, _ in asked}))
        for day, row in asked:
            row.update(values[day])
    for _, rows in found:
        add_sector_kpis(rows)
        for row in rows:
            row["ref"] = row["v2"]
    return found


def session_spreads(found: list[tuple[str, list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    same = [(session, [{"v2": r.get("alt"), "live": r.get("ref"), "excess": r.get("excess")} for r in rows])
            for session, rows in found]
    return [{"session": s["session"], "alt_spread": s["v2_spread"], "ref_spread": s["live_spread"], "rows": s["rows"]}
            for s in giannis_v2.session_spreads(same)]


def judge(spreads: list[dict[str, Any]], today: date | None = None) -> dict[str, Any]:
    counted = [s for s in spreads if s["session"] >= SINCE.isoformat()]

    def mean(rows: list[dict[str, Any]], key: str) -> float | None:
        return round(statistics.fmean(s[key] for s in rows), 3) if rows else None

    seen = {"sessions": len(counted), "alt_spread_mean": mean(counted, "alt_spread"), "ref_spread_mean": mean(counted, "ref_spread")}
    if len(counted) < JUDGE_AT:
        verdict = INSUFFICIENT if today is not None and today >= DEADLINE else "collecting"
        return {**seen, "judged": None, "verdict": verdict}
    first = counted[:JUDGE_AT]
    diffs = [s["alt_spread"] - s["ref_spread"] for s in first]
    judged = {"sessions": len(first), "through": first[-1]["session"], "alt_spread_mean": mean(first, "alt_spread"),
              "ref_spread_mean": mean(first, "ref_spread"), "difference_mean": round(statistics.fmean(diffs), 3),
              "ci_95": giannis_v2._block_ci(diffs)}
    passed = (judged["difference_mean"] >= MARGIN and judged["ci_95"] is not None and judged["ci_95"][0] > 0
              and judged["alt_spread_mean"] > 0)
    return {**seen, "judged": judged, "verdict": PASSED if passed else NO_GAIN}


def render(results: dict[str, dict[str, Any]]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    lines = ["# Άλλες ταξινομήσεις της λίστας (shadow)", "",
             "Τίποτα δεν αλλάζει στο σκορ, στις κατηγορίες, στην πύλη ή στις εντολές.", "",
             "Τεστ ορισμένο από πριν: κορυφαίο 20% μείον χειρότερο 20% σε υπέρβαση SPY 10 συνεδριών, νέα μείον σημερινή "
             f"ταξινόμηση ≥ {MARGIN} μονάδες με 95% διάστημα πάνω από 0· μετρούν συνεδρίες από {SINCE.isoformat()}."]
    for variant, r in results.items():
        lines += ["", f"## {VARIANTS[variant]}", "", f"Συμπέρασμα: **{VERDICT_GR.get(r['verdict'], r['verdict'])}**.", "",
                  f"- Συνεδρίες: {r['sessions']}.",
                  f"- Μέση διαφορά κορυφαίου-χειρότερου 20%: νέα {v(r['alt_spread_mean'])} · σημερινή "
                  f"{v(r['ref_spread_mean'])} μονάδες."]
        if r.get("judged"):
            j = r["judged"]
            lines.append(f"- Κρίθηκε ως {j['through']}: διαφορά {j['difference_mean']} · 95% {v(j['ci_95'])}.")
    return "\n".join(lines) + "\n"


def run(root: Path, frames: Any, *, variants: list[str] | None = None, kpis: Kpis | None = None, write: bool = True,
        today: date | None = None) -> dict[str, dict[str, Any]]:
    import shadow_verdict_lock

    out, results = root / "output" / "strategy_lab", {}
    for variant in variants or list(VARIANTS):
        spreads = session_spreads(entries(root, frames, variant, kpis))
        judged = judge(spreads, today=today or datetime.now(giannis_v2.NEW_YORK).date())
        held = shadow_verdict_lock.apply(root, variant, judged["verdict"], judged["judged"],
                                         final={PASSED, NO_GAIN, INSUFFICIENT}, deadline=DEADLINE.isoformat(), write=write)
        results[variant] = {"schema": "ecosystem.ordering_shadow.v1", "variant": variant, "since": SINCE.isoformat(),
                            "judge_at": JUDGE_AT, "deadline": DEADLINE.isoformat(), "spreads": spreads, **judged,
                            "verdict": held["verdict"], "judged": held["judged"], "verdict_today": held["today"],
                            "lock": held["lock"], "active_decisions_changed": False}
        if write:
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{variant}_latest.json").write_text(json.dumps(results[variant], ensure_ascii=False, indent=2),
                                                        encoding="utf-8")
    if write:
        shown = dict(results)
        for variant in VARIANTS:  # the other variant's last result stays in the common report
            if variant not in shown and (out / f"{variant}_latest.json").is_file():
                shown[variant] = json.loads((out / f"{variant}_latest.json").read_text(encoding="utf-8"))
        (out / "ordering_shadows_latest.md").write_text(render(shown), encoding="utf-8")
    return results


def main(argv: list[str] | None = None) -> int:
    import holding_shadow as hs

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--variant", choices=list(VARIANTS), action="append")
    args = parser.parse_args(argv)
    results = run(args.root, hs.store_frames(args.root / "data" / "price_history"), variants=args.variant)
    print(json.dumps({k: [r["sessions"], r["verdict"]] for k, r in results.items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
