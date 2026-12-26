"""Giannis's explanation of a results release: fixed rules, the same figures always the same words, nothing invented."""
from __future__ import annotations

from datetime import date
import unittest

import results_explainer as rx
from tests.test_press_release_reader import fact, facts


def fig(current: float, prior: float, **more) -> dict:
    return {"current": current, "prior": prior, "prior_end": "2025-11-30", "period": "quarter", "check": "pending", **more}


def text(numbers: dict, **options) -> str:
    options.setdefault("currency", "USD")
    return " ".join(rx.explain(numbers, **options)["sentences"])


class ExplainTests(unittest.TestCase):
    def test_the_example_the_owner_approved(self):
        numbers = {"revenue": fig(19.4e9, 18.7e9), "net_income": fig(2.44e9, 2.212e9), "eps_diluted": fig(4.06, 3.54)}
        self.assertEqual(rx.explain(numbers, currency="USD")["sentences"], [
            "Έσοδα 19,4 δισ., +3,7% από πέρυσι.",
            "Κέρδη 2,44 δισ., +10,3%. Κέρδη ανά μετοχή 4,06 από 3,54.",
            "Το καθαρό περιθώριο ανέβηκε από 11,8% σε 12,6%, αλλαγή μικρότερη από 2 μονάδες: σταθερό."])

    def test_profit_and_loss_and_their_turns(self):
        for current, prior, words in (
                (-26e6, 57e6, "Γύρισε σε ζημιά 26 εκατ., από κέρδη 57 εκατ. πέρυσι."),
                (5e6, -2.5e6, "Γύρισε σε κέρδη 5 εκατ., από ζημιά 2,5 εκατ. πέρυσι."),
                (-3e6, -5e6, "Ζημιά 3 εκατ., μικρότερη από πέρυσι (5 εκατ.)."),
                (-5e6, -3e6, "Ζημιά 5 εκατ., μεγαλύτερη από πέρυσι (3 εκατ.)."),
                (90e6, 2e6, "Κέρδη 90 εκατ., από 2 εκατ. πέρυσι."),  # +4400% says nothing
                (857e3, 1e6, "Κέρδη 857 χιλ., -14,3%.")):
            self.assertIn(words, text({"net_income": fig(current, prior)}))
        self.assertIn("Αποτέλεσμα ανά μετοχή -0,27 από 0,10.", text({"eps_diluted": fig(-0.27, 0.10)}))

    def test_a_profit_printed_too_coarsely_gets_no_percentage(self):
        coarse = {"revenue": fig(500e6, 400e6, step=1e6), "net_income": fig(3e6, 2.003e6, step=1e6)}
        got = rx.explain(coarse, currency="USD")
        self.assertEqual(got["sentences"], ["Έσοδα 500 εκατ., +25,0% από πέρυσι.", "Κέρδη 3 εκατ., από 2 εκατ. πέρυσι.",
                                            "Άγνωστα: κέρδη ανά μετοχή."])
        self.assertEqual(got["signs"], {"revenue": 1, "profit": 1, "margin": None})
        self.assertIn("Κέρδη, όπως και πέρυσι.", text({"net_income": fig(3, 2, step=1.0, anchored=False)}))

    def test_a_direction_the_rounding_hides_is_not_stated(self):  # third review, E5 to E7, E11
        self.assertIn("Ζημιά 3 εκατ., περίπου όση και πέρυσι (3,4 εκατ.).", text({"net_income": fig(-3e6, -3.4e6, step=1e6)}))
        self.assertIn("περίπου όση", text({"net_income": fig(-5.001e6, -5e6)}))
        self.assertIn("Ζημιά, όπως και πέρυσι.", text({"net_income": fig(-3.0, -4.0, step=1.0, anchored=False)}))
        flat = {"revenue": fig(25e6, 25.4e6, step=1e6)}
        self.assertIn("Έσοδα 25 εκατ., περίπου όσα και πέρυσι.", text(flat, previous=8.0))
        self.assertNotIn("%", text(flat, previous=8.0))
        self.assertIsNone(rx.explain(flat)["signs"]["revenue"])
        self.assertEqual(rx.explain({"revenue": fig(1_001e6, 1_000e6, step=1e6)})["signs"]["revenue"], 0)
        coarse = {"revenue": fig(95e6, 100e6), "net_income": fig(3e6, 2.4e6, step=1e6)}
        self.assertEqual(rx.explain({"revenue": fig(1_000.3e6, 1_000e6, step=1e6)})["signs"]["revenue"], 0)
        self.assertIn("Κέρδη 26 εκατ., από 26,3 εκατ. πέρυσι.", text({"net_income": fig(26e6, 26.3e6, step=1e6)}))
        self.assertNotIn("έκτακτο", text(coarse))

    def test_every_figure_names_its_own_period(self):  # third review, E1 and E2
        self.assertIn("Κέρδη εξαμήνου 30 εκατ., +50,0%.", text({"net_income": fig(30e6, 20e6, period="half")}))
        self.assertIn("Γύρισε σε ζημιά εξαμήνου 3 εκατ.", text({"net_income": fig(-3e6, 20e6, period="half")}))
        self.assertIn("ανά μετοχή εξαμήνου 1,20", text({"eps_diluted": fig(1.2, 1.0, period="half")}))
        mixed = text({"revenue": fig(100e6, 90e6), "net_income": fig(10e6, 20e6, period="half")})
        self.assertIn("Έσοδα 100 εκατ.", mixed)
        for word in ("περιθώριο", "έκτακτο"):
            self.assertNotIn(word, mixed)
        months = text({"revenue": fig(120.0, 100.0, anchored=False, months=9)})
        self.assertIn("Έσοδα εννεαμήνου +20,0%", months)
        self.assertNotIn("ποια περίοδο", months)
        self.assertIn("Δεν φαίνεται ποια περίοδο αφορούν.", text({"revenue": fig(120.0, 100.0, anchored=False)}))

    def test_an_unknown_currency_is_said(self):
        self.assertIn("Το νόμισμα των ποσών είναι άγνωστο.", text({"revenue": fig(120e6, 100e6)}, currency=None))
        self.assertNotIn("νόμισμα", text({"revenue": fig(120e6, 100e6)}))
        self.assertNotIn("νόμισμα", text({"revenue": fig(120.0, 100.0, anchored=False)}, currency=None))

    def test_amounts_at_the_edge_of_their_unit(self):
        self.assertEqual((rx.money(999.96e6), rx.money(999.4e6), rx.money(12.0)), ("1 δισ.", "999 εκατ.", "12"))
        self.assertIn("0,004 από 0,003", text({"eps_diluted": fig(0.004, 0.003)}))

    def test_the_pace_never_names_a_trend_that_was_not_there(self):  # fourth review, F2
        for growth, before, said in (
                (-0.1, 14.2, "Χειρότερος ρυθμός: -0,1% από +14,2%"), (0.3, -13.0, "Καλύτερος ρυθμός: +0,3% από -13,0%"),
                (12.0, -0.4, "Καλύτερος ρυθμός: +12,0% από -0,4%"), (-9.0, 0.5, "Χειρότερος ρυθμός: -9,0% από +0,5%"),
                (12.0, 0.0, "Η ανάπτυξη επιταχύνεται"), (0.0, 12.0, "Η ανάπτυξη επιβραδύνεται"),
                (-0.5, -12.0, "Η πτώση μικραίνει"), (-12.0, -0.5, "Η πτώση μεγαλώνει"),
                (5.0, -5.0, "Από πτώση σε ανάπτυξη"), (-5.0, 5.0, "Από ανάπτυξη σε πτώση")):
            self.assertIn(said, rx._pace(growth, before, "τρίμηνο"))

    def test_the_pace_against_the_quarter_before(self):
        revenue = {"revenue": fig(120e6, 100e6)}
        self.assertIn("Η ανάπτυξη επιταχύνεται: +20,0% από +8,0% το προηγούμενο τρίμηνο.", text(revenue, previous=8.0))
        self.assertIn("Η ανάπτυξη επιβραδύνεται: +20,0% από +31,0% το προηγούμενο τρίμηνο.", text(revenue, previous=31.0))
        self.assertIn("Περίπου ίδιος ρυθμός με το προηγούμενο τρίμηνο (+17,0%).", text(revenue, previous=17.0))
        self.assertNotIn("προηγούμενο", text(revenue))
        turn = {"revenue": fig(102e6, 100e6)}
        self.assertIn("Από πτώση σε ανάπτυξη: +2,0% από -2,0%", text(turn, previous=-2.0))
        self.assertIn("από περισσότερο από +300,0% το προηγούμενο", text(revenue, previous=52000.0))
        falling = {"revenue": fig(80e6, 100e6)}
        self.assertIn("Η πτώση μεγαλώνει: -20,0% από -5,0% το προηγούμενο τρίμηνο.", text(falling, previous=-5.0))
        self.assertIn("Η πτώση μικραίνει: -20,0% από -40,0% το προηγούμενο τρίμηνο.", text(falling, previous=-40.0))
        self.assertIn("Από ανάπτυξη σε πτώση: -20,0% από +5,0% το προηγούμενο τρίμηνο.", text(falling, previous=5.0))
        self.assertIn("Από πτώση σε ανάπτυξη: +20,0% από -5,0% το προηγούμενο τρίμηνο.", text(revenue, previous=-5.0))

    def test_the_margin(self):
        def margin(income: float, before: float) -> str:
            return text({"revenue": fig(100e6, 100.5e6), "net_income": fig(income, before)})
        self.assertIn("Το καθαρό περιθώριο ανέβηκε από 10,0% σε 15,0%: καλύτερο κατά 5,0 μονάδες.", margin(15e6, 10.05e6))
        self.assertIn("Το καθαρό περιθώριο έπεσε από 10,0% σε 6,0%: χειρότερο κατά 4,0 μονάδες.", margin(6e6, 10.05e6))
        self.assertIn("Το καθαρό περιθώριο έμεινε στο 10,0%.", margin(9.99e6, 10.05e6))
        thin = text({"revenue": fig(100e6, 100.5e6), "net_income": fig(1.2e6, 3.2e6)})  # FLO's third quarter
        self.assertIn("αλλαγή μικρότερη από 2 μονάδες.", thin)
        self.assertNotIn("σταθερό", thin)
        self.assertNotIn("περιθώριο", margin(-250e6, -300e6))  # a company almost without revenue
        other = {"revenue": fig(100e6, 90e6), "net_income": fig(10e6, 9e6, prior_end="2025-06-30", period="half")}
        self.assertNotIn("περιθώριο", text(other))  # two different periods are never divided

    def test_profit_far_from_revenue_is_flagged(self):
        flag = "πιθανό έκτακτο ποσό"
        self.assertIn(flag, text({"revenue": fig(95e6, 100e6), "net_income": fig(14e6, 10e6)}))
        self.assertIn(flag, text({"revenue": fig(110e6, 100e6), "net_income": fig(35e6, 10e6)}))
        self.assertNotIn(flag, text({"revenue": fig(110e6, 100e6), "net_income": fig(13e6, 10e6)}))
        self.assertNotIn(flag, text({"revenue": fig(99e6, 100e6), "net_income": fig(11e6, 10e6)}))

        losing = {"revenue": fig(90e6, 100e6), "net_income": fig(-10e6, -30e6)}  # VLN: a loss that shrinks
        self.assertNotIn(flag, text(losing))
        back = {"revenue": fig(110e6, 100e6), "net_income": fig(15e6, -5e6)}  # the sentence of the turn says it
        self.assertNotIn(flag, text(back))
        turned = text({"revenue": fig(110e6, 100e6), "net_income": fig(-5e6, 10e6)})
        self.assertIn("Το αποτέλεσμα κινήθηκε πολύ διαφορετικά", turned)

    def test_what_is_unknown_is_said(self):
        self.assertIn("Άγνωστα: κέρδη, κέρδη ανά μετοχή.", text({"revenue": fig(120e6, 100e6)}))
        wrong = {"revenue": fig(120e6, 100e6, check="differs"), "eps_diluted": fig(1.2, 1.0)}
        self.assertNotIn("120", text(wrong))
        self.assertIn("Άγνωστα: έσοδα, κέρδη.", text(wrong))
        self.assertEqual(rx.explain({})["sentences"], ["Άγνωστα: έσοδα, κέρδη, κέρδη ανά μετοχή."])

    def test_a_foreign_release_without_a_proven_unit_shows_no_amounts(self):
        got = text({"revenue": fig(410230.0, 442305.0, anchored=False), "net_income": fig(-5498.0, -7321.0, anchored=False)})
        self.assertIn("Έσοδα -7,3% από πέρυσι.", got)
        self.assertIn("Ζημιά, μικρότερη από πέρυσι.", got)
        self.assertIn("χωρίς επιβεβαίωση από την SEC", got)
        self.assertNotIn("410", got)
        self.assertNotIn("περιθώριο", got)
        self.assertIn("Γύρισε σε ζημιά.", text({"net_income": fig(-3.0, 2.0, anchored=False)}))

    def test_a_half_year_and_a_foreign_currency_are_named(self):
        got = text({"revenue": fig(120e6, 100e6, period="half")}, currency="CNY", previous=10.0)
        self.assertIn("Έσοδα εξαμήνου 120 εκατ. CNY, +20,0% από πέρυσι.", got)
        self.assertIn("το προηγούμενο εξάμηνο", got)
        self.assertNotIn("USD", text({"revenue": fig(120e6, 100e6)}, currency="USD"))


