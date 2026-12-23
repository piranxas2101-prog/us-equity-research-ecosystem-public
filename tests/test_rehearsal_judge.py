"""The rehearsal's judge and its start conditions: a rehearsal is worth something only if it fails when it should."""
from __future__ import annotations

import copy
from datetime import date, datetime
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from rehearsal import run

DAY = date(2026, 12, 24)  # closes at 13:00 New York, 20:00 Athens


def order(symbol: str, side: str, at: str, status: str = "filled", qty: float = 2.0) -> dict:
    moment = datetime.fromisoformat(f"2026-12-24T{at}:00").replace(tzinfo=run.NY)
    return {"symbol": symbol, "side": side, "submitted_at": moment.isoformat(), "status": status,
            "filled_qty": str(qty) if status == "filled" else "0"}


def good() -> tuple[run.Plan, dict]:
    plan = run.Plan(DAY, "run_x", trends={"NEW": 1, "SHORT": -1}, held={"DROP": 5.0, "KEEP": 3.0}, dropping="DROP",
                    leftover="LEFT")
    log = ("2026-12-24T20:10:00 Session report...\n2026-12-24T20:12:00 Ledger exit 0, evaluation exit 0.\n"
           "2026-12-24T20:15:00 Jarvis ended with exit code 0.\n")
    return plan, {
        "ended": True, "exit_code": 0, "lock_held": True, "minutes": 9, "log": log, "requests": [{"method": "GET"}],
        "orders": [order("LEFT", "sell", "09:05", qty=3), order("NEW", "buy", "10:07"), order("DROP", "sell", "11:02", qty=5),
                   order("NEW", "sell", "12:55")],
        "positions": {"KEEP": 3.0}, "registry": ["KEEP"], "approved": ["NEW", "SHORT"], "report_date": "2026-12-24",
        "notices": [], "guard": ["news_watch.py\tnetwork: https://feeds.example"]}


