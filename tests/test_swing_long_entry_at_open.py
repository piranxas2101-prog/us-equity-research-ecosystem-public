"""Swing longs enter at the session's first cycle, without Miltos's 15-minute confirmation (owner 2026-12-11,
RULES_REVIEW section 33, from period P2). Shorts and the daily strategies still wait for Miltos; anything but the
exact switch value keeps Miltos. No test talks to Alpaca."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import alpaca_paper_trader as apt  # noqa: E402
import miltos_entry_stalker  # noqa: E402

SWING = {"controlled_breakout_swing", "early_accumulation_swing"}


def row(ticker: str, playbook: str, direction: str) -> dict:
    return {"ticker": ticker, "playbook_name": playbook, "trade_direction": direction, "signal_score": 8.0,
            "approved_intent_id": f"intent_{ticker}", "approved_notional_usd": 250.0}


class Mode(unittest.TestCase):
    def test_mode_reads_open_only_for_exact_value(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scanner_config.json"
            for value, expected in (("open", "open"), ("Open", "miltos"), ("x", "miltos"), (None, "miltos")):
                session = {} if value is None else {"swing_long_entry": value}
                path.write_text(json.dumps({"paper_session": session}), encoding="utf-8")
                self.assertEqual(apt.swing_long_entry_mode(path), expected, value)
            self.assertEqual(apt.swing_long_entry_mode(Path(folder) / "missing.json"), "miltos")
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(apt.swing_long_entry_mode(path), "miltos")

    def test_enters_at_open_only_for_swing_long(self) -> None:
        self.assertTrue(apt.enters_at_open(row("A", "controlled_breakout_swing", "long"), "open", SWING))
        self.assertFalse(apt.enters_at_open(row("A", "controlled_breakout_swing", "short"), "open", SWING))
        self.assertFalse(apt.enters_at_open(row("A", "momentum_12_1", "long"), "open", SWING))
        self.assertFalse(apt.enters_at_open(row("A", "controlled_breakout_swing", "long"), "miltos", SWING))
        self.assertFalse(apt.enters_at_open({"ticker": "A", "playbook_name": "controlled_breakout_swing"}, "open",
                                            SWING))  # direction unknown: never assumed long

    def test_branch_config_is_open(self) -> None:
        self.assertEqual(apt.swing_long_entry_mode(), "open")


class Run(unittest.TestCase):
    def run_with(self, rows: list[dict], *, submit: bool, mode: str = "open",
                 market: float | None = None) -> tuple[dict, mock.Mock, mock.Mock]:
        with tempfile.TemporaryDirectory() as folder:
            strategy = Path(folder) / "strategy.json"
            strategy.write_text(json.dumps({"agent_name": "yankos", "run_id": "run_x", "results": rows}),
                                encoding="utf-8")
            argv = ["--strategy", str(strategy), "--out-prefix", str(Path(folder) / "out")]
            if submit:
                argv += ["--submit", "--approved-intents", str(Path(folder) / "intents.json")]
            args = apt.build_parser().parse_args(argv)
            confirm = mock.Mock(return_value={"entry_status": "waiting_confirmation",
                                              "entry_trigger_confirmed": False, "entry_trigger_reason": "wait"})
            order = mock.Mock(return_value={"response": {"status": "accepted", "client_order_id": "c1"},
                                            "request": {"side": "buy"}})
            with mock.patch.object(apt, "choose_trade_rows", return_value=(rows, [])), \
                    mock.patch.object(apt, "load_approved_intents", return_value={"source_run_ids": {}}), \
                    mock.patch.object(apt, "intents_for_agent", return_value={}), \
                    mock.patch.object(apt, "fetch_account_snapshot", return_value={}), \
                    mock.patch.object(apt, "entry_confirmation", confirm), \
                    mock.patch.object(apt, "submit_paper_order", order), \
                    mock.patch.object(apt, "swing_long_entry_mode", return_value=mode), \
                    mock.patch.object(apt, "market_move_at_open", return_value=market), \
                    mock.patch.object(apt.holding_horizon, "swing_long_playbooks", return_value=SWING):
                apt.run(args)
            report = json.loads((Path(folder) / "out_latest.json").read_text(encoding="utf-8"))
        return {o["ticker"]: o for o in report["openings"]}, confirm, order

    def test_run_submits_swing_long_without_confirmation(self) -> None:
        openings, confirm, order = self.run_with([row("CBS", "controlled_breakout_swing", "long")], submit=True)
        confirm.assert_not_called()
        order.assert_called_once()
        self.assertEqual(openings["CBS"]["entry_mode"], "open")
        self.assertEqual(openings["CBS"]["entry_status"], "entry_at_open")
        self.assertEqual(openings["CBS"]["order_status"], "accepted")
        self.assertIn("section 33", openings["CBS"]["entry_trigger_reason"])

    def test_run_keeps_miltos_for_swing_short_and_daily_long(self) -> None:
        openings, confirm, order = self.run_with(
            [row("SHT", "controlled_breakout_swing", "short"), row("MOM", "momentum_12_1", "long")], submit=True)
        self.assertEqual(confirm.call_count, 2)
        order.assert_not_called()
        for ticker in ("SHT", "MOM"):
            self.assertEqual(openings[ticker]["order_status"], "waiting_confirmation")
            self.assertEqual(openings[ticker]["entry_mode"], "miltos")

    def test_miltos_mode_keeps_the_confirmation_for_swing_longs(self) -> None:
        openings, confirm, order = self.run_with([row("CBS", "controlled_breakout_swing", "long")], submit=True,
                                                 mode="miltos")
        confirm.assert_called_once()
        order.assert_not_called()
        self.assertEqual(openings["CBS"]["entry_mode"], "miltos")

    def test_the_market_against_a_long_holds_the_entry_at_the_open(self) -> None:
        # code review 2026-12-11, owner's yes: the rule of 2026-11-06 (wait while SPY is >= 1.5 ATR against the
        # position since yesterday's close) also holds for the entry at the open; Miltos sends it later
        openings, confirm, order = self.run_with([row("CBS", "controlled_breakout_swing", "long")], submit=True,
                                                 market=-2.0)
        confirm.assert_not_called()
        order.assert_not_called()
        opening = openings["CBS"]
        self.assertEqual((opening["entry_mode"], opening["order_status"]), ("open", "waiting_confirmation"))
        self.assertIs(opening["confirmation_checks"]["market_mood"], False)
        self.assertIn("SPY -2.0", opening["entry_trigger_reason"])
        self.assertIs(opening["waited_on_market_mood"], True)  # the ledger measures the rule's cost or gain
        self.assertEqual(opening["market_move_atr"], -2.0)  # owner 2026-12-11: the move the rule saw

    def test_an_unknown_market_blocks_nothing(self) -> None:
        # owner 2026-12-11: as mood_against in Miltos, an unknown market holds nothing back
        openings, confirm, order = self.run_with([row("CBS", "controlled_breakout_swing", "long")], submit=True,
                                                 market=None)
        confirm.assert_not_called()
        order.assert_called_once()
        self.assertEqual(openings["CBS"]["entry_status"], "entry_at_open")
        self.assertIs(openings["CBS"]["waited_on_market_mood"], False)
        self.assertIsNone(openings["CBS"]["market_move_atr"])  # unknown stays unknown, never 0

    def test_a_market_not_against_it_lets_the_entry_at_the_open_go(self) -> None:
        for market in (-1.4, 0.8):
            with self.subTest(market=market):
                openings, _, order = self.run_with([row("CBS", "controlled_breakout_swing", "long")], submit=True,
                                                   market=market)
                order.assert_called_once()
                self.assertEqual(openings["CBS"]["entry_status"], "entry_at_open")
                self.assertEqual(openings["CBS"]["market_move_atr"], market)  # known, inside the limit

    def test_preview_sends_no_order(self) -> None:
        openings, confirm, order = self.run_with([row("CBS", "controlled_breakout_swing", "long")], submit=False)
        order.assert_not_called()
        self.assertEqual(openings["CBS"]["order_status"], "preview")
        self.assertEqual(openings["CBS"]["entry_mode"], "open")


class StalkerReleasesTheOpenEntry(unittest.TestCase):
    """An entry at the open held back by the market is sent by Miltos once the market is no longer against it,
    without the 15-minute candle (it was never his to confirm)."""

    def process(self, market: float) -> tuple[dict, dict, mock.Mock, mock.Mock]:
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "yankos_paper_trades_latest.json"
            item = {"ticker": "CBS", "trade_direction": "long", "order_status": "waiting_confirmation",
                    "approved_intent_id": "i1", "playbook_name": "controlled_breakout_swing", "entry_mode": "open",
                    "entry_status": "waiting_confirmation", "confirmation_checks": {"market_mood": False},
                    "waited_on_market_mood": True, "market_move_atr": -2.5}
            report.write_text(json.dumps({"agent_name": "yankos", "openings": [item]}), encoding="utf-8")
            args = SimpleNamespace(submit=True, approved_intent_ids={"yankos": {"i1"}}, market_move_atr=market,
                                   entry_timeframe="15Min", notional_per_trade=250.0)
            order = mock.Mock(return_value={"response": {"status": "accepted", "client_order_id": "c1"},
                                            "request": {"side": "buy"}})
            with mock.patch.object(miltos_entry_stalker, "entry_confirmation") as confirm, \
                    mock.patch.object(miltos_entry_stalker, "submit_paper_order", order):
                _, result = miltos_entry_stalker.process_report("yankos", report, {}, args, True, "open")
            saved = json.loads(report.read_text(encoding="utf-8"))["openings"][0]
        return saved, result, confirm, order

    def test_sent_without_the_candle_once_the_market_turns(self) -> None:
        saved, result, confirm, order = self.process(-0.4)
        confirm.assert_not_called()
        order.assert_called_once()
        self.assertEqual((saved["entry_mode"], saved["entry_status"], saved["order_status"]),
                         ("open", "entry_at_open", "accepted"))
        self.assertIs(saved["entry_trigger_confirmed"], True)
        self.assertIs(saved["waited_on_market_mood"], True)  # kept from the trader's wait
        self.assertEqual(saved["market_move_atr"], -2.5)  # the move at the open, kept
        self.assertEqual(saved["market_move_atr_at_send"], -0.4)  # the move when Miltos sent it
        self.assertEqual(len(result["submitted"]), 1)

    def test_still_waits_while_the_market_is_against_it(self) -> None:
        saved, result, confirm, order = self.process(-2.2)
        confirm.assert_not_called()
        order.assert_not_called()
        self.assertEqual((saved["entry_mode"], saved["order_status"]), ("open", "waiting_confirmation"))


if __name__ == "__main__":
    unittest.main()
