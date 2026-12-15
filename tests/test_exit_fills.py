"""The real exit price of a position held over several sessions: read once it is final, unknown stays out of the
averages, a broker that does not answer leaves the exit pending, and the ledger's own records are not rewritten."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from late_closes import closed_late
import paper_trade_ledger as ledger


def line(order="o1", direction="short", entry=10.0, plpc=0.10, reason="thesis_direction_flip", symbol="VISN"):
    return {"exit_order_id": order, "symbol": symbol, "direction": direction, "entry_price": entry, "exit_plpc": plpc,
            "close_reason": reason}


class ExitFillsTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "closed.jsonl"

    def write(self, *rows):
        self.log.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")

    def test_a_final_order_is_read_once(self):
        self.write(line())
        calls = []

        def order(order_id):
            calls.append(order_id)
            return {"status": "filled", "filled_avg_price": "9.1", "filled_qty": "39", "filled_at": "2026-11-06T14:38:13Z"}
        self.assertEqual(ledger.record_exit_fills(self.conn, self.log, order)["read"], 1)
        self.assertEqual(ledger.record_exit_fills(self.conn, self.log, order)["read"], 0)
        self.assertEqual(calls, ["o1"])
        row = self.conn.execute("SELECT status, filled_avg_price, filled_qty FROM paper_exit_fills").fetchone()
        self.assertEqual(row, ("filled", 9.1, 39.0))

    def test_an_order_not_final_stays_pending_and_is_read_again(self):
        self.write(line())
        out = ledger.record_exit_fills(self.conn, self.log, lambda _: {"status": "pending_new"})
        self.assertEqual(out["not_final"], 1)
        self.assertEqual(ledger.exit_fill_summary(self.conn, self.log)["pending"], 1)
        answer = {"status": "filled", "filled_avg_price": "9.1"}
        self.assertEqual(ledger.record_exit_fills(self.conn, self.log, lambda _: answer)["read"], 1)
        self.assertEqual(ledger.exit_fill_summary(self.conn, self.log)["pending"], 0)

    def test_a_broker_that_does_not_answer_stops_soon_and_writes_nothing(self):
        self.write(*[line(f"o{i}") for i in range(8)])
        calls = []

        def order(order_id):
            calls.append(order_id)
            raise OSError("no answer")
        out = ledger.record_exit_fills(self.conn, self.log, order)
        self.assertEqual((out["unreadable"], len(calls)), (ledger.FILL_READ_ERRORS_MAX, ledger.FILL_READ_ERRORS_MAX))
        summary = ledger.exit_fill_summary(self.conn, self.log)
        self.assertEqual(summary["pending"], 8)
        self.assertIsNone(summary["overall"])

    def test_decision_against_fill_for_a_short_and_a_long(self):
        self.write(line("s", "short", 10.0, 0.10), line("l", "long", 10.0, -0.05, "scaled_stop"))
        fills = {"s": "9.1", "l": "9.4"}
        ledger.record_exit_fills(self.conn, self.log, lambda oid: {"status": "filled", "filled_avg_price": fills[oid]})
        out = ledger.exit_fill_summary(self.conn, self.log)
        flip = out["by_exit_rule"]["thesis_direction_flip"]
        self.assertEqual((flip["mean_at_decision_pct"], flip["mean_at_fill_pct"], flip["mean_difference_pct"]),
                         (10.0, 9.0, -1.0))          # the short bought back higher than the decision showed
        stop = out["by_exit_rule"]["scaled_stop"]
        self.assertEqual((stop["mean_at_fill_pct"], stop["mean_difference_pct"]), (-6.0, -1.0))
        self.assertEqual((out["overall"]["exits"], out["overall"]["worst_difference_pct"]), (2, -1.0))

    def test_unknown_is_counted_and_never_averaged(self):
        self.write(line("cancelled"), line("no_entry", entry=None), line("no_pct", plpc=None), line("waiting"),
                   {"symbol": "OLD", "close_reason": "not_in_account"})
        answers = {"cancelled": {"status": "canceled"}, "no_entry": {"status": "filled", "filled_avg_price": "9"},
                   "no_pct": {"status": "filled", "filled_avg_price": "9"}, "waiting": {"status": "new"}}
        ledger.record_exit_fills(self.conn, self.log, lambda oid: answers[oid])
        out = ledger.exit_fill_summary(self.conn, self.log)
        self.assertEqual((out["not_filled"], out["no_comparison"], out["pending"], out["overall"]), (1, 2, 1, None))

    def test_no_closed_log_is_no_exit(self):
        out = ledger.exit_fill_summary(self.conn, self.log)
        self.assertEqual((out["pending"], out["overall"], out["by_exit_rule"]), (0, None, {}))


class ResultAtTheFillTests(unittest.TestCase):
    """Owner 2026-11-13: a closed position is measured at the price its closing order really got."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.conn = ledger.connect(self.root / "ledger.db")
        self.addCleanup(self.conn.close)
        self.log = self.root / "closed.jsonl"

    def held(self, symbol, direction, order, *, entry=10.0, plpc=0.10, record_entry=10.0):
        opened = date(2026, 11, 6)
        rid = ledger.record_id(opened, "trade", "yankos", symbol, "support_bounce_swing", direction)
        ledger.store(self.conn, [{"record_id": rid, "session_date": opened.isoformat(), "kind": "trade",
                                  "complete": True, "entry_price": record_entry, "result_pct": round(plpc * 100, 3)}])
        return rid, {"exit_order_id": order, "symbol": symbol, "direction": direction, "entry_price": entry,
                     "exit_plpc": plpc, "close_reason": "scaled_stop", "opened_session": opened.isoformat(),
                     "agent": "yankos", "playbook": "support_bounce_swing"}

    def record(self, rid):
        return json.loads(self.conn.execute("SELECT record_json FROM paper_trade_ledger WHERE record_id=?",
                                            (rid,)).fetchone()[0])

    def test_a_held_trade_is_settled_at_its_fill_once_and_keeps_the_decision_beside_it(self):
        short, short_row = self.held("VISN", "short", "s", plpc=0.10)
        long_, long_row = self.held("AEM", "long", "l", plpc=-0.05)
        waiting, waiting_row = self.held("DAVE", "long", "w", plpc=-0.02)
        unfilled, unfilled_row = self.held("ROK", "short", "u", plpc=-0.09)
        self.log.write_text("\n".join(json.dumps(r) for r in (short_row, long_row, waiting_row, unfilled_row)),
                            encoding="utf-8")
        answers = {"s": {"status": "filled", "filled_avg_price": "9.1"}, "l": {"status": "filled", "filled_avg_price": "9.4"},
                   "w": {"status": "pending_new"}, "u": {"status": "canceled"}}
        ledger.record_exit_fills(self.conn, self.log, lambda oid: answers[oid])
        self.assertEqual(ledger.apply_exit_fills(self.conn, self.log), 3)
        got = self.record(short)
        self.assertEqual((got["result_pct"], got["result_at_decision_pct"], got["result_basis"], got["exit_price"]),
                         (9.0, 10.0, "fill", 9.1))                    # bought back higher than the decision showed
        self.assertEqual((self.record(long_)["result_pct"], self.record(long_)["result_at_decision_pct"]), (-6.0, -5.0))
        self.assertNotIn("result_basis", self.record(waiting))        # not read yet: waits, stays at the decision
        self.assertEqual(self.record(waiting)["result_pct"], -2.0)
        ended = self.record(unfilled)                                 # ended without a fill: said, not invented
        self.assertEqual((ended["result_pct"], ended["result_basis"]), (-9.0, "decision"))
        self.assertEqual(ledger.apply_exit_fills(self.conn, self.log), 0)          # once
        ledger.record_exit_fills(self.conn, self.log, lambda oid: {"status": "filled", "filled_avg_price": "9.7"})
        self.assertEqual(ledger.apply_exit_fills(self.conn, self.log), 1)          # the waiting one, when it is read
        self.assertEqual((self.record(waiting)["result_pct"], self.record(waiting)["result_basis"]), (-3.0, "fill"))

    def test_a_same_day_trade_recorded_at_the_decision_is_settled_when_its_fill_is_read(self):
        day = date(2026, 11, 12)

        def trade(symbol, **fields):
            rid = ledger.record_id(day, "trade", "periklis", symbol, "momentum_12_1", "long")
            ledger.store(self.conn, [{"record_id": rid, "session_date": day.isoformat(), "kind": "trade", "complete": True,
                                      "direction": "long", "entry_price": 20.0, "result_pct": 6.6, **fields}])
            return rid
        late = trade("PBYI", result_basis="decision", exit_order_id="day-1")
        real = trade("LLY", result_basis="fill", exit_order_id="day-2")
        old = trade("IMAX")                                     # recorded before the rule: no order to settle it by
        self.log.write_text("", encoding="utf-8")
        ledger.record_exit_fills(self.conn, self.log, lambda oid: {"status": "filled", "filled_avg_price": "21"},
                                 [{"exit_order_id": "day-1", "symbol": "PBYI"}, {"exit_order_id": "day-2", "symbol": "LLY"}])
        self.assertEqual(ledger.apply_exit_fills(self.conn, self.log), 1)
        got = self.record(late)
        self.assertEqual((got["result_pct"], got["result_at_decision_pct"], got["result_basis"]), (5.0, 6.6, "fill"))
        self.assertEqual(self.record(real)["result_pct"], 6.6)
        self.assertEqual(self.record(old)["result_pct"], 6.6)
        self.assertEqual(ledger.apply_exit_fills(self.conn, self.log), 0)

    def test_the_sessions_own_closing_orders_are_read_too(self):
        out = self.root / "output"
        (out / "paper_session").mkdir(parents=True)
        actions = [{"agent": "periklis", "ticker": "PBYI", "action_type": "close_position",
                    "response_payload": {"id": "day-1"}, "refreshed_response_payload": {"id": "day-1"}},
                   {"agent": "periklis", "ticker": "LLY", "action_type": "close_position", "response_payload": {"id": "day-2"}},
                   {"agent": "periklis", "ticker": "X", "action_type": "hold"},
                   {"agent": "periklis", "ticker": "Y", "action_type": "close_position"}]
        (out / "paper_session" / "actions_20261112.jsonl").write_text(
            "\n".join(json.dumps(a) for a in actions) + "\nnot json\n", encoding="utf-8")
        extra = ledger.session_exit_orders(out, date(2026, 11, 12))
        self.assertEqual(sorted(e["exit_order_id"] for e in extra), ["day-1", "day-2"])
        counts = ledger.record_exit_fills(self.conn, self.log, lambda oid: {"status": "filled", "filled_avg_price": "5"},
                                          extra)
        self.assertEqual(counts["read"], 2)
        self.assertEqual(ledger.session_exit_orders(out, date(2026, 11, 13)), [])


