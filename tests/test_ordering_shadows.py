"""Owner 2026-12-14: Giannis without the net-cash points and v2 with two sector KPIs, in shadow, judged once."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import pandas as pd

import jarvis_checks
import ordering_shadows as os_


def giannis_row(**change):
    return {"ticker": "AAA", "net_cash": 5.0, "score_base": 3.0, "score_liquidity": 4.0, "score_catalyst": 0.0,
            "score_smart_money": 0.2, "score_penalty": 0.2, "score_final": 7.0, **change}


def spreads(n, alt, ref=0.0, start="2026-12-15"):
    return [{"session": d.date().isoformat(), "alt_spread": alt + (0.2 if k % 2 else -0.2), "ref_spread": ref,
             "rows": 500} for k, d in enumerate(pd.bdate_range(start, periods=n))]


class NetCashTests(unittest.TestCase):
    def test_only_the_net_cash_points_leave_the_score(self):
        self.assertEqual(os_.without_net_cash(giannis_row()), 5.5)
        self.assertEqual(os_.without_net_cash(giannis_row(net_cash=-5.0, score_liquidity=2.5, score_final=5.5)), 5.5)

    def test_the_score_keeps_its_limits(self):
        capped = giannis_row(score_base=4.0, score_catalyst=2.0, score_smart_money=1.0, score_penalty=0.0)
        self.assertEqual(os_.without_net_cash(capped), 9.5)  # 11 -> 9.5, not the stored 10 minus 1.5
        self.assertEqual(os_.without_net_cash(giannis_row(score_base=0.0, score_liquidity=1.5, score_penalty=1.0)), 0.0)

    def test_an_unknown_piece_leaves_it_unknown(self):
        self.assertIsNone(os_.without_net_cash(giannis_row(score_penalty=None)))
        # unknown net cash got no points, so nothing is taken away
        self.assertEqual(os_.without_net_cash(giannis_row(net_cash=None, score_liquidity=2.5)), 5.5)


class SectorKpiTests(unittest.TestCase):
    def rows(self, n, node="technology.software.x"):
        return [{"v2": float(k), "node": node, "sbc_to_revenue": float(k), "cash_runway_years": None} for k in range(n)]

    def test_less_stock_pay_ranks_higher_within_the_subcategory(self):
        rows = self.rows(os_.MIN_SUB_ROWS)
        os_.add_sector_kpis(rows)
        self.assertEqual((rows[0]["alt"], rows[-1]["alt"]), (0.5, 0.5))  # v2 rank and the reversed KPI rank cancel

    def test_without_a_known_kpi_v2_stands_alone(self):
        few = self.rows(os_.MIN_SUB_ROWS - 1)
        os_.add_sector_kpis(few)
        self.assertEqual((few[0]["alt"], few[-1]["alt"]), (0.0, 1.0))  # too few alike to rank
        banks = self.rows(os_.MIN_SUB_ROWS, "financials.banking_credit.x")
        os_.add_sector_kpis(banks)
        self.assertEqual((banks[0]["alt"], banks[-1]["alt"]), (0.0, 1.0))

    def test_unknown_v2_stays_unknown(self):
        rows = self.rows(os_.MIN_SUB_ROWS)
        rows[0]["v2"] = None
        os_.add_sector_kpis(rows)
        self.assertIsNone(rows[0]["alt"])


class JudgeTests(unittest.TestCase):
    def test_judged_once_on_the_first_sessions(self):
        rows = spreads(os_.JUDGE_AT, 2.0) + spreads(20, -50.0, start="2027-04-01")
        result = os_.judge(rows, today=date(2027, 4, 29))
        self.assertEqual((result["verdict"], result["judged"]["sessions"]), (os_.PASSED, os_.JUDGE_AT))

    def test_margin_and_a_positive_spread_of_its_own(self):
        self.assertEqual(os_.judge(spreads(os_.JUDGE_AT, 0.3))["verdict"], os_.NO_GAIN)
        self.assertEqual(os_.judge(spreads(os_.JUDGE_AT, -1.0, ref=-4.0))["verdict"], os_.NO_GAIN)

    def test_earlier_sessions_never_count_and_the_deadline_says_so(self):
        result = os_.judge(spreads(60, 5.0, start="2026-09-21"), today=date(2027, 1, 5))
        self.assertEqual((result["sessions"], result["verdict"]), (0, "collecting"))
        self.assertEqual(os_.judge(spreads(5, 5.0), today=os_.DEADLINE)["verdict"], os_.INSUFFICIENT)


class RunTests(unittest.TestCase):
    def test_reads_archived_runs_and_the_facts_known_before_the_session(self):
        days = pd.bdate_range("2026-12-15", periods=os_.giannis_v2.HORIZON + 1)
        flat = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        asked = []

        def kpis(ticker, days):
            asked.append((ticker, tuple(days)))
            return {day: {"sbc_to_revenue": 0.1, "cash_runway_years": None} for day in days}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "output" / "runs" / "full_research_20261215_010000" / "artifacts"
            folder.mkdir(parents=True)
            rows = [giannis_row(ticker=f"T{k}", industry_id="technology.software.x", score_final=k / 10, score_base=k / 20,
                                giannis_v2={"score": float(k)}) for k in range(60)]
            (folder / "giannis_rule_based_latest.json").write_text(json.dumps({"results": rows}), encoding="utf-8")
            with mock.patch.object(os_.giannis_v2, "archived_entries", wraps=os_.giannis_v2.archived_entries) as read:
                result = os_.run(root, lambda t: flat, kpis=kpis, today=date(2027, 1, 4))
            self.assertEqual(read.call_count, 1)  # both variants on one read of the runs (code review 2026-12-14)
            for variant in os_.VARIANTS:  # and alone the same
                first_asked = list(asked)
                alone = os_.run(root, lambda t: flat, variants=[variant], kpis=kpis, write=False, today=date(2027, 1, 4))
                self.assertEqual(alone[variant]["spreads"], result[variant]["spreads"])
                asked[:] = first_asked
            report = (root / "output" / "strategy_lab" / "ordering_shadows_latest.md").read_text(encoding="utf-8")
            written = json.loads((root / "output" / "strategy_lab" / "giannis_no_net_cash_latest.json")
                                 .read_text(encoding="utf-8"))
        self.assertEqual(set(result), set(os_.VARIANTS))
        self.assertEqual((written["sessions"], written["verdict"]), (1, "collecting"))
        # filed before the session, never on its day; one read of the facts a ticker, whatever the sessions
        self.assertEqual(sorted(asked), sorted((f"T{k}", (date(2026, 12, 14),)) for k in range(60)))
        self.assertTrue(all(title in report for title in os_.VARIANTS.values()))


class StoredKpiTests(unittest.TestCase):
    """Code review 2026-12-14 (D2): the KPIs of a session are read once, or the check grows past its Saturday pass."""
    DAYS = [date(2026, 12, 14), date(2026, 12, 15)]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "lab" / "kpis.json"
        self.asked = []

    def read(self, ticker, days):
        self.asked.append((ticker, tuple(days)))
        if ticker == "NOFACTS":
            return {}
        return {day: {"sbc_to_revenue": day.day / 100, "cash_runway_years": None} for day in days}

    def test_only_the_new_sessions_are_read_and_the_values_stay(self):
        first = os_.KpiStore(self.path, self.read)
        before = first("AAA", self.DAYS[:1])
        first.save()
        again = os_.KpiStore(self.path, self.read)
        both = again("AAA", self.DAYS)
        self.assertEqual(self.asked, [("AAA", (self.DAYS[0],)), ("AAA", (self.DAYS[1],))])
        self.assertEqual(both[self.DAYS[0]], before[self.DAYS[0]])
        self.assertEqual(both[self.DAYS[1]], {"sbc_to_revenue": 0.15, "cash_runway_years": None})
        again("AAA", self.DAYS)
        self.assertEqual(len(self.asked), 2)

    def test_facts_that_could_not_be_read_are_unknown_and_asked_again(self):
        store = os_.KpiStore(self.path, self.read)
        self.assertEqual(store("NOFACTS", self.DAYS[:1]),
                         {self.DAYS[0]: {"sbc_to_revenue": None, "cash_runway_years": None}})
        store.save()
        os_.KpiStore(self.path, self.read)("NOFACTS", self.DAYS[:1])
        self.assertEqual(len(self.asked), 2)

    def test_a_store_that_cannot_be_read_or_of_another_definition_is_rebuilt(self):
        self.path.parent.mkdir()
        for text in ("{broken", json.dumps({"schema": "other", "kpis": {"AAA": {"2026-12-14": [9.0, 9.0]}}})):
            self.path.write_text(text, encoding="utf-8")
            values = os_.KpiStore(self.path, self.read)("AAA", self.DAYS[:1])
            self.assertEqual(values[self.DAYS[0]]["sbc_to_revenue"], 0.14)


class WiringTests(unittest.TestCase):
    def test_jarvis_raises_both_verdicts_and_runs_the_lab_once_a_week(self):
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1] / "jarvis_checks.json")}
        for variant in os_.VARIANTS:
            check = checks[f"{variant}_shadow"]
            self.assertEqual(check["ready_values"], [os_.PASSED, os_.NO_GAIN, os_.INSUFFICIENT])
            self.assertEqual((check["output"], check["due"]),
                             (f"output/strategy_lab/{variant}_latest.json", {"kind": "weekly"}))
        # one run of the lab writes both outputs; the second check, right after it, only reads its own
        first, second = (checks[f"{variant}_shadow"] for variant in os_.VARIANTS)
        self.assertEqual(jarvis_checks.PRODUCERS[first["producer"]], ["ordering_shadows.py"])
        self.assertIsNone(second["producer"])
        self.assertEqual(first["timeout_seconds"], second["timeout_seconds"])


if __name__ == "__main__":
    unittest.main()
