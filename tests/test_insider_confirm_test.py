"""The insider-buying test's rules (docs/superpowers/specs/2026-12-29-...-design.md), on made-up data."""
from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import finra_confirm_test as fct
import insider_confirm_test as ict
import jarvis_checks

NOISE = [0.8, -0.5, 0.3, -0.9, 0.6, -0.3, 0.4, -0.7, 0.2, 0.5, -0.4, 0.1] * 2


def row(ticker: str, buyers: int | None, excess: float | None, *, cap: float | None = 1e8, day: str = "2027-01-04", **extra) -> dict:
    return {"ticker": ticker, "cik": ticker, "date": day, "market_cap": cap, "opp_buyers": buyers, "buyers": buyers,
            "excess": {60: excess, 20: 0.0}, "stopped": False, "price": 5.0, "move20": 0.1, **extra}


def months(diffs: list[float], *, medians: list[float] | None = None, **extra) -> list[dict]:
    return [{"month": name, "bought": 40, "rest": 960, "micro": 1000, "no_outcome_bought": 0, "diff_pct": d,
             "median_diff_pct": m, **extra} for name, d, m in zip(ict.MONTHS, diffs, medians or diffs)]


def sessions(start: date, end: date) -> list[date]:
    return [start + timedelta(days=n) for n in range((end - start).days) if (start + timedelta(days=n)).weekday() < 5]


class Rules(unittest.TestCase):
    def test_the_registered_months_come_after_everything_that_was_seen(self):
        self.assertEqual((ict.MONTHS[0], ict.MONTHS[-1], len(ict.MONTHS)), ("2027-01", "2028-12", 24))
        self.assertGreater(date.fromisoformat(ict.MONTHS[0] + "-01"), fct.SPENT_LAST_CLOSE)
        rules = (ict.ROOT / ict.RULES).read_text(encoding="utf-8")
        self.assertIn("critical value 1.895", rules)

    def test_a_steady_gain_passes(self):
        out = ict.verdict(months([5.0 + n for n in NOISE]))
        self.assertEqual((out["verdict"], out["blocks"]), ("passed", 8))

    def test_each_condition_can_fail_alone(self):
        cases = {"effect": months([2.5 + n / 10 for n in NOISE]),
                 "median": months([5.0 + n for n in NOISE], medians=[-1.0] * 24),
                 "halves": months([8.0 + n for n in NOISE[:12]] + [-0.1 + n / 10 for n in NOISE[:12]]),
                 "t": months([30.0] * 3 + [0.5] * 9 + [0.5] * 12)}
        for name, found in cases.items():
            out = ict.verdict(found)
            self.assertEqual((out["verdict"], [k for k, ok in out["conditions"].items() if not ok]), ("failed", [name]), name)

    def test_a_loss_never_passes(self):
        self.assertEqual(ict.verdict(months([-5.0 + n for n in NOISE]))["verdict"], "failed")

    def test_thin_data_give_no_verdict(self):
        good = [5.0 + n for n in NOISE]
        for found in (months(good)[:-1], months(good, bought=19), months(good, rest=900), months(good, no_outcome_bought=3)):
            self.assertEqual(ict.verdict(found)["verdict"], "insufficient")
        self.assertEqual(ict.verdict(months(good), has_stopped=False)["verdict"], "insufficient")


class Groups(unittest.TestCase):
    def test_only_known_micro_caps_enter_and_unknown_is_never_no_buyer(self):
        rows = [row("A", 1, 0.10), row("B", 0, 0.02), row("C", None, 9.0), row("D", 1, 9.0, cap=None), row("E", 1, 9.0, cap=5e8)]
        month = ict.monthly(rows)[0]
        self.assertEqual((month["bought"], month["rest"], month["micro"], month["size_unknown"]), (1, 1, 3, 1))
        self.assertAlmostEqual(month["diff_pct"], 8.0)

    def test_one_share_class_per_company(self):
        rows = [{**row(t, 0, 0.0), "cik": "9"} for t in ("ABCDW", "ABCE", "ABCD")]
        self.assertEqual([r["ticker"] for r in ict.one_class_per_company(rows)], ["ABCD"])

    def test_a_filing_of_the_same_day_is_not_known_yet(self):
        asked = []

        class Source:
            def factors(self, cik, as_of):
                asked.append(as_of)
                return {"insider_opp_buyers_90d": 1, "insider_buyers_90d": 2}

        rows = [row("A", None, 0.0)]
        ict.add_insiders(rows, Source())
        self.assertEqual((asked, rows[0]["opp_buyers"], rows[0]["buyers"]), ([date(2027, 1, 3)], 1, 2))