class CloseFilledTheNextSessionTests(unittest.TestCase):
    """2026-12-11: the closes of BB, BMI and ETON expired at the close of the session; the monitor queued new ones,
    which filled at the next open, and its last action (close_failed, no id) hid them from the ledger."""

    DAY, NEXT = date(2026, 12, 11), date(2026, 12, 14)
    ENTRY = "2026-12-11T16:34:00Z"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "output"
        (self.out / "paper_session").mkdir(parents=True)
        self.log = self.root / "closed.jsonl"
        self.conn = ledger.connect(self.root / "ledger.db")
        self.addCleanup(self.conn.close)

    @staticmethod
    def action(status, order=None, *, ticker="BB", at="2026-12-11T22:55:00+02:00", plpc=-0.00282, agent="periklis", **more):
        row = {"agent": agent, "cycle_at": at, "ticker": ticker, "trade_direction": "long",
               "action_type": "close_position", "position_plpc": plpc, "action_status": status,
               "decision_reason": "periklis closes it because it must be flat before the session ends.", **more}
        if order:
            row["response_payload"] = row["refreshed_response_payload"] = {"id": order, "status": status,
                                                                           "filled_avg_price": None}
        return row

    def journal(self, day, *actions):
        (self.out / "paper_session" / f"actions_{day:%Y%m%d}.jsonl").write_text(
            "\n".join(json.dumps(a) for a in actions) + "\n", encoding="utf-8")

    def leftovers(self, *actions, at="2026-12-14T16:04:17+02:00"):
        (self.out / "alpaca_preflight_leftovers_latest.json").write_text(
            json.dumps({"run_timestamp": at, "actions": list(actions)}), encoding="utf-8")

    def trade(self, ticker="BB", day=None, **fields):
        day = day or self.DAY
        rid = ledger.record_id(day, "trade", "periklis", ticker, "momentum_12_1", "long")
        ledger.store(self.conn, [{"record_id": rid, "session_date": day.isoformat(), "kind": "trade", "agent": "periklis",
                                  "ticker": ticker, "playbook": "momentum_12_1", "direction": "long", "complete": True,
                                  "entry_price": 10.63, "entry_at": self.ENTRY, "result_pct": -0.282,
                                  "result_basis": "decision", "exit_order_id": None, "exit_price": None, "exit_at": None,
                                  "exit_reason": "end_of_day", "holding_class": "day", **fields}])
        return rid

    def record(self, rid):
        return json.loads(self.conn.execute("SELECT record_json FROM paper_trade_ledger WHERE record_id=?",
                                            (rid,)).fetchone()[0])

    def settle(self, answers, today=None):
        """What the ledger's evening run does with the broker's answers (a missing one is not readable)."""
        pending = ledger.attach_closing_orders(self.conn, self.out, today or self.NEXT)
        counts = ledger.record_exit_fills(self.conn, self.log, lambda oid: answers[oid], pending)
        return counts, ledger.apply_exit_fills(self.conn, self.log)

    def friday(self):
        self.journal(self.DAY, self.action("pending_new", "expired-1"), self.action("close_failed"),
                     self.action("accepted", "queued-2"), self.action("close_failed"))

    EXPIRED = {"status": "expired", "filled_avg_price": None}
    FILLED = {"status": "filled", "filled_avg_price": "10.58", "filled_qty": "23.5", "filled_at": "2026-12-14T14:30:00Z"}

    def test_a_record_written_without_the_order_is_settled_at_the_next_opens_fill(self):
        self.friday()
        rid = self.trade()
        _, settled = self.settle({"expired-1": self.EXPIRED, "queued-2": self.FILLED})
        got = self.record(rid)
        self.assertEqual(settled, 1)
        self.assertEqual((got["result_pct"], got["result_at_decision_pct"], got["result_basis"], got["exit_price"]),
                         (-0.47, -0.282, "fill", 10.58))
        self.assertEqual((got["exit_order_id"], got["exit_at"], got["exit_session"]),
                         ("queued-2", "2026-12-14T14:30:00Z", "2026-12-14"))
        self.assertEqual(self.settle({})[1], 0)                                                       # once

    def test_an_order_not_final_or_not_readable_waits_and_is_read_again(self):
        self.friday()
        rid = self.trade()
        for answers in ({"expired-1": self.EXPIRED, "queued-2": {"status": "accepted"}}, {},
                        {"queued-2": {"status": "partially_filled", "filled_avg_price": "10.50"}}):
            self.assertEqual(self.settle(answers)[1], 0)
            got = self.record(rid)
            self.assertEqual((got["result_pct"], got["result_basis"], got["exit_price"]), (-0.282, "decision", None))
        self.assertEqual(self.settle({"queued-2": self.FILLED})[1], 1)

    def test_orders_that_all_ended_unfilled_give_no_price(self):
        self.friday()
        rid = self.trade()
        self.assertEqual(self.settle({"expired-1": self.EXPIRED, "queued-2": self.EXPIRED})[1], 0)
        self.assertEqual((self.record(rid)["result_pct"], self.record(rid)["result_basis"]), (-0.282, "decision"))

    def test_the_morning_preflights_close_settles_the_trade_it_closed(self):
        self.journal(self.DAY, self.action("pending_new", "expired-1"), self.action("close_failed"))
        rid, old = self.trade(), self.trade("OLD", date(2026, 12, 1))
        self.leftovers({"type": "close_position", "symbol": "BB", "side": "long", "status_after": "accepted",
                        "response": {"id": "morning-3", "side": "sell"}},
                       {"type": "close_position", "symbol": "OLD", "response": {"id": "old-4", "side": "sell"}},
                       {"type": "cancel_order", "symbol": "BB", "order_id": "entry-5"})
        self.settle({"expired-1": self.EXPIRED, "morning-3": self.FILLED, "old-4": self.FILLED})
        self.assertEqual((self.record(rid)["exit_order_id"], self.record(rid)["result_pct"]), ("morning-3", -0.47))
        self.assertEqual(self.record(old)["result_basis"], "decision")      # too old to be this morning's leftover

    def test_a_leftover_belongs_to_the_last_trade_of_the_symbol_before_it(self):
        earlier, last = self.trade(day=date(2026, 12, 10)), self.trade()
        today = self.trade(day=self.NEXT, entry_at="2026-12-14T14:50:00Z")
        self.leftovers({"type": "close_already_queued", "symbol": "BB", "side": "sell", "order_id": "queued-2"})
        self.settle({"queued-2": self.FILLED})
        self.assertEqual([self.record(r)["result_basis"] for r in (earlier, last, today)], ["decision", "fill", "decision"])

    def test_a_position_nothing_closed_that_day_is_completed_by_the_morning_close(self):
        rid = self.trade(complete=False, result_pct=None, result_basis=None, exit_reason="unknown")
        held = self.trade("HELD", complete=False, result_pct=None, result_basis=None, exit_reason="held_on_horizon",
                          holding_horizon_sessions=60)
        self.leftovers({"type": "close_position", "symbol": "BB", "response": {"id": "morning-3", "side": "sell"}},
                       {"type": "close_position", "symbol": "HELD", "response": {"id": "h", "side": "sell"}})
        self.settle({"morning-3": self.FILLED, "h": self.FILLED})
        got = self.record(rid)
        self.assertEqual((got["complete"], got["result_pct"], got["result_at_decision_pct"], got["result_basis"]),
                         (True, -0.47, None, "fill"))
        # owner 2026-12-15: left open by mistake, so it is shown apart and judged nowhere
        self.assertEqual((got["exit_reason"], closed_late(got)), ("late_close", True))
        self.assertEqual(self.conn.execute("SELECT complete FROM paper_trade_ledger WHERE record_id=?", (rid,)).fetchone()[0], 1)
        self.assertIsNone(self.record(held)["result_pct"])                                # its own monitor closes it

    def test_a_held_position_whose_close_was_rejected_gets_the_morning_close(self):
        rid = self.trade(day=date(2026, 11, 23), holding_horizon_sessions=20, holding_class="month",
                         result_basis=None, exit_session="2026-12-11")
        self.log.write_text(json.dumps({"exit_order_id": "rejected-1", "symbol": "BB", "direction": "long",
                                        "agent": "periklis", "playbook": "momentum_12_1", "entry_price": 10.63,
                                        "exit_plpc": -0.00282, "opened_session": "2026-11-23"}), encoding="utf-8")
        self.settle({"rejected-1": {"status": "rejected"}}, self.DAY)
        self.assertEqual((self.record(rid)["result_basis"], self.record(rid)["exit_order_id"]), ("decision", "rejected-1"))
        self.leftovers({"type": "close_position", "symbol": "BB", "response": {"id": "morning-3", "side": "sell"}})
        self.assertEqual(self.settle({"morning-3": self.FILLED})[1], 1)
        got = self.record(rid)
        self.assertEqual((got["result_pct"], got["result_at_decision_pct"], got["exit_order_id"], got["exit_session"]),
                         (-0.47, -0.282, "morning-3", "2026-12-14"))

    def test_a_close_filled_in_two_parts_is_measured_at_their_average(self):
        self.friday()
        rid = self.trade()
        part = {"status": "expired", "filled_avg_price": "10.98", "filled_qty": "10", "filled_at": None}
        self.settle({"expired-1": part, "queued-2": {**self.FILLED, "filled_qty": "30"}})
        self.assertEqual((self.record(rid)["exit_price"], self.record(rid)["result_pct"]), (10.68, 0.47))

    def test_a_fill_from_before_the_entry_is_another_positions_close(self):
        self.journal(self.DAY, self.action("pending_new", "morning-0", at="2026-12-11T16:40:00+02:00"),
                     self.action("pending_new", "queued-2"))
        rid = self.trade()
        self.settle({"morning-0": {**self.FILLED, "filled_avg_price": "12"}, "queued-2": self.FILLED})
        self.assertEqual((self.record(rid)["exit_order_id"], self.record(rid)["exit_price"]), ("queued-2", 10.58))

    def test_the_actions_after_midnight_in_athens_belong_to_the_session_that_is_ending(self):
        late = self.action("accepted", "late-9", at="2026-12-12T00:10:00+02:00")
        self.journal(self.DAY, self.action("pending_new", "expired-1"))
        self.journal(date(2026, 12, 12), late)
        self.assertEqual([o["exit_order_id"] for o in ledger.session_exit_orders(self.out, self.DAY)],
                         ["expired-1", "late-9"])
        self.assertEqual(ledger.session_exit_orders(self.out, date(2026, 12, 12)), [])

    def build(self, *actions, orders=None, entry_at=ENTRY):
        idea = {"agent": "periklis", "ticker": "BB", "playbook_name": "momentum_12_1", "trade_direction": "long"}
        self.journal(self.DAY, *actions)
        for name, payload in {"koulis_order_intents_latest": {"generated_at": "2026-12-11T14:35:00+00:00", "run_id": "r",
                                                              "approved_intents": [idea]},
                              "periklis_paper_trades_latest": {"openings": [{**idea, "order_status": "filled",
                                  "order_response": {"filled_avg_price": "10.63", "filled_at": entry_at}}]}}.items():
            (self.out / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")
        return next(r for r in ledger.build_records(self.out, self.DAY, orders=orders) if r["kind"] == "trade")

    def test_the_record_keeps_every_closing_order_past_a_later_failure(self):
        got = self.build(self.action("pending_new", "expired-1"), self.action("close_failed"),
                         self.action("accepted", "queued-2"), self.action("close_failed"),
                         self.action("close_pending", working_order_id="queued-2"))
        self.assertEqual((got["exit_order_id"], got["exit_order_ids"], got["result_basis"], got["result_pct"]),
                         ("queued-2", ["expired-1", "queued-2"], "decision", -0.282))

    def test_a_partly_filled_order_is_not_yet_a_price(self):
        row = self.action("partially_filled", "p")
        row["refreshed_response_payload"]["filled_avg_price"] = "10.9"
        got = self.build(row)
        self.assertEqual((got["exit_price"], got["result_basis"], got["result_pct"]), (None, "decision", -0.282))

    def test_a_leftovers_sell_at_the_open_is_not_the_exit_of_a_trade_entered_later(self):
        sell = {"symbol": "BB", "side": "sell", "status": "filled", "filled_avg_price": "12"}
        broker = [{**sell, "id": "leftover", "filled_at": "2026-12-11T14:30:00Z"}]
        got = self.build(self.action("pending_new", "expired-1"), orders=lambda _day: broker)
        self.assertEqual((got["exit_price"], got["result_basis"]), (None, "decision"))
        broker.append({**sell, "id": "own", "filled_avg_price": "10.58", "filled_at": "2026-12-11T20:59:00Z"})
        got = self.build(self.action("pending_new", "expired-1"), orders=lambda _day: broker)
        self.assertEqual((got["exit_price"], got["exit_order_id"], got["result_basis"]), (10.58, "own", "fill"))


if __name__ == "__main__":
    unittest.main()
