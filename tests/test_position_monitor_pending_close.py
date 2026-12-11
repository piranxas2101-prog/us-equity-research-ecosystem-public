"""The day monitor and a close that is already working (2026-12-11: ETON, BB, BMI).

The 15:55 flat sent market closes that had not filled at 16:00. Every later cycle sent the close again for the
whole quantity; Alpaca refused it (403 40310000, the shares held by the first close), each refusal counted as
work left, and the monitor never ended - so the session report, ledger and Jarvis never ran. A close already
working at the broker is a pending close, not a failure; once the market is closed the monitor leaves such
closes for the next open and ends.
"""
from __future__ import annotations

from datetime import datetime
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import pandas as pd

import alpaca_paper_position_monitor as monitor
import holding_horizon

NY = "America/New_York"
HELD_403 = ('Alpaca HTTP 403: {"available":"0","code":40310000,"existing_qty":"3","held_for_orders":"3",'
            '"message":"insufficient qty available for order (requested: 3, available: 0)","symbol":"ABC"}')


def ny(text: str) -> datetime:
    return pd.Timestamp(text, tz=NY).to_pydatetime()


def opening(ticker="ABC", direction="long"):
    return {"ticker": ticker, "playbook_name": "support_bounce_swing", "trade_direction": direction,
            "order_status": "filled", "paper_trade_plan": {"holding_period_rule": holding_horizon.SAME_DAY},
            "order_response": {"id": f"o-{ticker}", "status": "filled", "filled_qty": "3",
                               "filled_avg_price": "10", "filled_at": "2026-12-11T15:00:00Z"}}


def working(symbol="ABC", side="sell", order_id="close-1", status="accepted"):
    return {"id": order_id, "symbol": symbol, "side": side, "status": status, "type": "market", "qty": "3"}


class PendingCloseTests(unittest.TestCase):
    def cycle(self, item, open_orders, now, close=None, cutoff=True):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            report = folder / "periklis_paper_trades_latest.json"
            report.write_text(json.dumps({"agent_name": "periklis", "openings": [item]}), encoding="utf-8")
            (folder / "s.json").write_text(json.dumps({"results": []}), encoding="utf-8")
            args = SimpleNamespace(open_report=str(report), strategy=str(folder / "s.json"), agent_name=None,
                                   eod_cutoff="15:55", poll_seconds=60, today_only_policy=True, exit_score_floor=4.75,
                                   close_on_watch=True, stop_loss_pct=0.03, take_profit_pct=0.06, submit=True,
                                   post_action_refresh_seconds=0, post_action_refresh_attempts=1)
            close = close or mock.Mock(return_value={"id": "close-2", "status": "pending_new"})
            with mock.patch.object(monitor, "refreshed_order", return_value=item["order_response"]), \
                    mock.patch.object(monitor, "fetch_positions",
                                      return_value={item["ticker"]: {"qty": "3", "unrealized_plpc": "-0.01"}}), \
                    mock.patch.object(monitor, "fetch_open_orders", return_value=open_orders), \
                    mock.patch.object(monitor, "close_position_qty", close), \
                    mock.patch.object(monitor, "refreshed_action_response", return_value=None), \
                    mock.patch.object(monitor, "eod_cutoff_reached", return_value=cutoff), \
                    mock.patch.object(monitor, "now_eastern", return_value=now):
                return monitor.monitor_once(args), close

    def test_working_close_is_not_sent_again(self):
        payload, close = self.cycle(opening(), [working()], ny("2026-12-11 15:57"))
        close.assert_not_called()
        action = payload["actions"][0]
        self.assertEqual((action["action_status"], action["working_order_id"]), ("close_pending", "close-1"))
        self.assertEqual(payload["remaining_active_count"], 1)  # still waited for while the market is open
        self.assertFalse(payload["finished_after_close"])

    def test_same_side_order_of_a_short_is_not_a_close(self):
        payload, close = self.cycle(opening(direction="short"), [working(side="sell")], ny("2026-12-11 15:57"))
        close.assert_called_once()  # a sell does not close a short: the buy is sent
        self.assertNotEqual(payload["actions"][0]["action_status"], "close_pending")

    def test_short_waits_on_its_working_buy(self):
        payload, close = self.cycle(opening(direction="short"), [working(side="buy")], ny("2026-12-11 15:57"))
        close.assert_not_called()
        self.assertEqual(payload["actions"][0]["action_status"], "close_pending")

    def test_quantity_held_by_another_order_is_pending_not_failed(self):
        refused = mock.Mock(side_effect=RuntimeError(HELD_403))
        payload, _ = self.cycle(opening(), [], ny("2026-12-11 15:57"), close=refused)
        action = payload["actions"][0]
        self.assertEqual(action["action_status"], "close_pending")
        self.assertIn("40310000", action["action_error"])

    def test_other_errors_stay_failures(self):
        refused = mock.Mock(side_effect=RuntimeError("Alpaca connection error: timed out"))
        payload, _ = self.cycle(opening(), [], ny("2026-12-11 16:20"), close=refused)
        self.assertEqual(payload["actions"][0]["action_status"], "close_failed")
        self.assertFalse(payload["finished_after_close"])  # an unexplained failure is not left silently

    def test_after_the_close_pending_closes_are_left_for_the_next_open(self):
        payload, close = self.cycle(opening(), [working()], ny("2026-12-11 16:05"))
        close.assert_not_called()
        self.assertTrue(payload["finished_after_close"])
        self.assertEqual(payload["left_for_next_open"], ["ABC"])

    def test_while_the_market_is_open_pending_closes_do_not_end_the_monitor(self):
        payload, _ = self.cycle(opening(), [working()], ny("2026-12-11 15:58"))
        self.assertFalse(payload["finished_after_close"])
        self.assertEqual(payload["left_for_next_open"], [])

    def test_market_closed_on_a_closed_day_and_after_the_close(self):
        with mock.patch.object(monitor, "now_eastern", return_value=ny("2026-12-12 10:00")):  # Saturday
            self.assertTrue(monitor.market_closed_now())
        with mock.patch.object(monitor, "now_eastern", return_value=ny("2026-12-11 16:01")):
            self.assertTrue(monitor.market_closed_now())
        with mock.patch.object(monitor, "now_eastern", return_value=ny("2026-12-11 15:59")):
            self.assertFalse(monitor.market_closed_now())
        with mock.patch.object(monitor, "now_eastern", return_value=ny("2026-12-11 08:00")):  # before the open
            self.assertFalse(monitor.market_closed_now())


class RunLoopTests(unittest.TestCase):
    def args(self):
        return SimpleNamespace(out_prefix="unused", once=False, poll_seconds=60)

    def test_run_ends_when_only_closes_for_the_next_open_are_left(self):
        payload = {"agent_name": "periklis", "session": "after_hours", "actions_count": 1, "holds_count": 0,
                   "remaining_active_count": 1, "all_done": False, "force_flat_now": True,
                   "finished_after_close": True, "left_for_next_open": ["ABC"]}
        out = io.StringIO()
        with mock.patch.object(monitor, "load_dotenv"), \
                mock.patch.object(monitor, "monitor_once", return_value=payload) as once, \
                mock.patch.object(monitor, "write_payload"), \
                mock.patch.object(monitor.time, "sleep", side_effect=AssertionError("must not wait")), \
                mock.patch("sys.stdout", out):
            self.assertEqual(monitor.run(self.args()), 0)
        once.assert_called_once()
        self.assertIn("ABC", out.getvalue())


if __name__ == "__main__":
    unittest.main()
