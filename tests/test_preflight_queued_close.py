"""The morning leftover preflight and a close already queued for the open (code review 2026-12-12).

Since 05d5aa8 the day monitor leaves closes that did not fill at the close for the next open (ETON, BB, BMI on
2026-12-11). The preflight cancelled every open order and sent the close at once; a cancel at Alpaca is not
instant, so the close could be refused (403 40310000, qty held by the order being cancelled), be recorded as
close_failed and the position stay open all day. A close already queued is now left to fill at the open, and a
held-qty refusal is tried once more after a short wait.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import alpaca_account_preflight as pre
import jarvis_health

HELD_403 = ('Alpaca HTTP 403: {"available":"0","code":40310000,"existing_qty":"3","held_for_orders":"3",'
            '"message":"insufficient qty available for order","symbol":"ETON"}')


def snapshot(orders, positions=None):
    positions = positions if positions is not None else [{"symbol": "ETON", "side": "long", "qty": "3.963691136"}]
    return {"account": {}, "positions": positions, "open_orders": orders}


def order(side="sell", qty="3.963691136", symbol="ETON", status="accepted", order_id="q-1", kind="market"):
    return {"id": order_id, "symbol": symbol, "side": side, "qty": qty, "status": status, "type": kind}


class QueuedCloseTests(unittest.TestCase):
    def flatten(self, snap, close=None, cancel=None, fetch=None):
        close = close or mock.Mock(return_value={"status": "accepted"})
        cancel = cancel or mock.Mock(return_value={})
        fetch = fetch or mock.Mock(return_value={"status": "canceled"})
        with mock.patch.object(pre, "close_position", close), mock.patch.object(pre, "cancel_order", cancel), \
                mock.patch.object(pre, "fetch_order", fetch), mock.patch.object(pre.time, "sleep") as sleep:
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

    def test_only_a_market_close_counts_as_queued(self):
        # a limit / stop / unknown-type close does not fill at the open: cancelled and closed as before
        for kind in ("limit", "stop", "stop_limit", "trailing_stop", None):
            actions, close, cancel, _ = self.flatten(snapshot([order(kind=kind)]))
            cancel.assert_called_once_with("q-1")
            close.assert_called_once_with("ETON")
            self.assertNotIn("close_already_queued", [a["type"] for a in actions])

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
        actions, close, _, sleep = self.flatten(snapshot([]), close=close)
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

    def test_close_waits_for_the_cancel_to_finish(self):
        fetch = mock.Mock(side_effect=[{"status": "pending_cancel"}, {"status": "pending_cancel"}, {"status": "canceled"}])
        close = mock.Mock(return_value={"status": "accepted"})
        events = []
        fetch.side_effect = [{"status": "pending_cancel"}, {"status": "pending_cancel"}, {"status": "canceled"}]
        close.side_effect = lambda symbol: events.append(("close", fetch.call_count)) or {"status": "accepted"}
        actions, close, cancel, sleep = self.flatten(snapshot([order(side="buy")]), close=close, fetch=fetch)
        self.assertEqual(events, [("close", 3)])  # sent only once the cancel was final
        cancel_action = [a for a in actions if a["type"] == "cancel_order"][0]
        self.assertEqual(cancel_action["status_final"], "canceled")

    def test_cancel_wait_is_bounded(self):
        fetch = mock.Mock(return_value={"status": "pending_cancel"})
        actions, close, _, sleep = self.flatten(snapshot([order(side="buy")]), fetch=fetch)
        close.assert_called_once_with("ETON")  # still tried; a held qty is then retried once
        self.assertLessEqual(sum(c.args[0] for c in sleep.call_args_list), pre.CANCEL_WAIT_SECONDS)
        self.assertEqual([a for a in actions if a["type"] == "cancel_order"][0]["status_final"], "pending_cancel")

    def test_order_that_filled_meanwhile_closed_the_position(self):
        fetch = mock.Mock(return_value={"status": "filled"})
        gone = mock.Mock(side_effect=RuntimeError('Alpaca HTTP 404: {"code":40410000,"message":"position not found"}'))
        actions, close, _, _ = self.flatten(snapshot([order(side="buy")]), close=gone, fetch=fetch)
        self.assertEqual(actions[-1]["status_after"], "closed_by_pending_order")
        self.assertNotIn("error", actions[-1])

    def test_unrelated_cancels_are_not_waited_for(self):
        snap = snapshot([order(side="buy", symbol="ROKU")], positions=[])
        _, _, cancel, sleep = self.flatten(snap, fetch=mock.Mock(side_effect=AssertionError("no wait")))
        cancel.assert_called_once_with("q-1")
        sleep.assert_not_called()


class JarvisLeftoverLineTests(unittest.TestCase):
    def health(self, payload):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            if payload is not None:
                (root / "output").mkdir()
                (root / jarvis_health.LEFTOVERS_REPORT).write_text(json.dumps(payload), encoding="utf-8")
            steps = {s.name: s for s in jarvis_health.session_health(root, "2026-12-14")}
        return steps.get("leftovers")

    def test_failed_leftover_is_a_problem_line(self):
        step = self.health({"run_timestamp": "2026-12-14T16:00:05+02:00", "actions": [
            {"type": "close_position", "symbol": "ETON", "status_after": "close_failed", "error": "403"},
            {"type": "close_already_queued", "symbol": "BB", "status_after": "queued_for_open"}]})
        self.assertEqual(step.state, "failed")
        self.assertIn("ETON", step.detail)
        self.assertIn("BB", step.detail)

    def test_closed_and_queued_leftovers_are_listed(self):
        step = self.health({"run_timestamp": "2026-12-14T16:00:05+02:00", "actions": [
            {"type": "close_already_queued", "symbol": "BB", "status_after": "queued_for_open"},
            {"type": "close_position", "symbol": "BMI", "status_after": "accepted"},
            {"type": "cancel_order", "symbol": "BMI", "status_after": "cancel_requested"}]})
        self.assertEqual(step.state, "ok")
        self.assertIn("BB", step.detail)
        self.assertIn("BMI", step.detail)

    def test_no_line_for_another_day_or_no_report(self):
        self.assertIsNone(self.health({"run_timestamp": "2026-12-11T16:00:05+02:00", "actions": []}))
        self.assertIsNone(self.health(None))


if __name__ == "__main__":
    unittest.main()
