"""T3 volume basis lab (method approved by the owner 2026-12-15): replay, unknowns, the one test (no network)."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import volume_basis_lab as lab

DAY = date(2026, 12, 14)


def session_days(count: int, last: date) -> list[date]:
    out, day = [], last
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day -= timedelta(days=1)
    return sorted(out)


def bar(day: date, slot: int, o: float, c: float, v: float) -> dict:
    start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=lab.NEW_YORK) + timedelta(minutes=15 * slot)
    return {"t": start, "o": o, "h": max(o, c) + 0.01, "l": min(o, c) - 0.01, "c": c, "v": v}


def rising(volume, days: int = 21, today_volume=None) -> list[dict]:
    """A steady climb: every candle breaks the one before it upwards. ``volume(slot)`` per slot of the day."""
    out, price = [], 100.0
    for day in session_days(days, DAY):
        for slot in range(26):
            v = (today_volume or volume)(slot) if day == DAY else volume(slot)
            out.append(bar(day, slot, price, price + 0.1, v))
            price += 0.1
    return out


FLAT_SPY = [bar(DAY, slot, 500.0, 500.0, 1000.0) for slot in range(26)]


class ReplayTests(unittest.TestCase):
    def test_a_quiet_midday_break_passes_the_same_slot_first(self):
        # the last hour before today trades ten times the rest, so the last-20 average is high all morning
        def busy_close(slot):
            return 1000.0 if slot >= 22 else 100.0
        out = lab.replay(rising(busy_close), FLAT_SPY, DAY, "long")
        self.assertEqual(out["same_slot"]["entry_at"], "10:15")  # bar 09:45 is seen at 10:16: the 10:15 bar's open
        self.assertNotEqual(out["last_bars"]["entry_at"], "10:15")
        self.assertTrue(out["known"])

    def test_the_result_runs_to_1545_over_spy(self):
        out = lab.replay(rising(lambda slot: 100.0), FLAT_SPY, DAY, "long")["same_slot"]
        bars = {b["t"].strftime("%H:%M"): b["o"] for b in rising(lambda slot: 100.0) if b["t"].date() == DAY}
        self.assertAlmostEqual(out["excess_pct"], (bars["15:45"] / bars["10:15"] - 1) * 100, places=6)
        spy = [dict(b, o=500.0 + k) for k, b in enumerate(FLAT_SPY)]
        less = lab.replay(rising(lambda slot: 100.0), spy, DAY, "long")["same_slot"]
        self.assertLess(less["excess_pct"], out["excess_pct"])

    def test_no_entry_is_zero_and_known(self):
        out = lab.replay(rising(lambda slot: 100.0), FLAT_SPY, DAY, "short")  # nothing ever breaks down
        self.assertTrue(out["known"])
        self.assertEqual((out["last_bars"]["entry_at"], out["last_bars"]["excess_pct"]), (None, 0.0))

    def test_too_few_sessions_for_the_slot_is_unknown_for_both(self):
        out = lab.replay(rising(lambda slot: 100.0, days=6), FLAT_SPY, DAY, "long")
        self.assertEqual((out["known"], out["reason"]), (False, "same_slot_unknown"))

    def test_a_failed_check_waits_even_when_another_is_unknown(self):
        self.assertIs(lab.passes({"trigger": True, "momentum": False}, None), False)
        self.assertIsNone(lab.passes({"trigger": True, "momentum": True}, None))
        self.assertIs(lab.passes({"trigger": True, "momentum": True}, 1.0), True)

    def test_a_missing_entry_bar_or_session_is_unknown(self):
        bars = [b for b in rising(lambda slot: 100.0)
                if not (b["t"].date() == DAY and b["t"].strftime("%H:%M") == "10:15")]
        self.assertFalse(lab.replay(bars, FLAT_SPY, DAY, "long")["known"])
        self.assertEqual(lab.replay([], FLAT_SPY, DAY, "long")["reason"], "no_session_bars")

    def test_the_half_session_ends_at_its_own_close(self):
        half = date(2026, 11, 27)
        self.assertEqual(lab.clock(half), ("12:00", "12:45"))
        self.assertEqual(lab.clock(DAY), ("15:00", "15:45"))


class JudgeTests(unittest.TestCase):
    @staticmethod
    def rows(diff, sessions=35, per=10, changed=4, approved=True, unknown=0):
        out = []
        for s in range(sessions):
            for k in range(per):
                d = (diff + 0.01 * ((s % 5) - 2)) if k < changed else 0.0
                out.append({"session": f"s{s:02d}", "approved": approved, "known": True,
                            "last_bars": {"entry_at": None, "excess_pct": 0.0},
                            "same_slot": {"entry_at": "10:15" if k < changed else None, "excess_pct": d}})
            out += [{"session": f"s{s:02d}", "approved": True, "known": False}] * unknown
        return out

    def test_the_four_verdicts(self):
        self.assertEqual(lab.judge(self.rows(0.5))["verdict"], "same_slot_better")
        self.assertEqual(lab.judge(self.rows(-0.5))["verdict"], "last_bars_better")
        self.assertEqual(lab.judge(self.rows(0.1))["verdict"], "no_clear_difference")  # real but too small
        self.assertEqual(lab.judge(self.rows(0.5, sessions=24))["verdict"], "insufficient")
        self.assertEqual(lab.judge(self.rows(0.5, unknown=3))["verdict"], "insufficient")  # 3 of 13 unknown

    def test_approvals_must_agree(self):
        rows = self.rows(0.5, approved=False) + self.rows(-0.1, per=4, approved=True)
        self.assertEqual(lab.judge(rows)["verdict"], "no_clear_difference")


class SampleTests(unittest.TestCase):
    def test_only_what_miltos_will_still_judge_once_per_stock_and_side(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "scanner_config.json").write_text(json.dumps(
                {"paper_session": {"swing_long_playbooks": ["swing"]}}), encoding="utf-8")
            rows = [("2026-12-14", "shadow_candidate", "AAA", "long", "day"),
                    ("2026-12-14", "trade", "AAA", "long", "day2"),
                    ("2026-12-14", "trade", "BBB", "long", "swing"),
                    ("2026-12-14", "shadow_candidate", "BBB", "short", "swing"),
                    ("2026-12-14", "filter_blocked", "CCC", "long", "day"),
                    ("2026-11-26", "trade", "DDD", "long", "day"),   # Thanksgiving
                    ("2026-12-15", "trade", "EEE", "long", "day")]   # after the sample
            with closing(sqlite3.connect(root / "data" / "paper_learning.db")) as conn:
                conn.execute("CREATE TABLE paper_trade_ledger (session_date TEXT, kind TEXT, record_json TEXT)")
                conn.executemany("INSERT INTO paper_trade_ledger VALUES (?,?,?)", [
                    (s, k, json.dumps({"ticker": t, "direction": d, "playbook": p})) for s, k, t, d, p in rows])
                conn.commit()
            got = lab.sample(root)
        self.assertEqual([(r["ticker"], r["direction"], r["approved"]) for r in got],
                         [("AAA", "long", True), ("BBB", "short", False)])


class JarvisTests(unittest.TestCase):
    def test_jarvis_reads_the_stored_result_and_never_downloads(self):
        import jarvis_checks
        root = Path(lab.__file__).resolve().parent
        check = next(c for c in jarvis_checks.load_registry(root / "jarvis_checks.json") if c["id"] == "T3_volume_basis")
        self.assertIsNone(check["producer"])  # the bars come from Alpaca: only Claude runs the lab, with the owner's yes
        self.assertEqual(check["output"], lab.OUT.with_suffix(".json").as_posix())
        self.assertEqual(check["ready_values"], ["same_slot_better"])  # only a change asks for a decision
        self.assertIn(check["ready_values"][0], lab.VERDICT_GR)


class FetchTests(unittest.TestCase):
    def test_pages_are_joined_stored_once_and_a_missing_stock_is_recorded_as_empty(self):
        calls = []

        def get(query):
            calls.append(query)
            stamp = "2026-12-14T15:00:00Z" if "page_token" not in query else "2026-12-14T15:15:00Z"
            return {"bars": {"BRK.B": [{"t": stamp, "o": 1, "h": 1, "l": 1, "c": 1, "v": 5}]},
                    "next_page_token": None if "page_token" in query else "n"}

        with tempfile.TemporaryDirectory() as tmp:
            lab.download(["BRK-B", "GONE"], Path(tmp), get, pause=0)
            self.assertEqual(len(calls), 2)
            self.assertEqual((calls[0]["feed"], calls[0]["adjustment"], calls[0]["symbols"]),
                             ("sip", "split", "BRK.B,GONE"))
            self.assertEqual([b["t"].strftime("%H:%M") for b in lab.stored(Path(tmp), "BRK-B")], ["10:00", "10:15"])
            self.assertEqual(lab.stored(Path(tmp), "GONE"), [])
            lab.download(["BRK-B", "GONE"], Path(tmp), get, pause=0)
            self.assertEqual(len(calls), 2)

    def test_a_dropped_connection_is_tried_again_but_a_refusal_is_not(self):
        from urllib.error import HTTPError
        tries = []

        def dropped():
            tries.append(1)
            if len(tries) < 3:
                raise ConnectionResetError("dropped")
            return "ok"

        def refused():
            tries.append(1)
            raise HTTPError("u", 403, "no", None, None)

        self.assertEqual(lab.again(dropped, wait=0), "ok")
        tries.clear()
        with self.assertRaises(HTTPError):
            lab.again(refused, wait=0)
        self.assertEqual(len(tries), 1)


if __name__ == "__main__":
    unittest.main()
