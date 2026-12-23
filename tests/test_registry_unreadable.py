"""An unreadable registry of held positions is unknown, never "no positions" (owner's yes 2026-12-16).

Found by the rehearsal of 2026-12-16: after one failed read ``update`` saved the registry with only the new position.
The older ones lost their monitor, and the next morning's preflight would have closed them all as leftovers."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import alpaca_account_preflight as preflight
import positions_registry as reg

OLD = {"OLD1": {"symbol": "OLD1"}, "OLD2": {"symbol": "OLD2"}}
SCRIPT = Path(__file__).resolve().parents[1] / "start_trader_afternoon_session.ps1"


class Case(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "paper_positions.json"
        patcher = mock.patch.object(reg.time, "sleep")  # the pauses between tries
        self.pauses = patcher.start()
        self.addCleanup(patcher.stop)

    def failing(self, method: str, times: int):
        """``Path.<method>`` of the registry's files fails ``times`` times, as when another program holds the file."""
        real, left = getattr(Path, method), [times]

        def once(path, *args, **kwargs):
            if path.name.startswith("paper_positions.") and left[0] > 0:
                left[0] -= 1
                raise PermissionError("in use")
            return real(path, *args, **kwargs)
        return mock.patch.object(Path, method, once)


class RegistryTests(Case):
    def test_one_failed_read_loses_nothing(self):
        reg.save(OLD, self.path)
        with self.failing("read_text", 1):
            self.assertTrue(reg.update(lambda e: e.update(NEW={}) or True, self.path))
        self.assertEqual(sorted(reg.load(self.path)), ["NEW", "OLD1", "OLD2"])

    def test_an_unreadable_registry_is_never_written_over(self):
        for text in ('{"OLD1": {"sym', "", "[]", "null"):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                change = mock.Mock(return_value=True)
                with self.assertRaises(reg.RegistryUnreadable):
                    reg.update(change, self.path)
                self.assertEqual((self.path.read_text(encoding="utf-8"), change.call_count), (text, 0))
                with self.assertRaises(reg.RegistryUnreadable):
                    reg.read(self.path)
                self.assertEqual(reg.load(self.path), {}, "a monitor only looks again at its next cycle")
                self.assertFalse(self.path.with_suffix(".lock").exists())

    def test_a_missing_registry_is_empty_only_before_the_first_position_ever(self):
        self.assertEqual(reg.read(self.path), {})
        self.assertTrue(reg.update(lambda e: e.update(NEW={}) or True, self.path))
        self.path.unlink()
        (self.folder / "paper_positions_closed.jsonl").write_text("{}\n", encoding="utf-8")
        with self.assertRaises(reg.RegistryUnreadable):  # positions were held before: the file was lost
            reg.read(self.path)

    def test_a_reader_holding_the_file_does_not_stop_a_save(self):
        reg.save(OLD, self.path)
        with self.failing("replace", 2):
            reg.save({**OLD, "NEW": {}}, self.path)
        self.assertEqual(len(reg.load(self.path)), 3)
        with self.failing("replace", 99), self.assertRaises(PermissionError):
            reg.save({}, self.path)
        self.assertEqual(len(reg.load(self.path)), 3)


class PreflightTests(Case):
    def run_preflight(self) -> tuple[int, mock.Mock, dict]:
        snapshot = {"account": {}, "positions": [{"symbol": "OLD1", "side": "long", "qty": "2"}],
                    "open_orders": [{"id": "1", "symbol": "OLD2", "status": "new"}]}
        args = SimpleNamespace(auto_flatten=True, dry_run=False, block_on_existing=True, keep_registered=str(self.path),
                               out_prefix=str(self.folder / "pre"))
        with mock.patch.object(preflight, "load_dotenv"), \
                mock.patch.object(preflight, "fetch_snapshot", return_value=snapshot), \
                mock.patch.object(preflight, "close_position", return_value={"status": "accepted"}) as close, \
                mock.patch.object(preflight, "cancel_order", return_value={}) as cancel:
            code = preflight.run(args)
        sent = mock.Mock(call_count=close.call_count + cancel.call_count)
        return code, sent, json.loads((self.folder / "pre_latest.json").read_text(encoding="utf-8"))

    def test_nothing_is_closed_when_the_registry_cannot_be_read(self):
        self.path.write_text('{"OLD1": {"sym', encoding="utf-8")
        code, sent, payload = self.run_preflight()
        self.assertEqual((code, sent.call_count), (2, 0))
        self.assertEqual((payload["mode"], payload["block_trader_run"], payload["actions"]), ("registry_unreadable", True, []))
        self.assertIn("paper_positions.json", payload["registry_error"])
        self.assertIn("NOT READ", (self.folder / "pre_latest.md").read_text(encoding="utf-8"))

    def test_a_readable_empty_registry_still_closes_the_leftovers(self):
        self.path.write_text("{}", encoding="utf-8")
        code, sent, payload = self.run_preflight()
        self.assertEqual((code, sent.call_count, payload["registry_error"]), (0, 2, None))