class ViewTests(unittest.TestCase):
    def view(self, direction: str | None = "long", **figures) -> str:
        return rx.view(rx.explain({k: fig(*v) for k, v in figures.items()})["signs"], direction)

    def test_with_against_mixed_unknown(self):
        good = {"revenue": (120e6, 100e6), "net_income": (15e6, 10e6)}
        self.assertEqual((self.view(**good), self.view("short", **good)), ("with", "against"))
        bad = {"revenue": (80e6, 100e6), "eps_diluted": (0.5, 1.0)}
        self.assertEqual((self.view(**bad), self.view("short", **bad)), ("against", "with"))
        self.assertEqual(self.view(revenue=(120e6, 100e6), net_income=(8e6, 10e6)), "mixed")
        self.assertEqual(self.view(revenue=(100.5e6, 100e6), net_income=(10.05e6, 10e6)), "mixed")  # nothing moved
        self.assertEqual(self.view(revenue=(120e6, 100e6)), "unknown")
        self.assertEqual(self.view(None, **good), "unknown")


class PreviousGrowthTests(unittest.TestCase):
    def test_the_quarter_before_as_the_sec_held_it(self):
        rows = [fact("2025-01-01", "2025-03-31", 80.0, "2025-05-01"), fact("2025-04-01", "2025-06-30", 90.0, "2025-08-01"),
                fact("2026-01-01", "2026-03-31", 100.0, "2026-05-01")]
        raw = facts(Revenues=rows)
        figure = {**fig(130.0, 90.0), "prior_end": "2025-06-30"}
        self.assertAlmostEqual(rx.previous_growth(raw, date(2026, 8, 1), figure), 25.0)
        self.assertIsNone(rx.previous_growth(raw, date(2026, 5, 1), figure))  # not filed yet that day
        self.assertIsNone(rx.previous_growth(facts(Revenues=rows[:2]), date(2026, 8, 1), figure))
        self.assertIsNone(rx.previous_growth(None, date(2026, 8, 1), figure))
        self.assertIsNone(rx.previous_growth(raw, date(2026, 8, 1), {"current": 1.0, "prior": 2.0, "anchored": False}))


if __name__ == "__main__":
    unittest.main()
