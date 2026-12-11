"""Which of Miltos's checks held an entry back (owner 2026-12-10, PRE_RUN_BREAKOUT_CONFIRMATION_REVIEW s.5 C).

1. The ledger keeps Miltos's last view of every approved idea (``miltos_confirmation``): trades and ideas that did
   not enter. A record without any Miltos view keeps it unknown (None), never an empty pass.
2. The simulation says what its old entry rule is (``entry_rule = "trigger_only"``, results unchanged) and replays
   beside it the trigger, participation and momentum checks on SIP 15-minute bars (``miltos_checks``), with the
   checks that held a triggered bar back. The real-time "still holding" check is not replayed and says so.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

import paper_simulation as sim
import paper_trade_ledger as ledger
from tests.test_paper_learning import SESSION, session_files, write

OPEN_UTC = datetime(2026, 10, 15, 13, 30, tzinfo=timezone.utc)  # 09:30 New York
PREVIOUS_OPEN_UTC = datetime(2026, 10, 14, 13, 30, tzinfo=timezone.utc)


def sip_day(start: datetime, rows: list[tuple[float, float, float, float, float]]) -> list[dict]:
    return [{"t": (start + timedelta(minutes=15 * i)).isoformat().replace("+00:00", "Z"), "o": o, "h": h, "l": low,
             "c": c, "v": v, "feed": "sip"} for i, (o, h, low, c, v) in enumerate(rows)]


def with_iex(sip: list[dict]) -> list[dict]:
    """The same session as the IEX feed returns it too (the old rule's bars): no ``feed`` tag, no volume."""
    return sip + [{k: v for k, v in bar.items() if k not in ("feed", "v")} for bar in sip]


def previous_session(volume: float = 1000.0) -> list[dict]:
    # 26 quiet bars drifting up, so RSI on the 15-minute closes is above 50 and the volume average is known
    return sip_day(PREVIOUS_OPEN_UTC, [(99 + i * 0.02, 99.1 + i * 0.02, 98.9 + i * 0.02, 99.05 + i * 0.02, volume)
                                       for i in range(26)])


class LedgerKeepsMiltosViewTests(unittest.TestCase):
    def test_trades_and_ideas_not_entered_carry_miltos_last_view_and_none_without_one(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            session_files(out)
            report = json.loads((out / "yankos_paper_trades_latest.json").read_text(encoding="utf-8"))
            waiting = {"entry_status": "waiting_confirmation", "entry_trigger_confirmed": False,
                       "entry_trigger_reason": "KARO long waiting: participation failed (volume 0.6x)",
                       "entry_timeframe": "15Min", "latest_bar": {"t": "2026-10-15T19:30:00Z", "c": 10.0},
                       "confirmation_checks": {"trigger": True, "trigger_feed": "sip", "participation": False,
                                               "momentum": True, "holding_now": None, "volume_x_average": 0.6,
                                               "volume_x_last_bars": 0.6, "volume_x_same_slot": 1.1,
                                               "rsi14_15m": 58.2, "iex_minutes": [1, 2, 3]}}
            confirmed = {"entry_status": "entry_confirmed", "entry_trigger_confirmed": True,
                         "entry_trigger_reason": "PGY long confirmed", "miltos_activated_at": "2026-10-15T17:46:00+03:00",
                         "confirmation_checks": {"trigger": True, "participation": True, "momentum": True,
                                                 "holding_now": True, "volume_x_average": 1.4}}
            for opening in report["openings"]:
                if opening["ticker"] == "KARO":
                    opening.update(waiting)
                if opening["ticker"] == "PGY":
                    opening.update(confirmed)
            write(out, "yankos_paper_trades_latest.json", report)
            records = {(r["kind"], r["ticker"]): r for r in ledger.build_records(out, SESSION, orders=lambda day: [])}

            karo = records[("approved_not_entered", "KARO")]["miltos_confirmation"]
            self.assertEqual((karo["status"], karo["confirmed"]), ("waiting_confirmation", False))
            self.assertEqual((karo["failed"], karo["unknown"]), (["participation"], ["holding_now"]))
            self.assertEqual((karo["checks"]["volume_x_last_bars"], karo["checks"]["volume_x_same_slot"]), (0.6, 1.1))
            self.assertEqual(karo["latest_bar_t"], "2026-10-15T19:30:00Z")
            self.assertNotIn("iex_minutes", karo["checks"])  # only the decision's values, not raw minutes

            pgy = records[("trade", "PGY")]["miltos_confirmation"]
            self.assertEqual((pgy["confirmed"], pgy["failed"], pgy["unknown"]), (True, [], []))
            self.assertEqual(pgy["activated_at"], "2026-10-15T17:46:00+03:00")
            self.assertIsNone(records[("trade", "ASND")]["miltos_confirmation"])  # no Miltos view: unknown

    def test_a_market_mood_wait_is_kept_as_such(self):
        view = ledger.miltos_confirmation({"entry_status": "waiting_confirmation", "entry_trigger_confirmed": False,
                                           "entry_trigger_reason": "The market is against this long now",
                                           "confirmation_checks": {"market_mood": False}})
        self.assertEqual(view["failed"], ["market_mood"])
        self.assertTrue(view["judged_by_miltos"])

    def test_a_swing_long_entered_at_the_open_is_not_counted_as_a_miltos_confirmation(self):
        # RULES_REVIEW s.33: from 2026-12-21 swing longs enter at the open without Miltos
        view = ledger.miltos_confirmation({"entry_mode": "open", "entry_status": "entry_at_open",
                                           "entry_trigger_confirmed": True})
        self.assertEqual(view["status"], "entry_at_open")
        self.assertEqual(view["entry_mode"], "open")
        self.assertFalse(view["judged_by_miltos"])
        self.assertIsNone(view["confirmed"])  # not his confirmation: unknown, never True
        self.assertEqual((view["checks"], view["failed"], view["unknown"]), ({}, [], []))
        self.assertIsNone(view["waited_on_market_mood"])  # a record before the flag: unknown, never False
        self.assertIsNone(view["market_move_atr"])  # a record before the move was kept: unknown, never 0

    def test_an_entry_at_the_open_that_waited_on_the_market_says_so(self):
        # owner 2026-12-11: the entry at the open keeps the market rule; whether it waited is kept, so the rule's
        # cost or gain can be measured - it is still not Miltos's candle confirmation
        waited = ledger.miltos_confirmation({"entry_mode": "open", "entry_status": "entry_at_open",
                                             "entry_trigger_confirmed": True, "waited_on_market_mood": True,
                                             "confirmation_checks": {"market_mood": False},
                                             "miltos_activated_at": "2026-12-21T17:10:00+02:00"})
        self.assertEqual((waited["judged_by_miltos"], waited["waited_on_market_mood"]), (False, True))
        self.assertEqual(waited["activated_at"], "2026-12-21T17:10:00+02:00")
        went = ledger.miltos_confirmation({"entry_mode": "open", "entry_status": "entry_at_open",
                                           "waited_on_market_mood": False})
        self.assertIs(went["waited_on_market_mood"], False)

    def test_the_spy_move_the_market_rule_saw_is_kept_and_unknown_stays_unknown(self):
        # owner 2026-12-11 ("ναι, να γράφεται και η τιμή του SPY"): "unknown" told apart from "fine"
        fine = ledger.miltos_confirmation({"entry_mode": "open", "entry_status": "entry_at_open",
                                           "waited_on_market_mood": False, "market_move_atr": -0.7})
        self.assertEqual(fine["market_move_atr"], -0.7)
        unknown = ledger.miltos_confirmation({"entry_mode": "open", "entry_status": "entry_at_open",
                                              "waited_on_market_mood": False, "market_move_atr": None})
        self.assertIsNone(unknown["market_move_atr"])
        sent = ledger.miltos_confirmation({"entry_mode": "open", "entry_status": "entry_at_open",
                                           "waited_on_market_mood": True, "market_move_atr": -2.3,
                                           "market_move_atr_at_send": -0.9})
        self.assertEqual((sent["market_move_atr"], sent["market_move_atr_at_send"]), (-2.3, -0.9))
        odd = ledger.miltos_confirmation({"entry_mode": "open", "entry_status": "entry_at_open",
                                          "market_move_atr": "n/a", "market_move_atr_at_send": float("nan")})
        self.assertEqual((odd["market_move_atr"], odd["market_move_atr_at_send"]), (None, None))


class SimulationReplaysMiltosChecksTests(unittest.TestCase):
    def test_the_old_rule_is_labelled_and_its_result_unchanged_by_the_sip_bars(self):
        iex = [{"t": (OPEN_UTC + timedelta(minutes=15 * i)).isoformat().replace("+00:00", "Z"),
                "o": o, "h": h, "l": low, "c": c} for i, (o, h, low, c) in
               enumerate([(100, 101, 99, 100), (100, 102, 99.5, 101.5), (101.5, 108, 101, 107.5)])]
        without = sim.simulate(iex, SESSION, "long")
        with_sip = sim.simulate(iex + previous_session(), SESSION, "long")
        self.assertEqual(with_sip["entry_rule"], "trigger_only")
        for key in ("entered", "entry_price", "entry_at", "result_pct", "forced_result_pct", "bars"):
            self.assertEqual(with_sip[key], without[key])
        self.assertIsNone(without["miltos_checks"])  # no SIP bars: the replay is unknown, not "not entered"
        self.assertEqual(sim.spy_session(iex + previous_session(), SESSION), sim.spy_session(iex, SESSION))

    def test_a_triggered_bar_on_thin_volume_waits_and_a_heavy_one_enters(self):
        today = sip_day(OPEN_UTC, [
            (100.0, 100.2, 99.9, 100.1, 3000),   # 09:30 opening bar, heavy
            (100.1, 100.6, 100.0, 100.5, 400),   # 09:45 breaks the previous high on thin volume -> waits
            (100.5, 100.6, 100.3, 100.4, 300),   # 10:00 no trigger
            (100.4, 101.0, 100.4, 100.9, 2500),  # 10:15 breaks with volume -> enters at 100.9
            (100.9, 101.2, 100.8, 101.0, 900)])
        result = sim.simulate(previous_session() + with_iex(today), SESSION, "long")
        checks = result["miltos_checks"]
        self.assertTrue(checks["entered"])
        self.assertEqual(checks["entry_price"], 100.9)
        self.assertEqual(checks["entry_at"], "2026-10-15T10:15:00-04:00")
        self.assertEqual(checks["first_trigger_at"], "2026-10-15T09:45:00-04:00")
        self.assertEqual(checks["waited_on"], {"participation": 1})
        self.assertEqual(checks["holding_now"], "not_replayed")
        self.assertEqual(checks["result_pct"], round((101.0 / 100.9 - 1) * 100, 3))

    def test_without_enough_history_the_checks_are_unknown_and_nothing_enters(self):
        today = sip_day(OPEN_UTC, [(100, 100.2, 99.9, 100.1, 3000), (100.1, 100.6, 100.0, 100.5, 4000),
                                   (100.5, 101.0, 100.4, 100.9, 5000)])
        checks = sim.simulate(with_iex(today), SESSION, "long")["miltos_checks"]
        self.assertFalse(checks["entered"])
        self.assertEqual(checks["waited_on"], {"participation_unknown": 2, "momentum_unknown": 2})

    def test_too_few_sip_bars_today_is_unknown(self):
        self.assertIsNone(sim.miltos_replay(previous_session(), SESSION, "long", stop=0.03, take=0.06))


class SipReadTests(unittest.TestCase):
    def test_the_sip_window_starts_days_before_and_ends_16_minutes_ago(self):
        ten_past_close = datetime(2026, 10, 15, 20, 10, tzinfo=timezone.utc)
        self.assertEqual(sim.sip_window(SESSION, ten_past_close), ("2026-10-08T13:00:00Z", "2026-10-15T19:54:00Z"))
        self.assertEqual(sim.sip_window(SESSION, datetime(2026, 10, 16, 3, 0, tzinfo=timezone.utc))[1],
                         "2026-10-15T21:00:00Z")
        self.assertIsNone(sim.sip_window(SESSION, datetime(2026, 10, 15, 13, 10, tzinfo=timezone.utc)))

    def test_a_failed_sip_read_keeps_the_iex_bars_and_tags_sip_bars(self):
        from unittest import mock
        import io

        iex_bar = {"t": "2026-10-15T13:30:00Z", "o": 1, "h": 1, "l": 1, "c": 1}

        def answer(fail_sip: bool):
            def urlopen(req, timeout=None):
                if "feed=sip" in req.full_url:
                    if fail_sip:
                        raise OSError("subscription does not permit querying recent SIP data")
                    return io.BytesIO(json.dumps({"bars": {"AAA": [dict(iex_bar, v=5)]}}).encode())
                return io.BytesIO(json.dumps({"bars": {"AAA": [iex_bar]}}).encode())
            return urlopen

        fetch = sim.alpaca_bars("key", "secret")
        with mock.patch("urllib.request.urlopen", answer(True)):
            self.assertEqual(fetch(["AAA"], SESSION), {"AAA": [iex_bar]})
        with mock.patch("urllib.request.urlopen", answer(False)):
            self.assertEqual([b.get("feed") for b in fetch(["AAA"], SESSION)["AAA"]], [None, "sip"])


if __name__ == "__main__":
    unittest.main()
