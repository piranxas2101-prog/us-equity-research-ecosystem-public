"""Owner 2026-12-04: a shadow measurement's first final verdict is locked; later data never change it."""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import profit_lock_shadow as pls
import reentry_shadow as rs
import shadow_verdict_lock as vl

AT = datetime(2027, 1, 5, 12, tzinfo=timezone.utc)
FINAL = ("pass", "no clear gain", "deadline_insufficient")


def spread(n: int, diff: float, days: int = 10) -> list[dict]:
    sessions = pd.bdate_range("2026-12-07", periods=days)
    return [{"arm": "quarter_flip", "agent": "yankos", "symbol": "AAA", "profit_atr": 1.5, "status": "known",
             "exit_session": sessions[i % days].date().isoformat(), "mature": True, "held_pct": 1.0,
             "exit_minus_held_pct": diff + (0.2 if i % 2 else -0.2)} for i in range(n)]


class LockTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_collecting_is_never_locked_the_first_final_verdict_is_kept(self) -> None:
        out = vl.apply(self.root, "k", "collecting", None, final=FINAL, deadline="2027-02-26")
        self.assertEqual((out["verdict"], out["lock"]), ("collecting", None))
        self.assertEqual(vl.load(self.root), {})
        first = vl.apply(self.root, "k", "pass", {"n": 30}, final=FINAL, deadline="2027-02-26", now=AT)
        self.assertEqual(first["lock"], {"locked_at": "2027-01-05T12:00:00+00:00", "deadline": "2027-02-26"})
        later = vl.apply(self.root, "k", "no clear gain", {"n": 31}, final=FINAL, deadline="2027-02-26")
        self.assertEqual((later["verdict"], later["judged"], later["today"]), ("pass", {"n": 30}, "no clear gain"))

    def test_an_extension_reopens_only_a_deadline_verdict(self) -> None:
        vl.apply(self.root, "d", "deadline_insufficient", None, final=FINAL, deadline="2027-02-26")
        same = vl.apply(self.root, "d", "collecting", None, final=FINAL, deadline="2027-02-26")
        self.assertEqual(same["verdict"], "deadline_insufficient")
        extended = vl.apply(self.root, "d", "collecting", None, final=FINAL, deadline="2027-05-28")
        self.assertEqual((extended["verdict"], extended["lock"]), ("collecting", None))
        vl.apply(self.root, "p", "pass", {"n": 30}, final=FINAL, deadline="2027-02-26")
        self.assertEqual(vl.apply(self.root, "p", "collecting", None, final=FINAL, deadline="2027-05-28")["verdict"],
                         "pass")  # a pass or a no stays: re-judging it is the owner's call

    def test_a_dry_run_reads_the_lock_but_never_writes_one(self) -> None:
        out = vl.apply(self.root, "k", "pass", {"n": 30}, final=FINAL, deadline="x", write=False)
        self.assertEqual((out["verdict"], out["lock"]), ("pass", None))
        self.assertFalse((self.root / vl.STORE).exists())

    def test_profit_lock_keeps_its_first_verdict_per_arm(self) -> None:
        passed = pls.lock_verdicts(self.root, pls.evaluate(spread(30, 2.0), 0.5, today=date(2027, 1, 5)))
        self.assertEqual(passed["verdict"], pls.PASSED)
        # an event with an earlier date becomes known later and would turn the sample: the verdict stays
        late = spread(30, 2.0) + [{**spread(1, -400.0)[0], "exit_session": "2026-12-07"}]
        again = pls.lock_verdicts(self.root, pls.evaluate(late, 0.5, today=date(2027, 1, 6)))
        arm = again["arms"]["quarter_flip"]
        self.assertEqual((again["verdict"], arm["verdict_today"]), (pls.PASSED, "no clear gain"))
        self.assertEqual(pls.proposal(again)[0]["support"], 30)  # the lesson carries the locked sample
        self.assertIn("κλειδωμένη", pls.render(again))
        self.assertIsNone(again["arms"]["flip_in_profit"]["lock"])  # an arm still collecting is not locked

    def test_reentry_keeps_its_first_verdict(self) -> None:
        judged = {"known": 30, "mean_excess_pct": 1.2, "ci_95": [0.2, 2.1], "through": "2027-01-04"}
        first = rs.lock_verdict(self.root, {"verdict": "re-entry would have helped", "judged": judged})
        self.assertEqual(first["lock"]["deadline"], rs.DEADLINE.isoformat())
        later = rs.lock_verdict(self.root, {"verdict": "no clear gain", "judged": {**judged, "known": 31}})
        self.assertEqual((later["verdict"], later["judged"]["known"], later["verdict_today"]),
                         ("re-entry would have helped", 30, "no clear gain"))


if __name__ == "__main__":
    unittest.main()
