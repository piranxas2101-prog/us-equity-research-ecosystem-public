"""Owner 2026-12-14: exposure, direction and sector limits on Koulis's approvals, in shadow only."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import jarvis_checks
import koulis_limits_shadow as kl


def night(intents, *, long=0.0, short=0.0, portfolio=100_000.0):
    return {"session": "2026-12-15", "held_long": long, "held_short": short, "portfolio_value": portfolio,
            "intents": intents}


def intent(ticker, direction="long", sector="Technology", notional=250.0):
    return {"agent": "yankos", "ticker": ticker, "playbook": "p", "direction": direction, "notional": notional,
            "sector": sector}


def stats(n, value, start="2026-12-15"):
    return [{"session": d.date().isoformat(), **{limit: value + (0.2 if k % 2 else -0.2) for limit in kl.LIMITS}}
            for k, d in enumerate(pd.bdate_range(start, periods=n))]


class LimitTests(unittest.TestCase):
    def cut(self, limit, book):
        return [i["ticker"] for i, out in zip(book["intents"], kl.would_cut(book)[limit]) if out]

    def test_total_exposure_counts_what_is_held_and_what_was_kept_before(self):
        book = night([intent("A"), intent("B"), intent("C", "short")], long=79_500.0)
        self.assertEqual(self.cut("exposure", book), ["C"])

    def test_one_direction_only_cuts_that_direction(self):
        book = night([intent("A"), intent("S", "short"), intent("B")], long=20_000.0, short=1_000.0)
        self.assertEqual(self.cut("direction", book), ["A", "B"])

    def test_a_small_book_has_no_direction_limit(self):
        self.assertEqual(self.cut("direction", night([intent("A")])), [])

    def test_a_sector_takes_at_most_its_share_of_the_days_approvals(self):
        day = [intent(f"T{k}") for k in range(5)] + [intent(f"H{k}", sector="Healthcare") for k in range(3)]
        day += [intent("U1", sector=None), intent("U2", sector=None)]
        self.assertEqual(self.cut("sector", night(day)), ["T3", "T4"])  # 30% of 10 = 3; unknown sector is not judged

    def test_unknown_account_numbers_are_not_judged(self):
        for field in ("portfolio_value", "held_long", "held_short"):
            cuts = kl.would_cut({**night([intent("A")], long=99_000.0), field: None})
            self.assertEqual((cuts["exposure"], cuts["direction"], cuts["sector"]), (None, None, [False]))


    def test_an_unknown_size_is_never_counted_as_zero(self):
        cuts = kl.would_cut(night([intent("A"), intent("B", notional=None)], long=90_000.0))
        self.assertEqual(cuts, {"exposure": None, "direction": None, "sector": None})


class CaptureTests(unittest.TestCase):
    def files(self, root, *, preflight_at="2026-12-15T16:35:00+02:00", session="2026-12-15"):
        out = root / "output"
        out.mkdir(exist_ok=True)
        (out / "koulis_order_intents_latest.json").write_text(json.dumps({"session_date": session, "approved_intents": [
            {"agent": "yankos", "ticker": "AAA", "playbook_name": "p", "trade_direction": "long", "notional_usd": 250.0}]}),
            encoding="utf-8")
        (out / "alpaca_preflight_latest.json").write_text(json.dumps({"run_timestamp": preflight_at, "snapshot_before": {
            "account": {"portfolio_value": "100000"},
            "positions": [{"side": "long", "market_value": "900"}, {"side": "short", "market_value": "-300"}]}}),
            encoding="utf-8")

    def test_keeps_the_session_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.files(root)
            kept = kl.capture(root)["2026-12-15"]
            self.assertEqual((kept["held_long"], kept["held_short"], kept["portfolio_value"]), (900.0, 300.0, 100000.0))
            self.files(root, preflight_at="2026-12-16T16:35:00+02:00")  # the next day's account, same approvals
            self.assertEqual(kl.capture(root)["2026-12-15"], kept)

    def test_another_days_preflight_is_unknown_never_borrowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.files(Path(tmp), preflight_at="2026-12-14T16:35:00+02:00")
            kept = kl.capture(Path(tmp))["2026-12-15"]
        self.assertEqual((kept["held_long"], kept["portfolio_value"]), (None, None))

    def test_no_files_no_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(kl.capture(Path(tmp)), {})


class JudgeTests(unittest.TestCase):
    def test_one_limit_is_enough_and_is_named(self):
        rows = [{**s, "exposure": 0.0, "direction": None} for s in stats(kl.JUDGE_AT, 2.0)]
        result = kl.judge(rows)
        self.assertEqual((result["verdict"], result["judged"]["passed"]), ("collecting", ["sector"]))
        result = kl.judge(rows, today=kl.DEADLINE)  # a limit without its sample waits for the deadline
        self.assertEqual((result["verdict"], result["limits"]["direction"]["verdict"]), (kl.PASSED, kl.INSUFFICIENT))

    def test_no_gain_and_sessions_before_the_start(self):
        self.assertEqual(kl.judge(stats(kl.JUDGE_AT, 0.2))["verdict"], kl.NO_GAIN)
        self.assertEqual(kl.judge(stats(60, 3.0, start="2026-09-01"))["limits"]["sector"]["sessions"], 0)
        self.assertEqual(kl.judge([], today=kl.DEADLINE)["verdict"], kl.INSUFFICIENT)

    def test_difference_is_kept_minus_cut(self):
        book = night([intent(f"T{k}") for k in range(8)])
        def key(ticker):
            return "2026-12-15", "yankos", ticker, "p", "long"

        returns = {key(f"T{k}"): (1.0 if k < 2 else -1.0) for k in range(8)}
        self.assertEqual(kl.session_stats([book], returns)[0]["sector"], None)  # only 2 kept: too few
        self.assertEqual(kl.session_stats([night([intent(f"T{k}") for k in range(20)])], {
            key(f"T{k}"): (1.0 if k < 6 else -1.0) for k in range(20)})[0]["sector"], 2.0)


class WiringTests(unittest.TestCase):
    def test_jarvis_raises_every_final_verdict(self):
        check = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1] / "jarvis_checks.json")}[
            "koulis_limits_shadow"]
        self.assertEqual(check["ready_values"], [kl.PASSED, kl.NO_GAIN, kl.INSUFFICIENT])
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["koulis_limits_shadow.py"])


if __name__ == "__main__":
    unittest.main()
