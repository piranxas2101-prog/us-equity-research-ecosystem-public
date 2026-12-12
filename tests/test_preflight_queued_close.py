"""The morning leftover preflight and a close already queued for the open (code review 2026-12-12).

Since 05d5aa8 the day monitor leaves closes that did not fill at the close for the next open (ETON, BB, BMI on
2026-12-11). The preflight cancelled every open order and sent the close at once; a cancel at Alpaca is not
instant, so the close could be refused (403 40310000, qty held by the order being cancelled), be recorded as
close_failed and the position stay open all day. A close already queued is now left to fill at the open, and a
held-qty refusal is tried once more after a short wait.
"""
from __future__ import annotations

import unittest
from unittest import mock

import alpaca_account_preflight as pre

HELD_403 = ('Alpaca HTTP 403: {"available":"0","code":40310000,"existing_qty":"3","held_for_orders":"3",'
            '"message":"insufficient qty available for order","symbol":"ETON"}')


def snapshot(orders, positions=None):
    positions = positions if positions is not None else [{"symbol": "ETON", "side": "long", "qty": "3.963691136"}]
    return {"account": {}, "positions": positions, "open_orders": orders}


def order(side="sell", qty="3.963691136", symbol="ETON", status="accepted", order_id="q-1"):
    return {"id": order_id, "symbol": symbol, "side": side, "qty": qty, "status": status}


class QueuedCloseTests(unittest.TestCase):
    def flatten(self, snap, close=None, cancel=None):
        close = close or mock.Mock(return_value={"status": "accepted"})
        cancel = cancel or mock.Mock(return_value={})
        with mock.patch.object(pre, "close_position", close), mock.patch.object(pre, "cancel_order", cancel), \
                mock.patch.object(pre.time, "sleep") as sleep:
            actions = pre.flatten_snapshot(snap, dry_run=False)
        return actions, close, cancel, sleep

    def test_queued_close_is_left_to_fill_at_the_open(self):
        actions, close, cancel, _ = self.flatten(snapshot([order()]))
        cancel.assert_not_called()
        close.assert_not_called()
        self.assertEqual([(a["type"], a["symbol"], a["status_after"]) for a in actions],
                         [("close_already_queued", "ETON", "queued_for_open")])

    def test_buy_order_closes_a_short(self):
        snap = snapshot([order(side="buy", qty="5")], [{"symbol": "ETON", "side": "short", "qty": "-5"}])
        actions, close, cancel, _ = self.flatten(snap)
        cancel.assert_not_called()
        close.assert_not_called()
        self.assertEqual(actions[0]["type"], "close_already_queued")

    def test_order_on_the_opening_side_is_cancelled_and_the_position_closed(self):
        actions, close, cancel, _ = self.flatten(snapshot([order(side="buy")]))
        cancel.assert_called_once_with("q-1")
        close.assert_called_once_with("ETON")

    def test_partial_or_unknown_qty_is_not_a_full_close(self):
        for qty in ("1", None, "n/a"):
            actions, close, cancel, _ = self.flatten(snapshot([order(qty=qty)]))
            cancel.assert_called_once_with("q-1")
            close.assert_called_once_with("ETON")

    def test_dry_run_reports_the_queued_close_and_sends_nothing(self):
        with mock.patch.object(pre, "close_position") as close, mock.patch.object(pre, "cancel_order") as cancel:
            actions = pre.flatten_snapshot(snapshot([order()]), dry_run=True)
        cancel.assert_not_called()
        close.assert_not_called()
        self.assertEqual(actions[0]["type"], "close_already_queued")

    def test_held_qty_refusal_is_tried_once_more(self):
        close = mock.Mock(side_effect=[RuntimeError(HELD_403), {"status": "accepted"}])
        actions, close, _, sleep = self.flatten(snapshot([order(side="buy")]), close=close)
        self.assertEqual(close.call_count, 2)
        sleep.assert_called_once_with(pre.HELD_RETRY_SECONDS)
        last = actions[-1]
        self.assertEqual((last["status_after"], last["retried"]), ("accepted", True))

    def test_second_refusal_stays_a_failure(self):
        close = mock.Mock(side_effect=[RuntimeError(HELD_403), RuntimeError(HELD_403)])
        actions, close, _, _ = self.flatten(snapshot([]), close=close)
        self.assertEqual(close.call_count, 2)
        self.assertEqual(actions[-1]["status_after"], "close_failed")

    def test_other_errors_are_not_retried(self):
        close = mock.Mock(side_effect=RuntimeError("Alpaca connection error: timed out"))
        actions, close, _, sleep = self.flatten(snapshot([]), close=close)
        self.assertEqual(close.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(actions[-1]["status_after"], "close_failed")


if __name__ == "__main__":
    unittest.main()
