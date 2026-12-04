"""Owner 2026-12-02 (F4 yes, his note): after a held position is stopped out, buy it back if the setup stands again and
the numbers support it - measured in shadow only, no order, the live stop unchanged."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

import jarvis_checks
import reentry_shadow as rs
import sokratis_strategy_teacher as teacher

DAYS = pd.bdate_range("2026-11-02", periods=12)


def frame(closes: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(closes, columns=["Open", "High", "Low", "Close"], index=DAYS[:len(closes)])


FLAT = [(100.0, 100.5, 99.5, 100.0)]
# the stop session (11/03) closes below the stop level 95; 11/04 closes back above it; re-entry at the 11/05 open
BOUNCE = frame(FLAT + [(97.0, 97.0, 94.0, 94.5), (95.0, 96.5, 94.8, 96.0), (96.2, 97.0, 95.5, 96.5),
                       (96.5, 97.5, 96.0, 97.0), (97.0, 98.0, 96.5, 97.5), (97.5, 98.5, 97.0, 98.0),
                       (98.0, 99.5, 97.5, 99.0), (99.0, 99.5, 98.5, 99.0)])
SPY = frame([(400.0, 401.0, 399.0, 400.0)] * 12)
EVENT = {"family": "class", "agent": "yankos", "symbol": "AAA", "playbook": "support_bounce_swing",
         "direction": "long", "holding_class": "week", "giannis_score": 7.0, "atr_14_pct": 2.0, "entry_price": 100.0,
         "opened_session": "2026-11-02", "stop_date": "2026-11-03", "level": 95.0, "stop_result_pct": -5.0}
ROW = {"playbook_name": "support_bounce_swing", "signal_verdict": "candidate", "trade_direction": "long",
       "giannis_score": 7.0, "risk_level": "Low"}


def board(rows: list[dict] | None = None):
    def board_for(previous: date, session: date):
        return {"yankos": {"AAA": rows if rows is not None else [ROW]}, "periklis": {}}
    return board_for


class ReentryTests(unittest.TestCase):
    def test_close_back_beyond_the_stop_with_the_thesis_standing_reenters_at_the_next_open(self) -> None:
        out = rs.reenter(EVENT, BOUNCE, SPY, {}, board())
        gated = out["variants"]["gated"]
        self.assertEqual((gated["status"], gated["signal_date"], gated["entry_date"]),
                         ("reentered", "2026-11-04", "2026-11-05"))
        stop = gated["exits"]["stop"]
        self.assertAlmostEqual(stop["result_pct"], round((99.0 / 96.2 - 1) * 100, 3))
        self.assertAlmostEqual(stop["excess_pct"], stop["result_pct"])  # SPY flat
        self.assertEqual((stop["sessions_held"], stop["stopped_again"]), (5, False))

    def test_no_signal_in_the_window_and_a_window_not_stored_yet(self) -> None:
        down = frame(FLAT + [(97.0, 97.0, 94.0, 94.5)] + [(94.0, 94.5, 93.0, 93.5)] * 6)
        self.assertEqual(rs.reenter(EVENT, down, SPY, {}, board())["variants"]["gated"]["status"], "no_reentry")
        short = frame(FLAT + [(97.0, 97.0, 94.0, 94.5), (94.0, 94.5, 93.0, 93.5)])
        self.assertEqual(rs.reenter(EVENT, short, SPY, {}, board())["variants"]["price"]["status"], "pending")
        held = BOUNCE.iloc[:6]  # re-entered, but its 5 sessions are not all stored
        self.assertEqual(rs.reenter(EVENT, held, SPY, {}, board())["variants"]["gated"]["status"], "pending")

    def test_unknown_stays_unknown(self) -> None:
        out = rs.reenter(EVENT, BOUNCE, SPY, {}, lambda previous, session: None)  # no board that night
        self.assertEqual(out["variants"]["price"]["status"], "reentered")
        self.assertEqual(out["variants"]["thesis"]["status"], "unknown")
        self.assertEqual(out["variants"]["gated"]["status"], "unknown")
        not_on_board = rs.reenter(EVENT, BOUNCE, SPY, {}, lambda p, s: {"yankos": {}, "periklis": {}})
        self.assertEqual(not_on_board["variants"]["thesis"]["status"], "unknown")
        no_spy = rs.reenter(EVENT, BOUNCE, SPY.iloc[:2], {}, board())
        self.assertEqual(no_spy["variants"]["gated"]["status"], "unknown")
        self.assertEqual(rs.reenter({**EVENT, "atr_14_pct": None}, BOUNCE, SPY, {}, board())["status"], "unknown")

    def test_a_broken_thesis_or_a_market_shock_against_it_blocks_that_day(self) -> None:
        flip = [ROW, {**ROW, "trade_direction": "short"}]  # an opposite candidate: the thesis broke
        out = rs.reenter(EVENT, BOUNCE, SPY, {}, board(flip))
        self.assertEqual(out["variants"]["thesis"]["status"], "no_reentry")
        self.assertEqual(out["variants"]["price"]["status"], "reentered")
        shocked = rs.reenter(EVENT, BOUNCE, SPY, {date(2026, 11, 4): "down"}, board())["variants"]["gated"]
        self.assertEqual((shocked["status"], shocked["signal_date"]), ("reentered", "2026-11-05"))  # next close
        self.assertEqual(rs.reenter(EVENT, BOUNCE, SPY, {date(2026, 11, 4): "up"}, board())
                         ["variants"]["gated"]["signal_date"], "2026-11-04")  # an up shock is not against a long

    def test_short_is_mirrored(self) -> None:
        mirrored = frame([(200 - o, 200 - low, 200 - h, 200 - c) for o, h, low, c in BOUNCE.itertuples(index=False)])
        event = {**EVENT, "direction": "short", "level": 105.0}
        out = rs.reenter(event, mirrored, SPY, {}, board([{**ROW, "trade_direction": "short"}]))
        stop = out["variants"]["gated"]["exits"]["stop"]
        self.assertAlmostEqual(stop["result_pct"], round(-(101.0 / 103.8 - 1) * 100, 3))


def metrics(rows: list[dict]) -> dict:
    excess = [r["excess_pct"] for r in rows]
    wins = sum(x > 0 for x in excess)
    return {"known": len(rows), "days": len({r["session_date"] for r in rows}),
            "mean_excess_pct": round(sum(excess) / len(excess), 3) if excess else None,
            "beat_spy_wilson_lower_pct": 100.0 * wins / len(excess) - 10 if excess else None,
            "status": "judged" if len(rows) >= 30 else "insufficient_sample"}


def made(day: str, excess: float, agent: str = "yankos", family: str = "class", status: str = "reentered") -> dict:
    exits = {x: {"result_pct": excess, "excess_pct": excess, "exit_date": day, "sessions_held": 5,
                 "stopped_again": False} for x in rs.EXITS}
    variant = {"status": status, "signal_date": day, "entry_date": day if status != "no_reentry" else None,
               "exits": exits if status == "reentered" else {}}
    return {**EVENT, "family": family, "agent": agent, "stop_date": day, "status": "known",
            "variants": {v: dict(variant) for v in rs.VARIANTS}}


def sessions(n: int) -> list[str]:
    return [str(d.date()) for d in pd.bdate_range("2026-11-02", periods=n)]


class EvaluateTests(unittest.TestCase):
    def test_judged_once_on_the_first_registered_reentries_only(self) -> None:
        days = sessions(10)
        rows = [made(days[i % 10], 1.0 + (i % 3) / 10) for i in range(30)]
        result = rs.evaluate(rows, metrics, 0.5, today=date(2026, 12, 3))
        self.assertEqual(result["verdict"], "re-entry would have helped")
        self.assertEqual(result["judged"]["known"], 30)
        later = rows + [made("2026-11-20", -10.0) for _ in range(20)]  # after the judgement: shown, not judged
        self.assertEqual(rs.evaluate(later, metrics, 0.5, today=date(2026, 12, 3))["verdict"],
                         "re-entry would have helped")
        self.assertFalse(result["active_decisions_changed"])

    def test_the_judged_sample_takes_whole_entry_sessions(self) -> None:
        # review 2026-12-04: 29 on ten days, then three on the eleventh - the cut at 30 would split that day by the
        # input order; now the whole day is judged, whatever the order
        days = sessions(11)
        rows = [made(days[i % 10], 1.0 + (i % 3) / 10) for i in range(29)] + [made(days[10], x) for x in (9.0, -9.0, 0.0)]
        forward = rs.evaluate(rows, metrics, 0.5, today=date(2026, 12, 3))["judged"]
        backward = rs.evaluate(rows[::-1], metrics, 0.5, today=date(2026, 12, 3))["judged"]
        self.assertEqual((forward["known"], forward["through"]), (32, days[10]))
        self.assertEqual(forward, backward)

    def test_collecting_until_the_sample_then_the_deadline_says_so(self) -> None:
        rows = [made(d, 1.0) for d in sessions(10)] * 2
        self.assertEqual(rs.evaluate(rows, metrics, 0.5, today=date(2026, 12, 3))["verdict"], "collecting")
        self.assertEqual(rs.evaluate(rows, metrics, 0.5, today=rs.DEADLINE)["verdict"], "deadline_insufficient")
        live_only = [made(sessions(10)[i % 10], 2.0, family="live") for i in range(40)]
        self.assertEqual(rs.evaluate(live_only, metrics, 0.5, today=date(2026, 12, 3))["verdict"], "collecting")

    def test_an_earlier_reentry_still_pending_holds_the_judgement(self) -> None:
        days = sessions(10)
        rows = [made(days[i % 10], 1.0) for i in range(30)] + [made("2026-11-02", 0.0, status="pending")]
        self.assertEqual(rs.evaluate(rows, metrics, 0.5, today=date(2026, 12, 3))["verdict"], "collecting")

    def test_no_gain_and_the_lesson_only_on_a_pass(self) -> None:
        days = sessions(10)
        bad = rs.evaluate([made(days[i % 10], -1.0) for i in range(30)], metrics, 0.5, today=date(2026, 12, 3))
        self.assertEqual((bad["verdict"], rs.proposal(bad)), ("no clear gain", []))
        good = rs.evaluate([made(days[i % 10], 1.5) for i in range(30)], metrics, 0.5, today=date(2026, 12, 3))
        (lesson,) = rs.proposal(good)
        self.assertEqual(lesson["criterion_id"], "reentry_after_stop:class:gated:stop:5")

    def test_report_in_greek_with_unknown_shown(self) -> None:
        rows = [made("2026-11-02", 1.0, agent="periklis"), {**made("2026-11-03", 0.0), "status": "unknown"}]
        result = rs.evaluate(rows, metrics, 0.5, today=date(2026, 12, 3))
        md = rs.render(result)
        self.assertIn("Επαναγορά μετά το stop", md)
        self.assertIn("άγνωστο", md)
        self.assertEqual(result["by_agent"]["periklis"]["known"], 1)


class EventsTests(unittest.TestCase):
    def test_the_three_families_of_stops(self) -> None:
        position = {"agent": "yankos", "symbol": "AAA", "playbook": "support_bounce_swing", "direction": "long",
                    "holding_class": "week", "horizon_sessions": 5, "entry_price": 100.0, "atr_14_pct": 2.0,
                    "opened_session": "2026-11-02", "giannis_score": 7.0, "state": "closed",
                    "close_reason": "scaled_stop", "closed_at": "2026-11-03T15:00:00+00:00", "exit_plpc": -0.03}
        found = rs.events([position], lambda ticker: BOUNCE, {})
        by_family = {e["family"]: e for e in found}
        self.assertEqual(by_family["real"]["stop_date"], "2026-11-03")
        self.assertAlmostEqual(by_family["real"]["level"], 97.0)  # its own exit price
        self.assertEqual(by_family["live"]["stop_date"], "2026-11-03")
        self.assertEqual(set(by_family), {"real", "live", "class"})
        other = rs.events([{**position, "close_reason": "market_shock"}], lambda t: BOUNCE, {})
        self.assertEqual({e["family"] for e in other}, {"live", "class"})  # replayed only: the real exit was no stop
        self.assertEqual(rs.events([{**position, "atr_14_pct": None}], lambda t: BOUNCE, {})[0]["family"], "real")


class WiringTests(unittest.TestCase):
    def test_jarvis_check_runs_the_lab_and_raises_it_only_when_it_passes(self) -> None:
        checks = {c["id"]: c for c in jarvis_checks.load_registry(Path(__file__).resolve().parents[1]
                                                                   / "jarvis_checks.json")}
        check = checks["reentry_after_stop"]
        self.assertEqual(jarvis_checks.PRODUCERS[check["producer"]], ["reentry_shadow.py"])
        # owner 2026-12-04: every final verdict reaches him (pass, no gain, deadline), never the collecting ones
        self.assertEqual(check["ready_values"], ["re-entry would have helped", "no clear gain", "deadline_insufficient"])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / check["output"]
            out.parent.mkdir(parents=True)
            out.write_text(json.dumps({"verdict": "collecting"}), encoding="utf-8")
            self.assertEqual(jarvis_checks.run_check({**check, "producer": None}, root=Path(tmp), python="x",
                                                     deadline=0)["state"], "waiting")

    def test_sokratis_teaches_each_trader_his_reentries(self) -> None:
        section = {"rule": "κανόνας", "verdict": "collecting", "registered": {"known": 3},
                   "by_agent": {"yankos": {"known": 2, "mean_excess_pct": 0.4}, "periklis": {"known": 1}}}
        lesson = teacher.build_paper_trade_lesson({"reentry_shadow": section})
        self.assertEqual(lesson["traders"]["yankos"]["reentry"]["measured"]["known"], 2)
        self.assertIn("shadow", lesson["traders"]["periklis"]["reentry"]["authority"])
        md = teacher.render_markdown({"paper_trade_lesson": lesson})
        self.assertIn("re-entry after stop", md)


if __name__ == "__main__":
    unittest.main()
