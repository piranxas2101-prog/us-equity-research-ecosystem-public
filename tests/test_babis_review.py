"""Owner 2026-12-04: Babis's weekend self-review, as Giannis's and Petros's: his membership (bookkeeping and record),
his risk level, his classification desk and the five-year lab. Nothing changes."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import babis_review as br
import jarvis_checks


def write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


class BookkeepingTests(unittest.TestCase):
    def test_shortlist_names_outside_the_membership_and_the_weeks_events(self):
        state = {"members": {"AAA": {"status": "active"}, "BBB": {"status": "active"}, "CCC": {"status": "removed"}},
                 "events": [{"at": "2026-12-01T03:00:00+02:00", "ticker": "CCC", "event": "removed"},
                            {"at": "2026-11-01T03:00:00+02:00", "ticker": "ZZZ", "event": "added"},
                            {"at": "seed_from_babis_shortlist_20261001", "ticker": "AAA", "event": "added"}]}
        shortlist = {"shortlist": [{"ticker": "AAA"}, {"ticker": "DDD"}, {"ticker": "EEE"}]}
        book = br.bookkeeping(state, shortlist, today=date(2026, 12, 5))
        self.assertEqual((book["active_members"], book["shortlist"]), (2, 3))
        self.assertEqual(book["shortlist_not_members"], 2)
        self.assertEqual((book["added_7d"], book["removed_7d"]), (0, 1))
        self.assertIsNone(br.bookkeeping(None, shortlist, today=date(2026, 12, 5))["active_members"])


class RecordTests(unittest.TestCase):
    def test_members_against_eligible_non_members_and_risk_levels(self):
        days = pd.bdate_range("2026-11-02", periods=br.HORIZON + 3)
        spy = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days)
        up = pd.DataFrame({"Open": 10.0, "Close": 11.0}, index=days)
        down = pd.DataFrame({"Open": 10.0, "Close": 9.0}, index=days)
        frames = {"SPY": spy}
        frames.update({f"M{k}": up for k in range(40)})
        frames.update({f"N{k}": down for k in range(40)})
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            art = runs / "full_research_20261102_010000" / "artifacts"
            write(art / "universe_eligibility_latest.json", {"eligible_symbols": list(frames)[1:]})
            write(art / "babis_shortlist_latest.json", {"shortlist": [{"ticker": f"M{k}"} for k in range(40)]})
            write(art / "giannis_rule_based_latest.json", {"results": [
                {"ticker": f"M{k}", "risk_level": ("Low", "Medium", "High")[k % 3]} for k in range(40)]})
            record = br.membership_record(runs, frames.get, lookback=5)
            risk = br.risk_record(runs, frames.get, lookback=5)
        self.assertEqual(record["sessions"], 1)
        self.assertAlmostEqual(record["member_minus_non_member"], 20.0)
        self.assertEqual(set(risk["medians"]), {"Low", "Medium", "High"})
        self.assertEqual(risk["sessions"], 1)

    def test_the_shadow_risk_level_is_measured_from_the_archived_shortlist(self):
        # Babis review 2026-12-12: Low minus Unknown, judged at SHADOW_MIN_SESSIONS; runs without the field are unknown
        days = pd.bdate_range("2026-12-14", periods=br.HORIZON + 3)
        frames = {"SPY": pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days),
                  "UP": pd.DataFrame({"Open": 10.0, "Close": 11.0}, index=days),
                  "DOWN": pd.DataFrame({"Open": 10.0, "Close": 9.0}, index=days)}
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            write(runs / "full_research_20261211_010000" / "artifacts" / "babis_shortlist_latest.json",
                  {"shortlist": [{"ticker": "UP", "risk_level": "Low"}]})          # before the shadow field
            self.assertIsNone(br.shadow_risk_record(runs, frames.get))
            write(runs / "full_research_20261214_010000" / "artifacts" / "babis_shortlist_latest.json",
                  {"shortlist": [{"ticker": "UP", "risk_level_shadow": "Low"},
                                 {"ticker": "DOWN", "risk_level_shadow": "Unknown"}]})
            shadow = br.shadow_risk_record(runs, frames.get)
        self.assertEqual((shadow["sessions"], shadow["sessions_with_both"]), (1, 1))
        self.assertAlmostEqual(shadow["low_minus_unknown"], 20.0)
        self.assertEqual(shadow["verdict"], "collecting")                        # 1 < 20 sessions
        review = br.build(book={}, record=None, risk=None, desk=None, lab=None, history=[], today=date(2026, 12, 19),
                          shadow=shadow)
        self.assertEqual((review["verdict"], review["would_adopt"]), ("learning", []))
        self.assertIn("Unknown", br.render(review))


class ReviewTests(unittest.TestCase):
    def test_review_sentences_and_nothing_adopted(self):
        lab = {"babis": {"membership": {"member_vs_band": {"60": {"spread_pct": 1.19}}},
                         "flags": {"high_debt_to_equity": {"60": {"spread_pct": -2.15, "ci95_pct": [-3.1, -1.03]}},
                                   "negative_ocf": {"60": {"spread_pct": 5.38, "ci95_pct": [2.11, 7.75]}}}}}
        book = {"active_members": 925, "shortlist": 1229, "shortlist_not_members": 309, "added_7d": 0, "removed_7d": 3}
        record = {"sessions": 20, "member_minus_non_member": 2.2, "member_median": 0.9, "non_member_median": -1.3}
        risk = {"sessions": 20, "medians": {"Low": 0.8, "Medium": 0.7, "High": -3.5}}
        review = br.build(book=book, record=record, risk=risk, desk={"open": 62}, lab=lab, history=[],
                          today=date(2026, 12, 5))
        text = " ".join(review["self_critique"])
        self.assertIn("309", text)               # names outside the membership
        self.assertIn("χρέος", text)             # the reversed debt/equity flag
        self.assertIn("Medium", text)            # Medium no worse than Low this season
        self.assertEqual(review["to_propose"][0]["flag"], "high_debt_to_equity")
        self.assertEqual((review["verdict"], review["would_adopt"]), ("learning", []))
        self.assertEqual(review["weeks_without_additions"], 1)
        self.assertFalse(review["active_decisions_changed"])
        self.assertIn("Babis", br.render(review))
        self.assertIn("στα πέντε χρόνια: άγνωστο", text)  # review 2026-12-04: no lab number, no five-year claim

    def test_the_five_year_clause_is_read_from_the_lab(self):
        risk = {"sessions": 20, "medians": {"Low": 0.8, "Medium": 0.7, "High": -3.5}}
        book = {"added_7d": 1}

        def critique(low_vs_medium):
            lab = {"babis": {"low_vs_medium": {"60": low_vs_medium}}}
            return " ".join(br.build(book=book, record=None, risk=risk, desk=None, lab=lab, history=[],
                                     today=date(2026, 12, 5))["self_critique"])
        self.assertIn("οι Low πήγαν καλύτερα (+3.40%", critique({"spread_pct": 3.4, "ci95_pct": [1.2, 5.6]}))
        self.assertIn("ούτε στα πέντε χρόνια", critique({"spread_pct": 0.4, "ci95_pct": [-1.0, 1.8]}))

    def test_unknown_stays_unknown_and_history_counts_weeks(self):
        empty = br.build(book=br.bookkeeping(None, None, today=date(2026, 12, 5)), record=None, risk=None, desk=None,
                         lab=None, history=[], today=date(2026, 12, 5))
        self.assertIn("άγνωστο", br.render(empty))
        self.assertEqual(empty["weeks_without_additions"], 0)  # unknown additions are not "none"
        history = [{"date": "2026-11-28", "added_7d": 0}, {"date": "2026-11-21", "added_7d": 0},
                   {"date": "2026-11-14", "added_7d": 2}]
        review = br.build(book={"added_7d": 0}, record=None, risk=None, desk=None, lab=None, history=history,
                          today=date(2026, 12, 5))
        self.assertEqual(review["weeks_without_additions"], 3)


class WiringTests(unittest.TestCase):
    def test_jarvis_runs_it_every_weekend(self):
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1]
                                                                   / "jarvis_checks.json")}
        check = checks["babis_weekly_review"]
        self.assertEqual(check["due"], {"kind": "weekly"})
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["babis_review.py"])
        self.assertEqual(check["waiting_values"], ["learning"])


if __name__ == "__main__":
    unittest.main()