class LauncherTests(unittest.TestCase):
    def test_the_owner_is_told_when_the_morning_check_fails(self):
        text = SCRIPT.read_text(encoding="utf-8-sig")
        step = text[text.index("# 1a. Leftovers"):text.index("# 1b. SHORT gates")]
        self.assertIn("if ($leftoverExit -ne 0) { Show-Notice", step)


if __name__ == "__main__":
    unittest.main()


class MonitorTests(Case):
    """Code review 2026-12-16 (R1-R3): with the registry unreadable, "unknown" must never act as "not registered"."""

    def setUp(self) -> None:
        super().setUp()
        import alpaca_paper_position_monitor as monitor

        monitor._HANDED_OVER.clear()  # one monitor process per session: each test is a session of its own
        self.addCleanup(monitor._HANDED_OVER.clear)

    ROW = {"ticker": "ABC", "playbook_name": "support_bounce_swing", "trade_direction": "long", "atr_14_pct": 2.0,
           "giannis_score": 7.5, "risk_level": "Low", "signal_score": 9.0, "signal_verdict": "candidate"}

    def day_cycle(self, item: dict, *, flat: bool, closed: bool = False) -> dict:
        import alpaca_paper_position_monitor as monitor
        from tests.test_multi_day_positions import opening  # noqa: F401 - the same openings as the hand-over tests

        report = self.folder / "yankos_paper_trades_latest.json"
        report.write_text(json.dumps({"agent_name": "yankos", "openings": [item]}), encoding="utf-8")
        (self.folder / "s.json").write_text(json.dumps({"results": [self.ROW]}), encoding="utf-8")
        args = SimpleNamespace(open_report=str(report), strategy=str(self.folder / "s.json"), agent_name=None,
                               eod_cutoff="15:55", poll_seconds=60, today_only_policy=True, exit_score_floor=4.75,
                               close_on_watch=True, stop_loss_pct=0.03, take_profit_pct=0.06, submit=False,
                               post_action_refresh_seconds=0, post_action_refresh_attempts=1)
        with mock.patch.object(monitor, "refreshed_order", return_value=item["order_response"]), \
                mock.patch.object(monitor, "fetch_positions",
                                  return_value={"ABC": {"qty": "3", "unrealized_plpc": "-0.05"}}), \
                mock.patch.object(monitor, "eod_cutoff_reached", return_value=flat), \
                mock.patch.object(monitor, "market_closed_now", return_value=closed), \
                mock.patch.object(reg.update, "__defaults__", (self.path,)):
            payload = monitor.monitor_once(args)
        self.saved = json.loads(report.read_text(encoding="utf-8"))["openings"][0]
        return payload

    def test_a_position_already_handed_over_is_never_closed_by_the_day_rules(self):
        from tests.test_multi_day_positions import opening

        item = opening(sessions=10)
        self.day_cycle(item, flat=False)  # the hand-over, with the registry readable
        self.assertTrue(self.saved.get("handed_to_multi_day"))
        self.path.write_text('{"ABC": {"sym', encoding="utf-8")
        payload = self.day_cycle(self.saved, flat=True)  # 15:55 and the registry cannot be read
        self.assertEqual(payload["actions"], [])
        self.assertEqual(payload["remaining_active_count"], 1)
        self.assertIn("registry", payload["holds"][0]["decision_reason"])
        after_close = self.day_cycle(self.saved, flat=True, closed=True)
        self.assertEqual((after_close["actions"], after_close["remaining_active_count"]), ([], 0))

    def test_the_hand_over_is_remembered_when_miltos_writes_the_report_over_the_mark(self):
        # code review 2026-12-21: Miltos may write the opening report back without the mark
        from tests.test_multi_day_positions import opening

        item = opening(sessions=10)
        self.day_cycle(item, flat=False)
        self.path.write_text('{"ABC": {"sym', encoding="utf-8")
        payload = self.day_cycle(opening(sessions=10), flat=True)  # the report as Miltos left it: no mark
        self.assertEqual(payload["actions"], [])
        self.assertIn("registry", payload["holds"][0]["decision_reason"])

    def test_a_second_opening_of_the_same_stock_is_not_taken_for_the_first(self):
        # code review 2026-12-21: the memory is per opening (its order id), like the mark in the report
        from tests.test_multi_day_positions import opening

        self.day_cycle(opening(sessions=10), flat=False)  # the first opening is handed over
        self.path.write_text('{"ABC": {"sym', encoding="utf-8")
        second = opening(sessions=10)
        second["order_response"] = {**second["order_response"], "id": "o-ABC-second"}
        payload = self.day_cycle(second, flat=True)
        self.assertEqual([a["action_type"] for a in payload["actions"]], ["close_position"])

    def test_a_new_position_that_cannot_be_handed_over_keeps_the_day_rules(self):
        from tests.test_multi_day_positions import opening

        self.path.write_text('{"OLD": {"sym', encoding="utf-8")
        payload = self.day_cycle(opening(sessions=10), flat=True)
        self.assertEqual([a["action_type"] for a in payload["actions"]], ["close_position"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), '{"OLD": {"sym')

    def test_update_says_unknown_apart_from_no(self):
        self.path.write_text("[]", encoding="utf-8")
        with self.assertRaises(reg.RegistryUnreadable):
            reg.update(lambda e: True, self.path)

    def test_the_multi_day_monitor_does_not_end_its_day_on_an_unreadable_registry(self):
        import alpaca_multi_day_monitor as mdm

        self.path.write_text('{"OLD": {"sym', encoding="utf-8")
        args = SimpleNamespace(registry=str(self.path), closed_log=str(self.folder / "c.jsonl"),
                               strategy_dir=str(self.folder), out_prefix=str(self.folder / "m"), poll_seconds=60,
                               once=False, until_close=False, submit=False)
        clock = iter([30, 30, 0])  # minutes to the close at each check: open, open, closed
        with mock.patch.object(mdm, "load_dotenv"), mock.patch.object(mdm.time, "sleep") as pauses, \
                mock.patch.object(mdm.trading_clock, "minutes_to_close", side_effect=lambda _now: next(clock)), \
                mock.patch.object(mdm, "fetch_positions", return_value={}):
            code = mdm.run(args)
        cycles = [c for c in pauses.call_args_list if c.args[0] >= 15]  # the short pauses are the registry's own tries
        self.assertEqual((code, len(cycles)), (1, 2))  # looked again twice, then ended at the close


