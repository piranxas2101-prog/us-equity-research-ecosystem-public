"""Sokratis's short page (owner 2026-12-28): at most five lessons per trader, in Greek, and disagreement said plainly."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import sokratis_page as page
import sokratis_strategy_teacher as teacher


def lesson(lesson_id, action="avoid", playbook="support_bounce_swing", condition=None, **extra):
    return {"lesson_id": lesson_id, "action": action, "text": f"text {lesson_id}", "created": "2026-11-01",
            "scope": {"agent": "yankos", "playbook": playbook, "direction": "long"},
            "condition": {"volatility": lesson_id} if condition is None else condition, **extra}


def record(windows=8, mean=-1.5, beta=-1.2, **extra):
    return {"windows": windows, "mean_pct": mean, "beta_mean_pct": beta, "beta_windows": windows, **extra}


def key(proven=(), confirmed=(), market=()):
    view = {"proven_for_him": None if proven is None else [{"lesson_id": i, "text": f"text {i}"} for i in proven],
            "confirmed_in_shadow": [{"lesson_id": i, "text": f"text {i}", "sessions_after": 12} for i in confirmed],
            "market_state": list(market)}
    return {"status": "ok", "market_state": "up_calm", "traders": {"yankos": view}}


def build(suggestions=(), records=None, **kw):
    measured = {"suggestions": list(suggestions), "records": {"yankos": records or {}}, "swing": set()}
    return page.build(kw.pop("key", key()), measured, periods=kw.pop("periods", {}), no_orders=kw.pop("no_orders", set()))


class PickTest(unittest.TestCase):
    def test_at_most_five_lessons_proven_and_confirmed_first(self):
        items = [lesson(f"l{n}") for n in range(9)]
        view = build(items, {f"l{n}": record(windows=9 - n % 4) for n in range(9)},
                     key=key(proven=["l7"], confirmed=["l8"]))["traders"]["yankos"]
        self.assertEqual(len(view["lessons"]), page.MAX_LESSONS)
        self.assertEqual([i["lesson_id"] for i in view["lessons"][:2]], ["l7", "l8"])

    def test_a_collecting_lesson_needs_sample_size_and_both_yardsticks_its_way(self):
        items = [lesson(i) for i in ("ok", "few", "small", "beta", "against", "unknown")]
        view = build(items, {"ok": record(), "few": record(windows=page.MIN_WINDOWS - 1), "small": record(mean=-0.2),
                             "beta": record(beta=0.3), "against": record(mean=1.5, beta=1.5),
                             "unknown": record(beta=None)})["traders"]["yankos"]
        self.assertEqual([i["lesson_id"] for i in view["lessons"]], ["ok"])

    def test_identical_lessons_are_shown_once(self):
        same = {"volatility": "high"}
        view = build([lesson("a", condition=same), lesson("b", condition=same)],
                     {"a": record(), "b": record()})["traders"]["yankos"]
        self.assertEqual(len(view["lessons"]), 1)

    def test_a_strategy_without_orders_comes_after_those_with_orders_and_says_so(self):
        items = [lesson("paused", playbook="momentum_12_1"), lesson("live")]
        result = build(items, {"paused": record(windows=9), "live": record(windows=6)},
                       no_orders={"momentum_12_1:long"})
        self.assertEqual([i["lesson_id"] for i in result["traders"]["yankos"]["lessons"]], ["live", "paused"])
        self.assertIn("δεν στέλνει εντολές", page.render(result))


class DisagreementTest(unittest.TestCase):
    def test_a_confirmed_lesson_whose_other_measure_leans_the_other_way_is_never_called_confirmed(self):
        result = build([lesson("c", action="prefer")], {"c": record(mean=-0.6, beta=-1.1)}, key=key(confirmed=["c"]))
        self.assertEqual(result["traders"]["yankos"]["lessons"][0]["state"], "disagree")
        text = page.render(result)
        self.assertIn("οι μετρήσεις διαφωνούν", text)
        self.assertNotIn("επιβεβαιώθηκε και", text)

    def test_one_yardstick_against_is_a_disagreement_too(self):
        result = build([lesson("c", action="prefer")], {"c": record(mean=0.6, beta=-0.1)}, key=key(confirmed=["c"]))
        self.assertEqual(result["traders"]["yankos"]["lessons"][0]["state"], "disagree")

    def test_a_failed_period_test_is_a_disagreement(self):
        result = build([lesson("c", action="prefer")], {"c": record(mean=1.0, beta=1.0)}, key=key(confirmed=["c"]),
                       periods={"c": [{"period": "P1", "verdict": "failed"}]})
        self.assertEqual(result["traders"]["yankos"]["lessons"][0]["state"], "disagree")
        self.assertIn("P1: απέτυχε", page.render(result))

    def test_measures_that_agree_stay_confirmed(self):
        result = build([lesson("c", action="prefer")], {"c": record(mean=1.0, beta=1.0)}, key=key(confirmed=["c"]))
        self.assertEqual(result["traders"]["yankos"]["lessons"][0]["state"], "confirmed")

    def test_a_confirmed_lesson_without_a_second_measure_says_unknown(self):
        result = build([], {}, key=key(confirmed=["review"]))
        row = result["traders"]["yankos"]["lessons"][0]
        self.assertEqual(row["state"], "confirmed_alone")
        self.assertIn("text review", page.render(result))
        self.assertIn("δεύτερη μέτρηση: άγνωστη", page.render(result))


class WordsTest(unittest.TestCase):
    def test_greek_words_and_an_untranslated_field_kept_as_it_is(self):
        self.assertEqual(page.say(lesson("x", condition={"volatility": "very_high"})),
                         "support_bounce_swing long: απόφυγε όταν η μεταβλητότητα είναι πολύ υψηλή")
        self.assertIn("new_field = odd", page.say(lesson("x", condition={"new_field": "odd"})))

    def test_the_numbers_say_unit_hold_and_sample(self):
        text = page.render(build([lesson("a")], {"a": record(windows=8, mean=-1.5, beta=-1.2)}))
        self.assertIn("1,50 μονάδες χειρότερα", text)
        self.assertIn("8 πενθήμερα, χρειάζονται 10", text)
        self.assertIn("κράτηση 5 συνεδριών", text)

    def test_a_results_lesson_says_whom_it_is_compared_with(self):
        row = {"action": "avoid", "windows": 8, "mean_pct": -1.5, "beta_mean_pct": -1.2, "results_only": True}
        self.assertIn("από τις άλλες που έβγαλαν αποτελέσματα την ίδια εβδομάδα", page._numbers(row))

    def test_shorts_are_never_listed_as_working(self):
        market = [{"strategy_side": "gap_fade short", "edge_vs_random_pct_points": 5.8, "horizon_days": 3,
                   "signals": 16651, "verdict": "works_in_state"},
                  {"strategy_side": "rsi2_mean_reversion long", "edge_vs_random_pct_points": 1.8, "horizon_days": 5,
                   "signals": 131567, "verdict": "works_in_state"}]
        text = page.render(build(key=key(market=market)))
        self.assertIn("rsi2_mean_reversion long (+1,8 μονάδες σε 5 συνεδρίες)", text)
        self.assertNotIn("gap_fade", text)
        self.assertIn("Δεν γράφω ποια short", text)

    def test_nothing_to_teach_is_said_and_unknown_is_not_none(self):
        self.assertIn("Αποδεδειγμένα για τον ίδιο: κανένα ακόμα", page.render(build()))
        text = page.render(page.build(key(proven=None), None, periods={}, no_orders=None))
        self.assertIn("Αποδεδειγμένα για τον ίδιο: άγνωστο", text)
        self.assertIn("η μέτρηση δεν διαβάστηκε", text)
        self.assertNotIn("κανένα ακόμα", text)


class InputsTest(unittest.TestCase):
    def test_only_final_period_verdicts_count(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "output" / "paper_learning"
            folder.mkdir(parents=True)
            (folder / "period_experiments_latest.json").write_text(json.dumps({"period": {"id": "P1"}, "experiments": [
                {"lesson_ids": ["a"], "final": True, "verdict": "failed"},
                {"lesson_ids": ["b"], "final": False, "verdict": "collecting"}]}), encoding="utf-8")
            self.assertEqual(page.period_verdicts(root), {"a": [{"period": "P1", "verdict": "failed"}]})

    def test_the_measure_is_the_traders_own_record_without_the_other_trader(self):
        ideas = [{"record_id": f"{agent}{day}{t}", "agent": agent, "playbook": "support_bounce_swing", "direction": "long",
                  "ticker": t, "session_date": f"2026-12-{day:02d}", "excess_pct": value * (1 if agent == "yankos" else 9),
                  "beta_excess_pct": value, "categories": {"volatility": vol}}
                 for agent in page.TRADERS for day in range(1, 15)
                 for t, value, vol in (("A", -2.0 - day / 10, "high"), ("B", 1.0, "normal"))]
        mine = lesson("a", condition={"volatility": "high"})
        slot = lesson("s", action="one_slot", condition={})
        with mock.patch.object(page.ss, "load_suggestions", return_value=([mine, slot], 0)), \
                mock.patch.object(page.ss, "load_ideas", return_value=ideas):
            measured = page.measure(Path("."))
            self.assertIn("s", page.measure(Path("."), {"s"})["records"]["yankos"])
        full = page.trader_advice.track_record("yankos", [mine], ideas, set())["a"]
        self.assertEqual(measured["records"]["yankos"]["a"],
                         {k: full[k] for k in ("windows", "mean_pct", "beta_windows", "beta_mean_pct")})
        self.assertNotIn("s", measured["records"]["yankos"])  # not followable and not shown: not measured
        self.assertEqual(measured["records"]["periklis"], {})  # the lesson names yankos

    def test_missing_databases_leave_the_measurement_unknown(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(page.measure(Path(temp)))
            self.assertIsNone(page.strategies_without_orders(Path(temp)))


class TeacherOutputTest(unittest.TestCase):
    def _build(self, root: Path) -> None:
        args = mock.Mock(out_prefix=str(root / "sokratis"))
        payload = {"key_lessons": key(), "skill_proposals": [], "change_proposals": []}
        with mock.patch.object(teacher, "build_payload", return_value=payload):
            teacher.command_build(args)

    def test_the_page_is_the_report_and_the_long_lists_move_to_their_own_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with mock.patch.object(page, "measure", return_value=None):
                self._build(root)
            short = (root / "sokratis_latest.md").read_text(encoding="utf-8")
            details = (root / "sokratis_details_latest.md").read_text(encoding="utf-8")
            stored = json.loads((root / "sokratis_latest.json").read_text(encoding="utf-8"))
        self.assertTrue(short.startswith("# Τι διδάσκει ο Sokratis"))
        self.assertIn("sokratis_details_latest.md", short)
        self.assertIn("## Workflow", details)
        self.assertIn("traders", stored["short_page"])

    def test_a_failed_measurement_never_stops_the_nightly_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with mock.patch.object(page, "measure", side_effect=RuntimeError("locked")):
                self._build(root)
            self.assertIn("η μέτρηση δεν διαβάστηκε", (root / "sokratis_latest.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
