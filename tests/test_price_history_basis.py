"""One price basis per stored history (2026-12-24): Yahoo's mixed split bases are found, never stored, never filled in."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

import pandas as pd

import price_history_repair as repair
import price_history_store as phs

QUIET = {"pause": 0, "progress": lambda _m: None, "retry": False}


def bars(closes: list[float], volumes: list[float] | None = None, *, start: str = "2026-09-01",
         splits: dict[int, float] | None = None) -> pd.DataFrame:
    index = pd.bdate_range(start, periods=len(closes), name="Date")
    frame = pd.DataFrame({"Open": closes, "High": [c * 1.03 for c in closes], "Low": [c * 0.97 for c in closes],
                          "Close": closes, "Adj Close": closes, "Volume": volumes or [1_000_000.0] * len(closes)},
                         index=index)
    if splits is not None:
        frame["Stock Splits"] = [splits.get(i, 0.0) for i in range(len(closes))]
    return frame


def kinds(frame: pd.DataFrame) -> list[str]:
    return [fault["kind"] for fault in phs.basis_faults(frame)]


class RuleTests(unittest.TestCase):
    def test_single_sessions_on_another_basis_are_found_one_by_one(self):
        # NFE, 2026-07-28..08-12: four sessions already divided by the split of 09-14, their neighbours not
        closes = [0.337, 0.330, 16.25, 0.331, 0.323, 0.336, 17.35, 0.334, 0.343, 17.70, 0.342, 16.45, 0.329]
        volumes = [2.2e6, 2.0e6, 43436, 1.8e6, 1.7e6, 1.4e6, 25626, 0.7e6, 1.0e6, 33590, 1.3e6, 37732, 1.0e6]
        frame = bars(closes, volumes)
        faults = phs.basis_faults(frame)
        self.assertEqual({f["kind"] for f in faults}, {"other_basis"})
        self.assertEqual([f["start"] for f in faults], [frame.index[i].date() for i in (2, 6, 9, 11)])
        self.assertEqual(phs.one_basis(frame, faults)["Close"].max(), 0.343)

    def test_a_reverse_split_not_carried_back_is_a_step(self):
        # SPWR 2026-11-18: 1-for-35, everything before it left on the old basis
        frame = bars([0.10, 0.10, 0.097, 0.099, 0.097, 0.097, 4.19, 3.9], [7.7e6] * 6 + [0.8e6, 0.35e6])
        faults = phs.basis_faults(frame)
        self.assertEqual([(f["kind"], f["start"]) for f in faults], [("not_carried_back", frame.index[6].date())])
        self.assertEqual(list(phs.one_basis(frame, faults)["Close"]), [4.19, 3.9])  # the older basis is unknown

    def test_a_genuine_jump_is_left_alone(self):
        # as ABVX 2025-07-23, up 6.9 times: many times the usual shares traded
        frame = bars([1.0, 1.0, 1.1, 1.0, 1.1, 1.05, 16.0, 12.0], [2e4] * 6 + [4e7, 1e7])
        faults = phs.basis_faults(frame)
        self.assertEqual([f["kind"] for f in faults], ["move"])
        self.assertEqual(len(phs.one_basis(frame, faults)), 8)

    def test_a_genuine_crash_is_left_alone_and_only_a_matching_split_makes_it_a_fault(self):
        closes, volumes = [30.0] * 6 + [6.0, 5.8], [1e6] * 6 + [2e7, 8e6]
        self.assertEqual(kinds(bars(closes, volumes)), ["unclear"])  # the stored file does not know the splits
        self.assertEqual(kinds(bars(closes, volumes, splits={})), ["move"])
        self.assertEqual(kinds(bars(closes, volumes, splits={6: 0.2})), ["carried_back_twice"])  # PBM 2026-01-20
        # AEON 2025-02-26: 1-for-72 that day and a real fall of 71%: the split does not explain the fall
        self.assertEqual(kinds(bars(closes, volumes, splits={6: 1 / 72})), ["move"])

    def test_a_split_event_outranks_the_volume(self):
        closes, volumes = [0.10] * 6 + [3.05, 2.9], [3e5] * 6 + [4.7e6, 1e5]  # GITS 2025-01-27, a busy split day
        self.assertEqual(kinds(bars(closes, volumes, splits={6: 1 / 30})), ["not_carried_back"])

    def test_a_split_and_a_real_fall_days_later_are_not_a_mixed_stretch(self):
        # PARA 2026-10-28: 1-for-10 not carried back, and on 11-04 a real fall of 88%
        frame = bars([0.42] * 6 + [3.36, 3.3, 3.4, 3.3, 0.39, 0.38], [8e4] * 6 + [2.5e5, 9e5, 9e5, 9e5, 6e7, 2e7],
                     splits={6: 0.1})
        self.assertEqual(kinds(frame), ["not_carried_back", "move"])

    def test_sessions_on_the_old_basis_right_beside_the_split_day_are_a_stretch_not_two_steps(self):
        # code review 2026-12-24: the split within five days "explained" the first jump, so the good years before it were
        # left out and, on a busy split day, the two wrong sessions stayed
        for name, split, usual in (("quiet", 22, 3e4), ("busy", 22, 3e5), ("the split day itself", 20, 3e4)):
            with self.subTest(name):
                frame = bars([4.0] * 20 + [0.1, 0.1] + [4.0] * 22, [2.5e4] * 20 + [1e6] * 2 + [usual] + [2.5e4] * 21,
                             splits={split: 1 / 40})
                self.assertEqual(kinds(frame), ["other_basis"])
                kept = phs.one_basis(frame, phs.basis_faults(frame))
                self.assertEqual((len(kept), kept["Close"].min()), (42, 4.0))

    def test_a_close_of_zero_is_not_a_jump_and_stops_nothing(self):
        self.assertEqual(kinds(bars([1.0] * 6 + [0.0, 1.0, 1.0], splits={6: 1 / 40})), [])

    def test_no_volume_before_the_jump_is_unclear_not_a_fault(self):
        frame = bars([10.8] * 6 + [38.0, 37.0], [0.0] * 6 + [2e6, 1e5])  # KELYB 2026-02-05
        self.assertEqual(kinds(frame), ["unclear"])
        self.assertEqual(len(phs.one_basis(frame, phs.basis_faults(frame))), 8)

    def test_an_unknown_volume_on_the_day_is_unclear_not_a_quiet_day(self):
        frame = bars([1.0] * 6 + [16.0, 12.0], [2e4] * 6 + [float("nan"), 1e7])
        self.assertEqual(kinds(frame), ["unclear"])

    def test_moves_below_three_times_are_never_judged(self):
        self.assertEqual(kinds(bars([10.0] * 6 + [25.0, 9.0])), [])


class DownloadTests(unittest.TestCase):
    def test_a_split_on_a_day_without_a_close_goes_to_the_next_session(self):
        # ENLV: Yahoo gives the split on 2026-10-27, a day without prices; the jump is on 10-28
        nan = float("nan")
        index = pd.to_datetime(["2026-10-23", "2026-10-26", "2026-10-27", "2026-10-28"])
        columns = pd.MultiIndex.from_product([["ENLV"], [*phs.COLUMNS, phs.SPLITS]])
        raw = pd.DataFrame([[0.17] * 5 + [6e5, 0.0], [nan] * 7, [nan] * 6 + [0.0625], [2.61] * 5 + [4e4, 0.0]],
                           index=index, columns=columns)
        with mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(download=lambda *a, **k: raw)}):
            frame = phs._download(["ENLV"], date(2026, 10, 1))["ENLV"]
        self.assertEqual([str(d) for d in frame.index.date], ["2026-10-23", "2026-10-28"])
        self.assertEqual(list(frame[phs.SPLITS]), [0.0, 0.0625])


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def stored(self) -> pd.DataFrame:
        frame = phs.load("ABC", self.dir)
        assert frame is not None
        return frame

    def run_update(self, answers: list[pd.DataFrame | None], today: date) -> dict:
        calls = iter(answers)

        def download(symbols, start):
            frame = next(calls)
            return {} if frame is None else {"ABC": frame[frame.index.date >= start]}

        return phs.update(["ABC"], self.dir, today=today, download=download, **QUIET)

    def test_a_first_read_with_mixed_sessions_leaves_them_out_and_says_so(self):
        closes = [0.33, 0.33, 16.25, 0.33, 0.32] + [0.33] * 25
        status = self.run_update([bars(closes, [2e6, 2e6, 4e4, 2e6, 2e6] + [2e6] * 25)], date(2026, 10, 12))
        self.assertEqual(len(self.stored()), 29)
        self.assertLess(self.stored()["Close"].max(), 1)
        self.assertNotIn("Stock Splits", self.stored().columns)
        self.assertEqual(status["basis"]["sessions_unknown"], 1)
        record = json.loads((self.dir / phs.UNKNOWN_FILE).read_text(encoding="utf-8"))
        self.assertEqual(record["ABC"]["sessions"], ["2026-09-03"])

    def test_an_old_step_keeps_the_history_since_it(self):
        frame = bars([0.1] * 10 + [4.0] * 20, [1e6] * 10 + [2e4] * 20, splits={10: 1 / 40})
        self.run_update([frame], date(2026, 10, 12))
        self.assertEqual((len(self.stored()), self.stored()["Close"].min()), (20, 4.0))
        record = json.loads((self.dir / phs.UNKNOWN_FILE).read_text(encoding="utf-8"))
        self.assertEqual(record["ABC"]["before"], "2026-09-15")

    def test_a_split_yahoo_has_not_carried_back_yet_waits_and_heals(self):
        old = bars([0.1] * 20, [1e6] * 20)
        self.run_update([old], date(2026, 9, 28))
        # the split day: the overlap still agrees, only the new session is on the new basis
        mixed = bars([0.1] * 20 + [4.0], [1e6] * 20 + [3e4], splits={20: 1 / 40})
        status = self.run_update([mixed, mixed], date(2026, 9, 29))
        self.assertEqual((len(self.stored()), self.stored()["Close"].max()), (20, 0.1))  # the new session waits
        self.assertEqual((status["basis"]["waiting"], status["behind"]), (["ABC"], ["ABC"]))
        healed = bars([4.0] * 20 + [4.0, 4.1], [2.5e4] * 20 + [3e4, 3e4], splits={20: 1 / 40})
        status = self.run_update([healed, healed], date(2026, 9, 30))
        self.assertEqual((len(self.stored()), self.stored()["Close"].min()), (22, 4.0))
        self.assertEqual(status["basis"]["waiting"], [])
        self.assertFalse(json.loads((self.dir / phs.UNKNOWN_FILE).read_text(encoding="utf-8")))

    def test_a_full_read_without_an_answer_keeps_the_stored_history(self):
        # before: the five years were replaced by the last week
        self.run_update([bars([10.0] * 20)], date(2026, 9, 28))
        status = self.run_update([bars([5.0] * 21), None], date(2026, 9, 29))
        self.assertEqual((len(self.stored()), self.stored()["Close"].iloc[-1]), (20, 10.0))
        self.assertEqual(status["counts"]["no_answer"], 1)

    def test_a_full_read_that_fails_does_not_stop_the_other_symbols(self):
        self.run_update([bars([10.0] * 20)], date(2026, 9, 28))
        bars([20.0] * 20).to_csv(phs._path(self.dir, "XYZ"), compression="gzip")

        def download(symbols, start):
            if len(symbols) == 1:
                raise ConnectionError("Yahoo")
            return {"ABC": bars([5.0] * 21), "XYZ": bars([20.0] * 21)}

        status = phs.update(["ABC", "XYZ"], self.dir, today=date(2026, 9, 29), download=download, **QUIET)
        self.assertEqual((status["counts"]["updated"], status["counts"]["no_answer"]), (1, 1))
        self.assertEqual((len(self.stored()), self.stored()["Close"].iloc[-1]), (20, 10.0))

    def test_a_file_another_program_is_reading_is_still_written(self):
        # Windows lets nobody replace an open file; writing into it was always possible
        self.run_update([bars([10.0] * 20)], date(2026, 9, 28))
        with mock.patch.object(phs.os, "replace", side_effect=PermissionError), mock.patch.object(phs.time, "sleep"):
            self.run_update([bars([10.0] * 21)], date(2026, 9, 29))
        self.assertEqual(len(self.stored()), 21)
        self.assertEqual([p.name for p in self.dir.glob("*.tmp")], [])

    def test_faults_already_stored_are_left_to_the_repair(self):
        # the nightly must not re-read hundreds of old files by itself: the repair needs the owner's yes
        frame = bars([0.33] * 3 + [16.25] + [0.33] * 26, [2e6] * 3 + [4e4] + [2e6] * 26)
        frame.to_csv(phs._path(self.dir, "ABC"), compression="gzip")
        self.run_update([bars([0.33] * 31)[-6:]], date(2026, 10, 13))  # one answer: a second read would fail here
        self.assertEqual((len(self.stored()), self.stored()["Close"].max()), (31, 16.25))


class RepairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dir = self.root / "price_history"
        self.dir.mkdir()
        mixed = bars([0.33] * 3 + [16.25] + [0.33] * 26, [2e6] * 3 + [4e4] + [2e6] * 26)
        crash = bars([30.0] * 6 + [6.0] * 24, [1e6] * 6 + [2e7] * 24)
        for symbol, frame in {"BAD": mixed, "CRASH": crash, "FINE": bars([10.0] * 30), "GONE": mixed}.items():
            frame.to_csv(phs._path(self.dir, symbol), compression="gzip")
        self.before = {p.name: p.read_bytes() for p in self.dir.iterdir()}

    def test_the_dry_run_lists_and_changes_nothing(self):
        def download(symbols, start):
            raise AssertionError("a dry run asks nobody")

        report = repair.repair(self.dir, download=download, progress=lambda _m: None)
        self.assertEqual([(r["symbol"], r["status"]) for r in report["symbols"]],
                         [("BAD", "fault"), ("CRASH", "to_judge"), ("GONE", "fault")])
        self.assertEqual({p.name: p.read_bytes() for p in self.dir.iterdir()}, self.before)

    def test_apply_backs_up_rereads_and_marks_unknown_what_stays_wrong(self):
        healed = bars([16.5] * 30, [4e4] * 30, splits={})
        crash = bars([30.0] * 6 + [6.0] * 24, [1e6] * 6 + [2e7] * 24, splits={})
        report = repair.repair(self.dir, apply=True, backup=self.root / "backup", pause=0, progress=lambda _m: None,
                            today=date(2026, 10, 12), download=lambda s, d: {"BAD": healed, "CRASH": crash})
        outcome = {r["symbol"]: r["outcome"] for r in report["symbols"]}
        self.assertEqual(outcome, {"BAD": "replaced", "CRASH": "genuine", "GONE": "marked_unknown"})
        self.assertEqual(phs.load("BAD", self.dir)["Close"].min(), 16.5)
        self.assertEqual(len(phs.load("GONE", self.dir)), 29)
        for name in ("CRASH.csv.gz", "FINE.csv.gz"):
            self.assertEqual((self.dir / name).read_bytes(), self.before[name])
        self.assertEqual((self.root / "backup" / "BAD.csv.gz").read_bytes(), self.before["BAD.csv.gz"])
        self.assertFalse((self.root / "backup" / "CRASH.csv.gz").exists())

    def test_a_history_cut_earlier_is_asked_for_again_and_grows_when_yahoo_has_settled(self):
        bars([4.0] * 20, start="2026-09-15").to_csv(phs._path(self.dir, "CUT"), compression="gzip")
        phs._record_unknown(self.dir, {"CUT": {"sessions": [], "before": "2026-09-15", "left_out": 10, "kinds": []}})
        row = next(r for r in repair.repair(self.dir)["symbols"] if r["symbol"] == "CUT")
        self.assertEqual(row["status"], "left_out")
        repair.repair(self.dir, apply=True, backup=self.root / "backup", pause=0, progress=lambda _m: None,
                   today=date(2026, 10, 12), download=lambda s, d: {"CUT": bars([4.0] * 30, splits={})})
        self.assertEqual(len(phs.load("CUT", self.dir)), 30)
        self.assertNotIn("CUT", json.loads((self.dir / phs.UNKNOWN_FILE).read_text(encoding="utf-8")))

    def test_a_busy_split_day_still_young_waits_instead_of_passing_as_genuine(self):
        frame = bars([0.10] * 25 + [3.05] * 5, [3e5] * 25 + [4.7e6] * 5, splits={25: 1 / 30})
        frame.drop(columns=phs.SPLITS).to_csv(phs._path(self.dir, "YOUNG"), compression="gzip")
        report = repair.repair(self.dir, apply=True, backup=self.root / "backup", pause=0, progress=lambda _m: None,
                               today=date(2026, 10, 12), download=lambda s, d: {"YOUNG": frame})
        row = next(r for r in report["symbols"] if r["symbol"] == "YOUNG")
        self.assertEqual((row["status"], row["outcome"]), ("to_judge", "waiting"))
        self.assertEqual(phs.load("YOUNG", self.dir)["Close"].max(), 0.10)

    def test_a_short_answer_replaces_nothing(self):
        # one month for a stock with a longer history (a cut answer, or a ticker another company has taken)
        report = repair.repair(self.dir, apply=True, backup=self.root / "backup", pause=0, progress=lambda _m: None,
                               today=date(2026, 10, 12), download=lambda s, d: {"BAD": bars([16.5] * 5, start="2026-10-05",
                                                                                          splits={})})
        self.assertEqual(next(r for r in report["symbols"] if r["symbol"] == "BAD")["outcome"], "short_answer")
        self.assertEqual(phs._path(self.dir, "BAD").read_bytes(), self.before["BAD.csv.gz"])

    def test_apply_refuses_while_the_nightly_runs_or_when_nobody_can_tell(self):
        for answer in ({"return_value": ["python.exe daily_pipeline.py run --full-market"]}, {"side_effect": OSError("?")}):
            with mock.patch.object(repair, "busy_programs", **answer), mock.patch.object(repair, "repair") as work:
                self.assertEqual(repair.main(["--dir", str(self.dir), "--apply"]), 2)
            work.assert_not_called()

    def test_apply_changes_nothing_when_yahoo_is_down(self):
        report = repair.repair(self.dir, apply=True, backup=self.root / "backup", pause=0, progress=lambda _m: None,
                            today=date(2026, 10, 12), download=lambda s, d: {})
        self.assertEqual({r["outcome"] for r in report["symbols"]}, {"no_answer"})
        self.assertEqual({p.name: p.read_bytes() for p in self.dir.glob("*.gz")}, self.before)


if __name__ == "__main__":
    unittest.main()