class StartMultiDayTests(unittest.TestCase):
    def test_an_unreadable_registry_still_starts_the_monitor(self):
        text = (Path(__file__).resolve().parents[1] / "start_multi_day_monitor_today.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("catch { if (Test-Path -LiteralPath $registry) { $count = -1 } }", text)
        self.assertIn("($count -eq 0) -and (-not $UntilClose)", text)


class CheckTests(Case):
    """Owner 2026-12-21: when the registry cannot be read, held positions are watched by no monitor, so he is told."""

    def check(self) -> tuple[int, str]:
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = reg.main(["check", "--path", str(self.path)])
        return code, out.getvalue()

    def test_a_readable_registry_passes(self):
        reg.save(OLD, self.path)
        self.assertEqual(self.check(), (0, "[REGISTRY] readable: 2 held position(s)\n"))

    def test_an_unreadable_registry_fails_with_the_reason(self):
        self.path.write_text('{"OLD1": {"sym', encoding="utf-8")
        code, text = self.check()
        self.assertEqual(code, 3)
        self.assertIn("UNREADABLE", text)
        self.assertIn("paper_positions.json", text)

    def test_the_session_checks_at_the_start_of_the_orders_and_after_the_close(self):
        text = SCRIPT.read_text(encoding="utf-8-sig")
        self.assertIn("function Test-Registry", text)
        after = text[text.index("function Invoke-AfterClose"):]
        after = after[:after.index("\n}\n")]
        self.assertLess(after.index("Test-Registry"), after.index("paper_session_report.py"))
        start = text.index('Write-Log "Starting paper trading for')  # the launcher returns only at the close
        self.assertIn('Test-Registry "at the start of the orders"', text[start - 300:start])
        # code review 2026-12-21: the check and its retries end before the 09:35 wait, never delaying the orders
        self.assertLess(text.index('Test-Registry "at the start of the orders"'), text.index("Wait-Eastern 9 35\n    Write-Log"))
        watch = text[text.index("function Start-Watch"):]
        self.assertIn("Test-Registry $Why", watch[:watch.index("\n}\n")])
        check = text[text.index("function Test-Registry"):]
        check = check[:check.index("\n}\n")]
        self.assertIn('Invoke-Retried "Registry check" { & $python -W ignore "positions_registry.py" "check" }', check)
        # code review 2026-12-21: only exit code 3 means "unreadable"; a program that could not start is no alarm
        self.assertIn("if ($code -eq 3) {", check)
        self.assertLess(check.index("if ($code -eq 3) {"), check.index("Show-Notice"))
        self.assertIn("check did not run", check)
