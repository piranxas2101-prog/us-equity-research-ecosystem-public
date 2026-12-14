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

    def test_a_trade_without_a_result_is_not_touched(self):
        rid = ledger.record_id(date(2026, 10, 22), "trade", "yankos", "INCY", "p", "long")
        with closing(ledger.connect(self.db)) as conn:
            ledger.store(conn, [{"record_id": rid, "session_date": "2026-10-22", "kind": "trade", "ticker": "INCY",
                                 "direction": "long", "entry_price": 1.0, "result_pct": None, "complete": False}])
        self.orders[rid] = "crs-real-2"
        self.answers["crs-real-2"] = self.answer("INCY", "sell", "2")
        self.assertEqual({r["record_id"]: r["status"] for r in self.run_repair(apply=True)["rows"]}[rid], "left")
        self.assertIsNone(self.record(rid)["result_pct"])

    def test_spy_is_compared_over_the_window_the_position_was_really_held(self):
        self.run_repair(apply=True)
        record = self.record(self.rids["CRS"])
        spy = {"2026-11-25": (100.0, 101.0), "2026-12-03": (102.0, 103.0), "2026-12-04": (104.0, 105.0)}
        pl.attach_held_spy([record], lambda _t, day: spy[day.isoformat()])
        self.assertEqual(record["spy_window_pct"], 5.0)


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
