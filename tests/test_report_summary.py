"""The page Αναφορές (owner 2027-01-01): one phrase per report from its own text, unknown stays unknown."""
from __future__ import annotations

import unittest

from report_summary import in_greek, jarvis, research, session, sokratis

NIGHT = """# Ημερήσια αναφορά agents · full_research_x

- Κατάσταση run: completed_review_required · ξεκίνησε a

## Αλλαγές από το προηγούμενο run (full_research_w)

- Shortlist Babis: 1233 -> 1231 · μπήκαν 0, βγήκαν 2.
  - βγήκε **WLFC**: έπεσε κάτω από το όριο εξόδου
  - βγήκε **ZTG**: έπεσε κάτω από το όριο εξόδου
- Giannis: 1 εταιρείες άλλαξαν κατηγορία: Avoid For Now -> Speculative Monitor: 1.
  - **CVU** +0.54 (1.08 -> 1.62): forward_pe: missing_data -> passed
- Petros: 17 αποφάσεις άλλαξαν: manual_review -> watch: 9, reject -> watch: 3, watch -> reject: 3, watch -> manual_review: 1.
- Yankos: υποψήφιοι 157 -> 170 · νέοι: AFYA · έφυγαν: ABEV.

## Petros · σύνθεση

- Εξέτασε 5. Αποφάσεις: manual_review: 5.
"""


class ReportSummaryTests(unittest.TestCase):
    def test_a_night_is_said_agent_by_agent(self):
        said = research(NIGHT)
        by = {a["agent"]: a for a in said["agents"]}
        self.assertEqual(said["said"], "Ο Petros άλλαξε γνώμη 17 φορές")
        self.assertEqual((by["Babis"]["said"], by["Babis"]["why"]), ("1.231 εταιρείες", "Βγήκαν οι WLFC, ZTG."))
        self.assertEqual(by["Giannis"]["said"], "1 εταιρεία άλλαξε κατηγορία")
        self.assertEqual(by["Petros"]["why"], "12 σε παρακολούθηση, 3 σε απόρριψη, 1 σε ανθρώπινο έλεγχο, 1 αλλού.")
        self.assertEqual((by["Yankos"]["said"], by["Yankos"]["why"]), ("170 υποψήφιες", "Την προηγούμενη νύχτα 157."))
        self.assertIsNone(by["Periklis"]["said"])  # not written: unknown
        self.assertIn("μελλοντικό P/E: λείπουν στοιχεία → πέρασε", by["Giannis"]["text"])
        self.assertIn("ανθρώπινος έλεγχος: 5", by["Petros"]["text"])

    def test_the_zeros_of_an_unfinished_night_are_not_news(self):
        said = research(NIGHT.replace("completed_review_required", "failed"))
        self.assertEqual(said["said"], "Δεν ολοκληρώθηκε")
        self.assertEqual({a["said"] for a in said["agents"]}, {None})
        self.assertEqual(research("# τίποτα")["said"], "Άγνωστο τι άλλαξε")

    def test_the_other_reports_in_one_phrase(self):
        self.assertEqual(session("x", {"entries": {"total": 28}, "day_result": {"positions": 1}})["said"], "Μπήκαν 28 θέσεις, έκλεισε 1")
        self.assertEqual(session("x", None)["said"], "Άγνωστο πόσες θέσεις μπήκαν, άγνωστο πόσες έκλεισαν")
        self.assertEqual(sokratis("Αποδεδειγμένα για τον ίδιο: κανένα ακόμα.\nΑποδεδειγμένα για τον ίδιο: 2.")["said"], "2 αποδεδειγμένα μαθήματα")
        self.assertEqual(sokratis("Αποδεδειγμένα για τον ίδιο: άγνωστο.")["said"], "Άγνωστο αν κάποιο μάθημα αποδείχθηκε")
        waits = "- Περιμένουν εσένα 3 είδη αποφάσεων: x"
        self.assertEqual((jarvis(waits, True)["said"], jarvis(waits, True)["waits"]), ("Περιμένουν εσένα 3 είδη αποφάσεων", True))
        self.assertEqual((jarvis(waits, False)["said"], jarvis(waits, False)["waits"]), ("Περίμεναν εσένα 3 είδη αποφάσεων", False))
        self.assertTrue(jarvis("", True)["said"].startswith("Άγνωστο"))

    def test_words_not_known_stay_readable(self):
        self.assertEqual(in_greek("AAPL some_new_key κίνδυνος Low πλευρά sell"), "AAPL some new key χαμηλό ρίσκο short")
        self.assertEqual(in_greek("Giannis fundamental tier=Core Watchlist score=8.88. Catalyst direction is not established."),
                         "Ο Giannis: «Στις κορυφαίες», 8.88. Άγνωστη η κατεύθυνση του καταλύτη.")


if __name__ == "__main__":
    unittest.main()
