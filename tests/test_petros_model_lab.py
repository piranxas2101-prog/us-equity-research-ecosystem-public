"""The five-year test of Petros's fundamental-only model (RULES_REVIEW section 54)."""
from __future__ import annotations

from datetime import date, timedelta
import random
import unittest

import petros_model_lab as lab
import sec_fundamental_ratios as sfr


def world(months: int = 30, companies: int = 150, link=lambda k: 1.0) -> tuple[list[dict], list[date], list[float]]:
    rng = random.Random(3)
    calendar = [date(2022, 1, 1) + timedelta(days=k) for k in range(months * 30 + 70)]
    rows = []
    for k in range(months):
        for c in range(companies):
            weak = c % 2 == 0
            move = link(k) * (0.05 if weak else -0.05) + rng.gauss(0, 0.06)
            rows.append({"ticker": f"T{c}", "date": calendar[k * 30].isoformat(), "score": 80.0,
                         "forward": {20: move, 60: move}, "excess": {},
                         "factors": {"giannis_partial": 5.0 + rng.random(), "babis_risk_level": "Low",
                                     "babis_flag_weak_current_ratio": weak}})
    return rows, calendar, [100.0 + k for k in range(len(calendar))]


class PetrosModelLabTests(unittest.TestCase):
    def test_the_fast_reader_gives_the_same_facts(self):
        def fact(start, end, filed, val, form="10-Q"):
            return {"start": start, "end": end, "filed": filed, "val": val, "form": form}

        raw = {"facts": {"us-gaap": {"X": {"units": {"USD": [
            fact("2025-01-01", "2025-03-31", "2025-05-01", 1), fact("2025-01-01", "2025-03-31", "2025-08-01", 2),
            fact(None, "2025-06-30", "2025-08-01", 3), fact(None, "2025-06-30", None, 4),
            fact(None, "2025-06-30", "2025-08-02", None), fact(None, "2025-05-30", "2025-08-01", 5, "8-K")],
            "shares": [fact(None, "2025-06-30", "2025-08-01", 6)]}}}, "ifrs-full": {}}}
        read = lab.concept_reader()
        for day in (date(2025, 4, 1), date(2025, 6, 1), date(2025, 9, 1), date(2025, 6, 1)):
            self.assertEqual(read(raw, "X", day), sfr._concept_facts(raw, "X", day))
        self.assertEqual(read({"facts": {}}, "X", date(2025, 9, 1)), [])

    def test_the_labs_own_functions_come_back(self):
        before = (sfr._concept_facts, lab.fl.spread, lab.fl.piotroski_share)
        with lab.only_what_is_used():
            self.assertNotEqual(before[0], sfr._concept_facts)
        self.assertEqual(before, (sfr._concept_facts, lab.fl.spread, lab.fl.piotroski_share))

    def test_unknown_is_not_a_clean_flag_or_a_zero_score(self):
        unknown = lab.features({"factors": {}})
        clean = lab.features({"factors": {"giannis_partial": 0.0, **{f"babis_flag_{f}": False for f in lab.FLAGS}}})
        self.assertNotEqual(unknown, clean)
        self.assertEqual(sum(unknown), 0.0)
        self.assertEqual(clean[1], 1.0)

    def test_only_matured_months_train(self):
        months = [{"date": d} for d in ("2026-01-02", "2026-02-02", "2026-03-02")]
        ends = {"2026-01-02": "2026-02-02", "2026-02-02": "2026-03-01", "2026-03-02": None}
        self.assertEqual([m["date"] for m in lab.matured_before(months, "2026-02-02", ends.get)], [])
        self.assertEqual([m["date"] for m in lab.matured_before(months, "2026-03-02", ends.get)],
                         ["2026-01-02", "2026-02-02"])

    def test_a_steady_pattern_passes(self):
        result = lab.analyse(*world())
        self.assertEqual(result["primary"]["verdict"], "passed", result["primary"])
        self.assertGreaterEqual(result["months"][0]["train_months"], lab.MIN_TRAIN_MONTHS)

    def test_noise_fails(self):
        self.assertEqual(lab.analyse(*world(link=lambda k: 0.0))["primary"]["verdict"], "failed")

    def test_companies_below_the_stay_level_or_without_a_score_are_left_out(self):
        rows, *_ = world(months=1)
        rows[0]["score"], rows[1]["score"] = 54.9, None
        self.assertEqual(len(lab.months_of(rows, 20)[0]["y"]), 148)

    def test_a_pattern_that_follows_the_market_is_seen(self):
        rows, calendar, _ = world(link=lambda k: 1.0 if k % 4 < 2 else -1.0)
        spy, level = [], 100.0
        for k in range(len(calendar)):
            spy.append(level)
            level *= 1.002 if (k // 30) % 4 < 2 else 0.998
        link = lab.analyse(rows, calendar, spy)["market"]
        self.assertEqual(link["verdict"], "supported")
        self.assertGreater(link["rank_correlation"], 0.4)


if __name__ == "__main__":
    unittest.main()
