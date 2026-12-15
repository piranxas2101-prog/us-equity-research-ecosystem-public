"""The one-time repair of held trades whose close ended unfilled and another order closed them the next session (26/11
and 3/12/2026), and the shadows that read the same positions: the same fill, over the same window."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import pandas as pd

import flip_shadow as fs
import late_close_repair as repair
from late_closes import closed_late
import paper_learning as pl
import paper_session_report as psr
import paper_trade_ledger as ledger
import profit_lock_shadow as pls
import reentry_shadow as rs
import stop_shadow as ss

OPENED = date(2026, 11, 25)


class RepairCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "data").mkdir()
        self.db = self.root / "data" / "paper_learning.db"
        self.log = self.root / "data" / "paper_positions_closed.jsonl"
        self.rids, rows = {}, []
        for symbol, direction in (("CRS", "long"), ("NXT", "short")):
            rid = ledger.record_id(OPENED, "trade", "yankos", symbol, "support_bounce_swing", direction)
            self.rids[symbol] = rid
            rows.append({"agent": "yankos", "symbol": symbol, "playbook": "support_bounce_swing", "direction": direction,
                         "opened_session": OPENED.isoformat(), "entry_price": 100.0, "qty": "2.5", "exit_plpc": 0.145,
                         "close_reason": "thesis_direction_flip", "exit_order_id": f"{symbol}-rejected",
                         "closed_at": "2026-12-03T14:41:03+00:00", "filled_at": "2026-11-25T15:00:00Z",
                         "atr_14_pct": 3.0, "horizon_sessions": 15, "holding_class": "month"})
        self.log.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        with closing(ledger.connect(self.db)) as conn:
            ledger.store(conn, [{"record_id": self.rids[r["symbol"]], "session_date": OPENED.isoformat(), "kind": "trade",
                                 "agent": "yankos", "ticker": r["symbol"], "playbook": r["playbook"],
                                 "direction": r["direction"], "entry_price": 100.0, "entry_at": r["filled_at"],
                                 "holding_horizon_sessions": 15, "exit_session": "2026-12-03", "exit_at": r["closed_at"],
                                 "result_pct": 14.5, "complete": True} for r in rows])
            ledger.record_exit_fills(conn, self.log, lambda _i: {"status": "rejected"})
            ledger.apply_exit_fills(conn, self.log)
            # as b082173 found them: the old code kept no order id on these records
            for rid in self.rids.values():
                record = self.record(rid, conn)
                record.pop("exit_order_id", None), record.pop("exit_order_ids", None)
                conn.execute("UPDATE paper_trade_ledger SET record_json=? WHERE record_id=?", (json.dumps(record), rid))
            conn.commit()
        self.orders = {self.rids["CRS"]: "crs-real", self.rids["NXT"]: "nxt-real"}
        self.answers = {"crs-real": self.answer("CRS", "sell", "110"), "nxt-real": self.answer("NXT", "buy", "120")}

    @staticmethod
    def answer(symbol, side, price, **more):
        return {"symbol": symbol, "side": side, "status": "filled", "filled_avg_price": price, "filled_qty": "2.5",
                "filled_at": "2026-12-04T14:30:01Z", **more}

    def record(self, rid, conn=None):
        with closing(sqlite3.connect(self.db)) as own:
            return json.loads((conn or own).execute("SELECT record_json FROM paper_trade_ledger WHERE record_id=?",
                                                    (rid,)).fetchone()[0])

    def run_repair(self, apply=False):
        return repair.run(self.root, self.orders, self.answers.__getitem__, apply=apply)


class RepairTests(RepairCase):
    def test_the_dry_run_shows_before_and_after_and_writes_nothing(self):
        before = self.db.read_bytes()
        out = self.run_repair()
        self.assertEqual({r["ticker"]: (r["status"], r["before_pct"], r["after_pct"]) for r in out["rows"]},
                         {"CRS": ("repaired", 14.5, 10.0), "NXT": ("repaired", 14.5, -20.0)})
        self.assertEqual((self.db.read_bytes(), out["backup"]), (before, None))
        self.assertEqual([p.name for p in (self.root / "data").glob("*.bak")], [])
        self.assertIn("| CRS |", repair.render(out))

    def test_apply_backs_up_then_settles_at_the_fill_and_a_second_run_changes_nothing(self):
        out = self.run_repair(apply=True)
        got = self.record(self.rids["CRS"])
        self.assertEqual((got["result_pct"], got["result_at_decision_pct"], got["result_basis"], got["exit_price"]),
                         (10.0, 14.5, "fill", 110.0))
        # owner 2026-12-15: held on a plan, so still judged with its strategy
        self.assertEqual((closed_late(got), pl.judged(got, date(2027, 3, 1))), (False, True))
        self.assertEqual((got["exit_order_id"], got["exit_order_ids"], got["exit_session"], got["exit_at"]),
                         ("crs-real", ["CRS-rejected", "crs-real"], "2026-12-04", "2026-12-04T14:30:01Z"))
        with closing(sqlite3.connect(out["backup"])) as conn:
            self.assertEqual(self.record(self.rids["CRS"], conn)["result_basis"], "decision")
        before = self.db.read_bytes()
        again = self.run_repair(apply=True)
        self.assertEqual({r["status"] for r in again["rows"]}, {"already_at_fill"})
        self.assertEqual((again["backup"], self.db.read_bytes()), (None, before))

    def test_an_order_that_does_not_match_leaves_the_record_and_says_why(self):
        good = self.answers["crs-real"]
        for change, reason in (({"symbol": "XXX"}, "symbol"), ({"side": "buy"}, "side"), ({"filled_qty": "2"}, "quantity"),
                               ({"filled_qty": None}, "quantity"), ({"status": "canceled"}, "status"),
                               ({"filled_avg_price": None}, "price"), ({"filled_at": "2026-12-02T14:30:00Z"}, "time"),
                               ({"filled_at": "2026-12-20T14:30:00Z"}, "time")):
            with self.subTest(change=change):
                self.answers["crs-real"] = {**good, **change}
                rows = {r["ticker"]: r for r in self.run_repair()["rows"]}
                self.assertEqual((rows["CRS"]["status"], rows["NXT"]["status"]), ("left", "repaired"))
                self.assertIn(reason, rows["CRS"]["reason"])
        self.run_repair(apply=True)
        self.assertEqual(self.record(self.rids["CRS"])["result_basis"], "decision")
        self.assertEqual(self.record(self.rids["NXT"])["result_basis"], "fill")

    def test_an_unreadable_order_an_unknown_record_and_a_shared_order_are_left(self):
        del self.answers["nxt-real"]
        self.orders["ptr_missing"] = "z"
        out = {r["record_id"]: r for r in self.run_repair()["rows"]}
        self.assertEqual((out["ptr_missing"]["status"], out[self.rids["NXT"]]["status"]), ("left", "left"))
        self.orders = dict.fromkeys(self.rids.values(), "crs-real")
        self.assertEqual({r["status"] for r in self.run_repair()["rows"]}, {"left"})

    def test_spy_is_compared_over_the_window_the_position_was_really_held(self):
        self.run_repair(apply=True)
        record = self.record(self.rids["CRS"])
        spy = {"2026-11-25": (100.0, 101.0), "2026-12-03": (102.0, 103.0), "2026-12-04": (104.0, 105.0)}
        pl.attach_held_spy([record], lambda _t, day: spy[day.isoformat()])
        self.assertEqual(record["spy_window_pct"], 5.0)


class NeverClosedTests(RepairCase):
    """2026-10-22: no monitor ran, so four same-day trades were closed the next morning and kept no result."""

    def setUp(self):
        super().setUp()
        day = date(2026, 10, 22)
        self.rid = ledger.record_id(day, "trade", "yankos", "MIAX", "rsi2_mean_reversion", "short")
        self.trade = {"record_id": self.rid, "session_date": day.isoformat(), "kind": "trade", "agent": "yankos",
                      "ticker": "MIAX", "playbook": "rsi2_mean_reversion", "direction": "short", "entry_price": 34.91,
                      "entry_at": "2026-10-22T16:31:40.685467719Z", "exit_price": None, "exit_at": None,
                      "exit_reason": "unknown", "exit_reason_inferred": False, "holding_class": "day",
                      "result_pct": None, "complete": False}
        with closing(ledger.connect(self.db)) as conn:
            ledger.store(conn, [self.trade])
        self.orders = {self.rid: "miax-real"}
        self.answers["miax-real"] = self.answer("MIAX", "buy", "35.39", filled_qty="7", filled_at="2026-10-23T13:30:00Z")
        self.entry = {"id": "in", "symbol": "MIAX", "side": "sell", "status": "filled", "filled_avg_price": "34.91",
                      "filled_qty": "7", "filled_at": "2026-10-22T16:31:40.685467719Z"}
        self.entries = [self.entry, {**self.entry, "symbol": "AMD"}]

    def run_repair(self, apply=False):
        return repair.run(self.root, self.orders, self.answers.__getitem__, apply=apply, session_orders=lambda _d: self.entries)

    def test_it_gets_the_real_fill_and_says_it_closed_late(self):
        before = self.db.read_bytes()
        dry = self.run_repair()
        self.assertEqual((dry["rows"][0]["status"], dry["rows"][0]["after_pct"], dry["backup"]), ("repaired", -1.375, None))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertIn("| MIAX |", repair.render(dry))
        out = self.run_repair(apply=True)
        got = self.record(self.rid)
        self.assertEqual({k: got[k] for k in ("complete", "result_pct", "result_basis", "exit_price", "exit_session",
                                              "exit_at", "exit_reason", "exit_order_id", "result_at_decision_pct")},
                         {"complete": True, "result_pct": -1.375, "result_basis": "fill", "exit_price": 35.39,
                          "exit_session": "2026-10-23", "exit_at": "2026-10-23T13:30:00Z", "exit_reason": "late_close",
                          "exit_order_id": "miax-real", "result_at_decision_pct": None})
        self.assertEqual(got["holding_class"], "day")                  # the plan it was opened with stays
        self.assertEqual(out["reports_refreshed"], [])                 # the day's report is right: nothing closed that day
        with closing(sqlite3.connect(out["backup"])) as conn:
            self.assertFalse(self.record(self.rid, conn)["complete"])
        before = self.db.read_bytes()
        again = self.run_repair(apply=True)
        self.assertEqual((again["rows"][0]["status"], again["backup"], self.db.read_bytes()), ("already_at_fill", None, before))
        self.assertIn("| MIAX |", repair.render(again))

    def test_the_real_stamps_of_the_four_match_although_alpaca_rounds_them(self):
        # the ledger keeps nanoseconds (cut to microseconds when read), Alpaca's list now gives rounded microseconds
        for symbol, side, price, kept, listed in (
                ("INCY", "buy", 116.07, "2026-10-22T14:21:00.081033937Z", "2026-10-22T14:21:00.081034Z"),
                ("ROKU", "buy", 158.98, "2026-10-22T14:05:51.675107823Z", "2026-10-22T14:05:51.675108Z"),
                ("MIAX", "sell", 34.91, "2026-10-22T16:31:40.685467719Z", "2026-10-22T16:31:40.685468Z"),
                ("AMD", "buy", 515.59, "2026-10-22T14:46:10.921038452Z", "2026-10-22T14:46:10.921038Z")):
            record = {"ticker": symbol, "direction": "long" if side == "buy" else "short", "entry_price": price,
                      "entry_at": kept}
            order = {"symbol": symbol, "side": side, "status": "filled", "filled_avg_price": str(price), "filled_qty": "2"}
            with self.subTest(symbol=symbol):
                self.assertEqual((repair._opened_position(record, [{**order, "filled_at": listed}]) or {}).get("qty"), "2")
                seconds = kept[:20]                                   # another fill, 2 ms away, is not this entry
                far = f"{seconds}{float('0.' + kept[20:-1]) + 0.002:.6f}".replace(seconds + "0.", seconds) + "Z"
                self.assertIsNone(repair._opened_position(record, [{**order, "filled_at": far}]))
                self.assertIsNone(repair._opened_position(record, [{**order, "filled_at": None}]))
                self.assertIsNone(repair._opened_position(record, [{**order, "filled_at": listed[:-1]}]))  # no zone

    def test_the_ledgers_next_rounds_keep_it(self):
        self.run_repair(apply=True)
        kept = self.record(self.rid)
        with closing(ledger.connect(self.db)) as conn:
            ledger.store(conn, [self.trade])                           # the same session recorded again, still unknown
            ledger.complete_held(conn, self.log)
            for day in (date(2026, 10, 23), date(2026, 12, 15)):
                self.assertEqual([w for w in ledger.attach_closing_orders(conn, self.root / "output", day)
                                  if w["symbol"] == "MIAX"], [])
                ledger.record_exit_fills(conn, self.log, lambda _i: {"status": "canceled"})
                ledger.apply_exit_fills(conn, self.log)
            self.assertEqual(ledger.late_closes(conn), {})
        self.assertEqual(self.record(self.rid), kept)

    def test_the_closing_order_is_checked_against_the_entry_order(self):
        good, entry = self.answers["miax-real"], self.entry
        for change, reason in (({"symbol": "XXX"}, "symbol"), ({"side": "sell"}, "side"), ({"filled_qty": "6"}, "quantity"),
                               ({"status": "canceled"}, "status"), ({"filled_at": "2026-10-22T16:00:00Z"}, "time"),
                               ({"filled_at": "2026-10-30T14:30:00Z"}, "time"),
                               ({"filled_at": "2026-10-22T19:00:00Z"}, "its own session")):
            with self.subTest(change=change):
                self.answers["miax-real"] = {**good, **change}
                row = self.run_repair()["rows"][0]
                self.assertEqual(row["status"], "left")
                self.assertIn(reason, row["reason"])
        self.answers["miax-real"] = good
        for entries in ([], [entry, {**entry, "id": "in2"}], [{**entry, "filled_avg_price": "35.00"}],
                        [{**entry, "filled_at": "2026-10-22T17:00:00Z"}], [{**entry, "side": "buy"}]):
            with self.subTest(entries=entries):
                self.entries = entries
                row = self.run_repair(apply=True)["rows"][0]
                self.assertEqual(row["status"], "left")
                self.assertIn("entry order", row["reason"])
        self.assertIsNone(self.record(self.rid)["result_pct"])

    def test_one_still_held_or_not_asked_for_is_not_touched(self):
        for more in ({"holding_horizon_sessions": 5, "exit_reason": "held_on_horizon"}, {"exit_order_id": "own"}):
            with self.subTest(more=more), closing(sqlite3.connect(self.db)) as conn:
                conn.execute("UPDATE paper_trade_ledger SET record_json=? WHERE record_id=?",
                             (json.dumps({**self.trade, **more}), self.rid))
                conn.commit()
                self.assertEqual(self.run_repair(apply=True)["rows"][0]["status"], "left")
        self.orders = {}
        self.assertEqual(self.run_repair(apply=True)["rows"], [])
        self.assertIsNone(self.record(self.rid)["result_pct"])


class ReadersTests(RepairCase):
    DAYS = pd.to_datetime(["2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03",
                           "2026-12-04", "2026-12-07", "2026-12-08"])

    def fills(self):
        with closing(sqlite3.connect(self.db)) as conn:
            return fs.exit_fills(conn), fs.late_sessions(conn)

    def case(self, **more):
        return {**json.loads(self.log.read_text(encoding="utf-8").splitlines()[0]), "state": "closed", **more}

    def test_every_shadow_reads_the_order_that_really_closed_the_position(self):
        self.assertEqual(self.fills()[0]["CRS-rejected"], None)
        self.run_repair(apply=True)
        fills, sessions = self.fills()
        self.assertEqual((fills["CRS-rejected"], fills["crs-real"], sessions), (110.0, 110.0, {
            "CRS-rejected": "2026-12-04", "NXT-rejected": "2026-12-04"}))
        self.assertEqual(ss.real_result(self.case(), fills), (10.0, "fill"))
        flip = next(f for f in fs.flips(self.log, fills) if f["ticker"] == "CRS")
        self.assertEqual((flip["closed_result_pct"], flip["closed_result_basis"]), (10.0, "fill"))
        self.assertEqual(flip["session_date"], "2026-12-03")        # the flip itself stays on its own day

    def test_the_stop_of_a_late_close_is_dated_when_it_really_left(self):
        found = rs.events([self.case(close_reason="scaled_stop", filled_session="2026-12-04")], lambda _t: None,
                          {"CRS-rejected": 95.0})
        self.assertEqual([(e["stop_date"], e["level"]) for e in found], [("2026-12-04", 95.0)])

    def test_the_profit_lock_compares_spy_from_the_real_exit_and_keeps_the_registered_day(self):
        stock = pd.DataFrame({"Open": 110.0, "High": 111.0, "Low": 109.0, "Close": 110.0}, index=self.DAYS)
        stock.iloc[0] = [100.0, 111.0, 99.9, 110.0]
        level = [400.0] * 6 + [404.0] * 3                              # SPY opens 1% higher on 12/04
        spy = pd.DataFrame({k: level for k in ("Open", "High", "Low", "Close")}, index=self.DAYS)
        frames = lambda t: spy if t == "SPY" else stock  # noqa: E731
        case = self.case(horizon_sessions=9)
        early = pls.live_events([case], frames, {"CRS-rejected": 110.0}, spy)[0]
        late = pls.live_events([{**case, "filled_session": "2026-12-04"}], frames, {"CRS-rejected": 110.0}, spy)[0]
        self.assertEqual((early["exit_minus_held_pct"], late["exit_minus_held_pct"]), (1.0, 0.0))
        self.assertEqual((late["exit_session"], late["fill_session"]), ("2026-12-03", "2026-12-04"))

    def test_the_fill_summary_and_the_days_report_follow(self):
        row = {"agent": "yankos", "ticker": "CRS", "direction": "long", "playbook": "support_bounce_swing", "tier": "t",
               "result_pct": 14.5, "result_at_decision_pct": 14.5, "exit_order_id": "CRS-rejected", "entry_price": 100.0,
               "status": "pending_new", "reason": "flip", "exit_rule": None, "entry_time_ny": None}
        report = psr.build(self.root / "output", date(2026, 12, 3), spy_move=0.5)
        folder = self.root / "output" / "paper_session"
        folder.mkdir(parents=True)
        (folder / "session_report_20261203.json").write_text(json.dumps({**report, "closed_positions": [row]}),
                                                             encoding="utf-8")
        self.run_repair(apply=True)
        saved = json.loads((folder / "session_report_20261203.json").read_text(encoding="utf-8"))["closed_positions"][0]
        self.assertEqual((saved["result_pct"], saved["result_basis"]), (10.0, "fill"))
        with closing(sqlite3.connect(self.db)) as conn:
            summary = ledger.exit_fill_summary(conn, self.log)
        self.assertEqual((summary["not_filled"], summary["overall"]["exits"], summary["overall"]["mean_at_fill_pct"]),
                         (0, 2, -5.0))


if __name__ == "__main__":
    unittest.main()