class JudgeTests(unittest.TestCase):
    def failed(self, change=None, scenario: str = "early_close") -> list[str]:
        plan, seen = good()
        seen = copy.deepcopy(seen)
        if change:
            change(seen)
        return [name for name, ok, _ in run.judge(scenario, plan, seen) if not ok]

    def test_a_good_day_passes(self):
        self.assertEqual(self.failed(), [])

    def test_each_fault_is_found(self):
        faults = {
            "No order was sent after the close": lambda s: s["orders"].append(order("NEW", "buy", "13:05")),
            "Every entry had Koulis's approval": lambda s: s.update(approved=["SHORT"]),
            "Traders or Miltos opened at least one position": lambda s: s["orders"].pop(1),
            "Every entry was sent from 09:35 to the close": lambda s: s["orders"].append(order("NEW", "buy", "09:31")),
            "The falling position was closed, once, within 10 minutes":
                lambda s: s["orders"].__setitem__(2, order("DROP", "sell", "11:20")),
            "The falling position and the leftover are gone": lambda s: s["positions"].update(DROP=5.0),
            "The leftover was sent to close before the open and filled at it":
                lambda s: s["orders"].__setitem__(0, order("LEFT", "sell", "09:05", "accepted")),
            "No position was left that nobody watches": lambda s: s["positions"].update(NEW=2.0),
            "The other held positions stayed open, with the same shares": lambda s: s["positions"].update(KEEP=1.0),
            "The report came ten minutes after the close":
                lambda s: s.update(log=s["log"].replace("20:10:00 Session", "23:10:00 Session")),
            "The report is of the rehearsed day": lambda s: s.update(report_date="2026-12-23"),
            "Ledger and evaluation ended well": lambda s: s.update(log=s["log"].replace("Ledger exit 0", "Ledger exit 1")),
            "Nothing tried to write in the live folder or start another program":
                lambda s: s["guard"].append("x.py\twrite in the live folder: a.json"),
            "The session ended by itself, without an error": lambda s: s.update(exit_code=1),
            "The session held its lock while it ran": lambda s: s.update(lock_held=False),
            "The fake broker understood every request": lambda s: s["requests"].append({"fault": "KeyError"}),
        }
        for name, change in faults.items():
            with self.subTest(name=name):
                self.assertIn(name, self.failed(change))

    def test_an_order_nobody_planned_is_found(self):
        # code review 2026-12-16 (J1): none of these was seen by any check
        wrong = {"a buy of a stock to be shorted": order("SHORT", "buy", "10:10"),
                 "a stock nobody proposed": order("OTHER", "buy", "10:10"),
                 "more of a held position": order("KEEP", "buy", "10:10"),
                 "a second close that opens a short": order("DROP", "sell", "11:03", qty=5),
                 "a second entry": order("NEW", "buy", "10:20"),
                 "a close larger than the entry": order("NEW", "sell", "12:56", qty=9)}
        for what, extra in wrong.items():
            with self.subTest(what=what):
                self.assertIn("Every order opened a proposed position or closed an open one",
                              self.failed(lambda s, extra=extra: s["orders"].append(extra)))

    def test_only_the_approved_list_counts_as_approval(self):
        self.assertEqual(run.approved({"blocked_intents": [{"ticker": "NO"}], "approved_intents": [{"ticker": "YES"}]}),
                         ["YES"])
        with self.assertRaises(KeyError):
            run.approved({"blocked_intents": []})

    def test_a_holiday_must_ask_the_broker_nothing(self):
        self.assertIn("The broker was not asked anything", self.failed(scenario="holiday"))


    def test_a_broken_registry_must_close_nothing_and_tell_the_owner(self):
        def quiet(seen):
            seen.update(orders=[], registry=[], positions={"DROP": 5.0, "KEEP": 3.0, "LEFT": 3.0},
                        notices=["2026-12-16T16:05:00\tPaper trading: PROSOCHI\tO proinos elegchos"])
            seen["log"] += "2026-12-24T16:55:00 Watching the positions already open (x)\n"
        self.assertEqual(self.failed(quiet, "broken_registry"), [])
        wrong = self.failed(lambda s: None, "broken_registry")
        self.assertEqual(len(wrong), 5, wrong)

    def test_stopped_orders_must_open_nothing_and_still_watch(self):
        def stopped(seen):
            seen["orders"] = [o for o in seen["orders"] if o["symbol"] != "NEW"]
            seen["notices"] = ["2026-12-24T16:36:00\tPaper trading: PROSOCHI\tOi nees entoles stamatisan (exit 1)."]
        self.assertEqual(self.failed(stopped, "orders_stopped"), [])
        self.assertIn("No new position was opened", self.failed(None, "orders_stopped"))

    def test_after_a_restart_no_new_position_may_open(self):
        def again(seen):
            seen["log"] += "2026-12-24T19:01:00 Today's orders began at x; resuming without new orders.\n"
        self.assertEqual(self.failed(again, "restart"), [])
        late = lambda s: (again(s), s["orders"].__setitem__(1, order("NEW", "buy", "12:20")))  # noqa: E731
        self.assertIn("No new position was opened after the restart", self.failed(late, "restart"))


class LeftoverTests(unittest.TestCase):
    def test_the_leftover_is_a_stock_no_trader_proposes(self):
        # rehearsal 2026-12-22: "A" was both the leftover and an approved candidate, so its later buy looked unplanned
        boards = {"yankos": {"results": [{"ticker": "A", "signal_verdict": "candidate"}, {"ticker": "B", "signal_verdict": "watch"}]},
                  "periklis": {"results": [{"ticker": "AA", "signal_verdict": "reject"}]}}
        self.assertEqual(run.quiet_tickers(boards, taken={"AA"}), ["B"])


class StartTests(unittest.TestCase):
    def reason(self, when: str, *processes: str, lock: Path = Path("missing.lock")) -> str | None:
        return run.not_now(datetime.fromisoformat(when).replace(tzinfo=ZoneInfo("Europe/Athens")), list(processes), lock)

    def test_never_beside_the_real_session(self):
        self.assertIsNone(self.reason("2026-12-16 11:00", "python.exe daily_pipeline.py run"))
        self.assertIsNone(self.reason("2026-12-20 18:00"))  # Sunday
        self.assertIn("15:00", self.reason("2026-12-16 13:30"))
        self.assertIn("running", self.reason("2026-12-20 18:00", r"python.exe .\alpaca_multi_day_monitor.py --submit"))
        self.assertIn("running", self.reason("2026-12-16 11:00", "powershell.exe -File start_trader_afternoon_session.ps1"))

    def test_a_free_lock_does_not_stop_it(self):
        with tempfile.TemporaryDirectory() as folder:
            lock = Path(folder) / "afternoon_session.lock"
            lock.write_text("pid=1", encoding="utf-8")
            self.assertIsNone(self.reason("2026-12-16 11:00", lock=lock))


if __name__ == "__main__":
    unittest.main()