class Judging(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def ready(self):
        ict._write(self.root / ict.OUT / "calibration.json", {"ok": True, "code_sha256": ict.code_sha()})
        for month in ict.MONTHS:
            ict._write(self.root / fct.OUT / f"members_{month}.json", {"members": {"A": "1"}})
        return sessions(date(2026, 12, 1), date(2029, 4, 1))

    @staticmethod
    def rows(starts, members):
        return [row(f"T{i}", int(i < 25), 0.06 + i % 3 / 100 if i < 25 else 0.0, day=day.isoformat(), stopped=i == 0)
                for day in starts.values() for i in range(100)]

    def test_nothing_is_loaded_before_the_last_month_matures(self):
        load = mock.Mock()
        out = ict.judge(self.root, sessions(date(2026, 12, 1), date(2029, 2, 1)), load, dict)
        self.assertEqual(out["status"], "waiting")
        load.assert_not_called()

    def test_it_judges_once_and_then_only_reads(self):
        calendar, load = self.ready(), mock.Mock(side_effect=self.rows)
        first = ict.judge(self.root, calendar, load, lambda m: {"2027-01": {"T1", "ZZZ"}})
        self.assertEqual(first["result"]["verdict"], "passed")
        self.assertEqual(first["side_reports"]["trader_candidates"], {"candidates": 2, "in_bought_group": 1})
        self.assertEqual(ict.judge(self.root, calendar, load, dict), json.loads(json.dumps(first)))
        load.assert_called_once()

    def test_an_insufficient_verdict_shows_no_return(self):
        out = ict.judge(self.root, self.ready(), lambda s, m: self.rows(s, m)[:-90], dict)
        self.assertEqual(out["result"]["verdict"], "insufficient")
        self.assertNotIn("diff_pct", json.dumps(out))

    def test_other_code_or_a_missing_list_stops_it(self):
        calendar = self.ready()
        (self.root / fct.OUT / "members_2027-05.json").unlink()
        self.assertEqual(ict.judge(self.root, calendar, self.rows, dict)["months"], ["2027-05"])
        with mock.patch.object(ict, "code_sha", return_value="other"):
            self.assertEqual(ict.judge(self.root, calendar, self.rows, dict)["status"], "not_calibrated")
        self.assertFalse((self.root / ict.OUT / "verdict.json").exists())

    def test_freeze_names_a_month_it_cannot_write_and_goes_on(self):
        def freeze(root, month, start):
            if month == "2027-01":
                raise ValueError("no snapshot")
            return {"members": {"A": "1", "B": "2"}}

        with mock.patch.object(fct, "freeze_members", side_effect=freeze):
            out = ict.freeze_all(self.root, sessions(date(2026, 12, 1), date(2027, 2, 10)))
        self.assertEqual((out["companies"], out["not_frozen"]), ({"2027-02": 2}, {"2027-01": "no snapshot"}))

    def test_jarvis_freezes_in_every_pass_and_asks_nothing(self):
        checks = {c["id"]: c for c in jarvis_checks.load_registry(ict.ROOT / "jarvis_checks.json")}
        check = checks["insider_confirm_freeze"]
        self.assertEqual((check["due"], check["report_only"]), ({"kind": "every_pass"}, True))
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["insider_confirm_test.py", "freeze"])
        self.assertEqual(check["output"], (ict.OUT / "freeze_latest.json").as_posix())
        self.assertEqual(checks["insider_confirm_judge"]["due"], {"kind": "after_date", "date": "2029-03-15"})


if __name__ == "__main__":
    unittest.main()
