"""The nightly check of Petros's fundamental-only model uses only labels that existed on the test day (owner's yes
2026-12-29, RULES_REVIEW section 54)."""
from __future__ import annotations

from datetime import date, timedelta
import random
import unittest
from unittest import mock

import petros_trainer as pt


def sessions(count: int) -> list[date]:
    out, day = [], date(2026, 1, 5)
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def panel(days: int = 60, companies: int = 40, horizon: int = 20, signal=lambda k, x: x) -> tuple[list[dict], list, list]:
    """One run per session at 20:00 New York; the label is the sign of ``signal`` of the company's only feature."""
    rng = random.Random(5)
    calendar = sessions(days + horizon)
    examples, xs, ys = [], [], []
    for k in range(days):
        for c in range(companies):
            x = rng.gauss(0, 1)
            y = int(signal(k, x) + rng.gauss(0, 0.5) > 0)
            examples.append({"ticker": f"T{c}", "source_run_timestamp": f"{calendar[k].isoformat()}T20:00:00-05:00",
                             "target_session_date": calendar[k + horizon].isoformat(), "label": y})
            xs.append([x])
            ys.append(y)
    return examples, xs, ys


@mock.patch.object(pt, "MIN_TRAIN_ROWS", 100)
@mock.patch.object(pt, "MIN_DATE_ROWS", 20)
class MaturedCheckTests(unittest.TestCase):
    def test_no_training_label_is_from_the_test_days_future(self):
        examples, xs, ys = panel()
        for train, test in pt.matured_splits(examples):
            first_test_day = min(pt.market_day(examples[i]) for i in test)
            self.assertLess(max(examples[i]["target_session_date"] for i in train), first_test_day)
        self.assertTrue(pt.matured_splits(examples))

    def test_a_steady_signal_is_seen(self):
        metrics = pt.evaluate_matured(*panel())
        self.assertEqual(metrics["status"], "walk_forward_validated")
        self.assertGreater(metrics["roc_auc"], 0.8)
        self.assertLessEqual(metrics["roc_auc_ci95"][0], metrics["roc_auc"])

    def test_a_reversed_pattern_scores_below_half(self):
        """The old check trained on labels of the new pattern before they existed."""
        metrics = pt.evaluate_matured(*panel(days=50, signal=lambda k, x: x if k < 30 else -x))
        self.assertLess(metrics["roc_auc"], 0.4)

    def test_no_matured_label_is_said_not_scored(self):
        metrics = pt.evaluate_matured(*panel(days=15))
        self.assertEqual(metrics["status"], "too_few_matured_dates")
        self.assertNotIn("roc_auc", metrics)

    def test_repeated_runs_of_one_session_count_once_and_the_latest_stays(self):
        examples, xs, ys = panel()
        again = [{**e, "source_run_timestamp": e["source_run_timestamp"].replace("T20", "T21")} for e in examples]
        both = sorted(range(2 * len(examples)), key=lambda i: (examples + again)[i]["source_run_timestamp"])
        merged = [(examples + again)[i] for i in both]
        kept = pt.unique_rows(merged)
        self.assertEqual(len(kept), len(examples))
        self.assertTrue(all("T21" in merged[i]["source_run_timestamp"] for i in kept))

    def test_a_row_without_a_target_session_is_left_out_and_counted(self):
        examples, xs, ys = panel()
        examples[0]["target_session_date"] = None
        metrics = pt.evaluate_matured(examples, xs, ys)
        self.assertEqual(metrics["rows_without_target_session"], 1)

    def test_the_market_day_is_new_yorks(self):
        self.assertEqual(pt.market_day({"source_run_timestamp": "2026-12-29T02:49:00+02:00"}), "2026-12-28")

    def test_only_the_fundamental_model_uses_it(self):
        examples = [{"ticker": f"T{i}", "source_run_timestamp": f"2026-10-{i % 28 + 1:02d}T00:00:00", "label": i % 2,
                     "payload": {"giannis_score": i % 2}} for i in range(60)]
        new, _ = pt.train_model(examples, 20, 2.0, 20, feature_set="fundamental_only")
        old, _ = pt.train_model(examples, 20, 2.0, 20)
        self.assertEqual(new["metrics"]["status"], "too_few_matured_dates")
        self.assertEqual(old["metrics"]["validation_scheme"], "expanding_time_ordered_splits")


if __name__ == "__main__":
    unittest.main()
