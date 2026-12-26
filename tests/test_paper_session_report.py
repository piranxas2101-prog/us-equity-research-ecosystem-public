"""After-close session report: only today's files count, closed positions are summed, unknown SPY stays unknown."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import paper_session_report as psr

TODAY = date(2026, 10, 13)


def write(folder: Path, name: str, payload: dict) -> None:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


class SessionReportTests(unittest.TestCase):
    def test_todays_files_are_summed_and_old_ones_reported_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            write(out, "koulis_order_intents_latest.json", {"generated_at": "2026-10-13T13:35:00+00:00",
                  "approved_count": 2, "approved_notional_usd": 500, "approved_intents": [
                      {"agent": "yankos", "ticker": "AAA", "trade_direction": "long"}]})
            write(out, "yankos_position_monitor_latest.json", {"run_timestamp": "2026-10-13T22:55:00+03:00", "actions": [
                {"ticker": "AAA", "trade_direction": "long", "action_type": "close_position", "position_plpc": 0.02},
                {"ticker": "BBB", "trade_direction": "short", "action_type": "close_position", "position_plpc": -0.01}]})
            write(out, "miltos_entry_stalker_latest.json", {"run_timestamp": "2026-09-02T18:51:45+03:00"})
            report = psr.build(out, TODAY, spy_move=0.5)
            self.assertEqual(report["koulis"]["approved_count"], 2)
            self.assertIsNone(report["miltos"])                     # an old file is missing, not zero activity
            self.assertEqual(report["day_result"]["average_result_pct"], 0.5)
            excess = {c["ticker"]: c["approx_excess_vs_spy_pct"] for c in report["closed_positions"]}
            self.assertEqual(excess, {"AAA": 1.5, "BBB": -0.5})     # a short gains when SPY falls, so SPY is added
            text = psr.render(report)
            self.assertIn("Δεν υπάρχει σημερινός έλεγχος", text)
            self.assertIn("Miltos (όλη η μέρα): δεν υπάρχει σημερινή εγγραφή", text)

    def test_the_trade_plan_log_of_thymios_is_shown_only_for_today(self):
        log = {"mode": "log_only", "checked": 3, "without_plan": [], "would_refuse": [
            {"agent": "yankos", "ticker": "AAA", "problem": "Frozen trade-plan hash mismatch for AAA."}]}
        for day, shown in (("2026-10-13", True), ("2026-10-12", False)):
            with self.subTest(day=day), tempfile.TemporaryDirectory() as folder:
                out = Path(folder)
                write(out, "thymios_execution_validation_latest.json",
                      {"generated_at": f"{day}T13:35:00+00:00", "trade_plan_log": log})
                text = psr.render(psr.build(out, TODAY, spy_move=None))
                self.assertEqual("ελέγχθηκαν 3, θα κόβονταν 1, χωρίς πλάνο 0" in text, shown)
                self.assertEqual("yankos AAA: Frozen trade-plan hash mismatch" in text, shown)

    def test_after_midnight_athens_it_is_still_the_new_york_session(self):
        # code review 2026-11-20: a retried report at 00:20 Athens is 17:20 New York, the same session
        from datetime import datetime
        from zoneinfo import ZoneInfo
        athens = ZoneInfo("Europe/Athens")
        self.assertEqual(psr.session_today(datetime(2026, 10, 14, 0, 20, tzinfo=athens)), TODAY)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            write(out, "koulis_order_intents_latest.json", {"generated_at": "2026-10-13T13:35:00+00:00",
                                                             "approved_count": 1})
            write(out, "miltos_entry_stalker_latest.json", {"run_timestamp": "2026-10-14T00:05:00+03:00"})
            report = psr.build(out, TODAY, spy_move=None)
            self.assertEqual(report["koulis"]["approved_count"], 1)
            self.assertIsNotNone(report["miltos"])  # 00:05 Athens is 17:05 New York on the 13th

    def test_a_position_closed_mid_session_comes_from_the_journal(self):
        import alpaca_paper_position_monitor as monitor

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            journal_dir = out / "paper_session"
            # mid-session cycle: ASND closed by a stop; the last cycle (in *_latest) only has the end-of-day closes
            monitor.journal_actions({"agent_name": "yankos", "run_timestamp": "2026-10-13T19:10:00+03:00", "actions": [
                {"ticker": "ASND", "trade_direction": "long", "action_type": "close_position", "position_plpc": -0.03,
                 "action_status": "filled"}]}, journal_dir)
            monitor.journal_actions({"agent_name": "yankos", "run_timestamp": "2026-10-13T19:11:00+03:00",
                                     "actions": []}, journal_dir)
            last = {"run_timestamp": "2026-10-13T22:55:00+03:00", "agent_name": "yankos", "actions": [
                {"ticker": "PGY", "trade_direction": "long", "action_type": "close_position", "position_plpc": 0.066,
                 "action_status": "filled"}]}
            monitor.journal_actions(last, journal_dir)
            write(out, "yankos_position_monitor_latest.json", last)
            write(out, "miltos_entry_stalker_latest.json", {"run_timestamp": "2026-10-13T22:02:00+03:00",
                                                             "entry_window_finished": True, "skipped_count": 2})
            report = psr.build(out, TODAY, spy_move=0.0)
            results = {c["ticker"]: c["result_pct"] for c in report["closed_positions"]}
            self.assertEqual(results, {"ASND": -3.0, "PGY": 6.6})          # PGY once, though journal + latest
            self.assertEqual(report["miltos"]["status"], "entry window finished")

    def test_a_closed_position_is_measured_at_its_real_fill_and_says_when_it_is_not(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "output"
            (root / "data").mkdir()
            stamp = "2026-10-13T22:55:00+03:00"
            write(out, "yankos_paper_trades_latest.json", {"run_timestamp": stamp, "openings": [
                {"ticker": "PGY", "playbook_name": "momentum_12_1", "trade_direction": "long", "order_status": "filled",
                 "order_response": {"filled_at": "2026-10-13T14:00:00Z", "filled_avg_price": "20.0"}}]})
            write(out, "yankos_position_monitor_latest.json", {"run_timestamp": stamp, "actions": [
                {"ticker": "PGY", "trade_direction": "long", "action_type": "close_position", "position_plpc": 0.066,
                 "action_status": "new", "response_payload": {"id": "day"}},
                {"ticker": "ASND", "trade_direction": "long", "action_type": "close_position", "position_plpc": -0.03,
                 "action_status": "new", "response_payload": {"id": "unread"}}]})
            # a position held from an earlier session, closed today by the multi-day monitor: in the day journal
            write(out / "paper_session", f"actions_{TODAY:%Y%m%d}.jsonl", {
                "agent": "periklis", "ticker": "LOPE", "trade_direction": "short", "action_type": "close_position",
                "position_plpc": 0.21, "action_status": "pending_new", "response_payload": {"id": "held"}})
            (root / "data" / "paper_positions_closed.jsonl").write_text(json.dumps(
                {"exit_order_id": "held", "entry_price": 100.0, "symbol": "LOPE"}) + "\n", encoding="utf-8")

            before = psr.build(out, TODAY, spy_move=0.5)               # the fills are not read yet
            self.assertEqual({c["ticker"]: (c["result_pct"], c["result_basis"]) for c in before["closed_positions"]},
                             {"PGY": (6.6, "decision"), "ASND": (-3.0, "decision"), "LOPE": (21.0, "decision")})
            self.assertEqual((before["day_result"]["at_fill"], before["day_result"]["at_decision"]), (0, 3))
            folder_out = out / "paper_session"
            folder_out.mkdir(parents=True, exist_ok=True)
            (folder_out / f"session_report_{TODAY:%Y%m%d}.json").write_text(json.dumps(before), encoding="utf-8")

            conn = sqlite3.connect(root / "data" / "paper_learning.db")
            conn.execute("CREATE TABLE paper_exit_fills (exit_order_id TEXT PRIMARY KEY, symbol TEXT, status TEXT,"
                         " filled_avg_price REAL, filled_qty REAL, filled_at TEXT, read_at TEXT)")
            conn.executemany("INSERT INTO paper_exit_fills VALUES (?,?,?,?,?,?,?)", [
                ("day", "PGY", "filled", 21.0, 1, "t", "t"), ("held", "LOPE", "filled", 81.0, 1, "t", "t")])
            conn.commit()
            conn.close()

            day = psr.refresh_closed(root, TODAY)
            after = json.loads((folder_out / f"session_report_{TODAY:%Y%m%d}.json").read_text(encoding="utf-8"))
            rows = {c["ticker"]: c for c in after["closed_positions"]}
            self.assertEqual((rows["PGY"]["result_pct"], rows["PGY"]["result_at_decision_pct"], rows["PGY"]["result_basis"]),
                             (5.0, 6.6, "fill"))                          # 20 -> 21, not the 6.6 the monitor saw
            self.assertEqual((rows["LOPE"]["result_pct"], rows["LOPE"]["result_basis"]), (19.0, "fill"))   # short 100 -> 81
            self.assertEqual((rows["ASND"]["result_pct"], rows["ASND"]["result_basis"]), (-3.0, "decision"))
            self.assertEqual(rows["PGY"]["approx_excess_vs_spy_pct"], 4.5)
            self.assertEqual((day["at_fill"], day["at_decision"], day["average_result_pct"]), (2, 1, 7.0))
            self.assertEqual(psr.build(out, TODAY, spy_move=0.5)["day_result"], day)      # a fresh build agrees
            text = (folder_out / "session_report_latest.md").read_text(encoding="utf-8")
            self.assertIn("πραγματική τιμή εκτέλεσης του κλεισίματος για 2 θέσεις", text)
            self.assertIn("για 1 είναι ακόμη στην τιμή της απόφασης", text)

    def test_a_past_days_report_takes_the_fill_of_the_next_open_and_the_latest_report_stays(self):
        import paper_trade_ledger as ledger

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            reports = root / "output" / "paper_session"
            row = {"agent": "periklis", "ticker": "BB", "direction": "long", "playbook": "momentum_12_1", "tier": "t",
                   "result_pct": -0.28, "result_at_decision_pct": -0.28, "exit_order_id": None, "entry_price": 10.63,
                   "status": "close_failed", "reason": "flat", "exit_rule": None, "entry_time_ny": None}
            report = psr.build(root / "output", TODAY, spy_move=0.5)
            write(reports, f"session_report_{TODAY:%Y%m%d}.json", {**report, "closed_positions": [row]})
            write(reports, "session_report_latest.json", {"session_date": "2026-10-14"})
            (reports / "session_report_latest.md").write_text("the next session", encoding="utf-8")
            conn = ledger.connect(root / "data" / "paper_learning.db")
            ledger.store(conn, [{"record_id": "r", "session_date": TODAY.isoformat(), "kind": "trade", "complete": True,
                                 "agent": "periklis", "ticker": "BB", "playbook": "momentum_12_1", "direction": "long",
                                 "entry_price": 10.63, "exit_price": 10.58, "exit_order_id": "q", "result_basis": "fill"}])
            conn.close()
            day = psr.refresh_closed(root, TODAY)
            self.assertEqual((day["at_fill"], day["average_result_pct"]), (1, -0.47))
            self.assertEqual((reports / "session_report_latest.md").read_text(encoding="utf-8"), "the next session")
            saved = json.loads((reports / f"session_report_{TODAY:%Y%m%d}.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["closed_positions"][0]["exit_order_id"], "q")

    def test_a_report_written_before_the_rule_is_left_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "output" / "paper_session" / f"session_report_{TODAY:%Y%m%d}.json"
            write(path.parent, path.name, {"closed_positions": [{"ticker": "A", "result_pct": 1.0}]})
            before = path.read_text(encoding="utf-8")
            self.assertIsNone(psr.refresh_closed(root, TODAY))
            self.assertEqual(path.read_text(encoding="utf-8"), before)
            self.assertIsNone(psr.refresh_closed(root, date(2026, 1, 2)))            # no report that day

    def test_unknown_spy_keeps_excess_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            write(out, "periklis_position_monitor_latest.json", {"run_timestamp": "2026-10-13T22:55:00+03:00", "actions": [
                {"ticker": "CCC", "trade_direction": "long", "action_type": "close_position", "position_plpc": 0.01}]})
            report = psr.build(out, TODAY, spy_move=None)
            self.assertIsNone(report["closed_positions"][0]["approx_excess_vs_spy_pct"])
            self.assertIn("άγνωστο", psr.render(report))


class FlipShadowSectionTests(unittest.TestCase):
    def test_the_flip_measurement_shows_when_it_exists_and_only_then(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            self.assertNotIn("Αντίθετη θέση", psr.render(psr.build(out, TODAY, spy_move=0.5)))
            cell = {"known": 3, "mean_pct": None, "mean_excess_pct": 1.2}
            write(out, "paper_learning/flip_shadow_latest.json", {
                "flips": 12, "gated": 1, "verdict": "insufficient_sample",
                "summary": {"gated · stop · 5": cell, "miltos · stop · 5": {**cell, "known": 99}}})
            text = psr.render(psr.build(out, TODAY, spy_move=0.5))
            self.assertIn("Αντίθετη θέση", text)
            self.assertIn("| Koulis και Miltos | 5 | 3 | άγνωστο | 1.2 |", text)
            self.assertNotIn("| 99 |", text)


class NewsSectionTests(unittest.TestCase):
    def test_the_headlines_show_with_their_read_status(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            self.assertNotIn("Ειδήσεις για θέσεις", psr.render(psr.build(out, TODAY, spy_move=0.5)))
            write(out, "news_watch_latest.json", {
                "run_label": "preopen", "fetched_at": "2026-10-13T13:00:00+00:00", "symbols": 3,
                "statuses": {"found": 1, "none": 1, "no_answer": 1, "not_read": 0},
                "material": [{"symbol": "NVDA", "roles": ["held"], "category_id": "regulatory_legal",
                              "published_at": "2026-10-12T20:00:00+00:00", "title": "Probe | CEO"}]})
            text = psr.render(psr.build(out, TODAY, spy_move=0.5))
            self.assertIn("δεν απάντησε 1", text)
            self.assertIn("| NVDA | held | regulatory_legal | 2026-10-12T20:00:00+00:00 | Probe / CEO |", text)


class ExitFillsSectionTests(unittest.TestCase):
    def test_the_real_exit_prices_show_when_they_exist(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            write(out, "paper_learning/exit_fills_latest.json", {"overall": None, "by_exit_rule": {}, "pending": 3})
            self.assertNotIn("Πραγματικές τιμές εξόδου", psr.render(psr.build(out, TODAY, spy_move=0.5)))
            cell = {"exits": 2, "mean_at_decision_pct": 1.0, "mean_at_fill_pct": 0.8, "mean_difference_pct": -0.2,
                    "worst_difference_pct": -0.3}
            write(out, "paper_learning/exit_fills_latest.json", {
                "overall": cell, "by_exit_rule": {"scaled_stop": cell}, "pending": 1, "not_filled": 0, "no_comparison": 0})
            text = psr.render(psr.build(out, TODAY, spy_move=0.5))
            self.assertIn("| όλες | 2 | 1.0 | 0.8 | -0.2 | -0.3 |", text)
            self.assertIn("| scaled_stop | 2 |", text)
            self.assertIn("Εκκρεμούν 1", text)


class WholeDayTests(unittest.TestCase):
    """T7 (2026-10-26): the whole day, not the last cycle."""

    def test_entries_by_who_and_when_strategies_held_and_waiting_reasons(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "output"
            write(out, "yankos_paper_trades_latest.json", {"run_timestamp": "2026-10-13T16:40:00+03:00", "openings": [
                {"ticker": "AAA", "playbook_name": "support_bounce_swing", "trade_direction": "long",
                 "order_status": "filled", "miltos_activated_at": "2026-10-13T18:02:00+03:00",
                 "order_response": {"filled_at": "2026-10-13T15:02:00Z"},
                 "paper_trade_plan": {"holding_period_rule": "agent_horizon", "holding_horizon": {"sessions": 60}}},
                {"ticker": "BBB", "playbook_name": "momentum_12_1", "trade_direction": "long", "order_status": "filled",
                 "order_response": {"filled_at": "2026-10-13T13:40:00Z"}, "paper_trade_plan": {}},
                {"ticker": "CCC", "playbook_name": "momentum_12_1", "trade_direction": "long",
                 "order_status": "waiting_confirmation",
                 "confirmation_checks": {"trigger": True, "participation": False, "momentum": True, "holding_now": None}}]})
            write(out, "yankos_position_monitor_latest.json", {"run_timestamp": "2026-10-13T22:55:00+03:00", "actions": [
                {"ticker": "BBB", "trade_direction": "long", "action_type": "close_position", "position_plpc": -0.01}]})
            write(out, "multi_day_monitor_latest.json", {"run_timestamp": "2026-10-13T22:58:00+03:00", "holds": [
                {"ticker": "AAA", "horizon_sessions": 60, "sessions_held": 1, "position_plpc": 0.004, "stop_pct": 0.022}]})
            write(root / "data", "paper_positions.json", {"AAA": {"agent": "yankos", "playbook": "support_bounce_swing",
                                                                 "direction": "long", "expires_at": "2027-01-11T11:02:00-05:00"}})
            report = psr.build(out, TODAY, spy_move=0.2)
        e = report["entries"]
        self.assertEqual((e["total"], e["by_miltos"], e["by_trader_at_start"], e["held_on_horizon"]), (2, 1, 1, 1))
        self.assertEqual(e["by_hour_ny"], {"09": 1, "11": 1})
        self.assertEqual(report["waiting_reasons"], {"participation": 1})
        self.assertEqual(report["closed_positions"][0]["playbook"], "momentum_12_1")
        self.assertEqual(report["per_strategy"][0]["closed"], 1)
        held = report["held_positions"][0]
        self.assertEqual((held["agent"], held["result_pct"], held["stop_pct"], held["expires"]),
                         ("yankos", 0.4, 2.2, "2027-01-11"))
        text = psr.render(report)
        self.assertIn("Θέσεις που κρατάμε", text)
        self.assertIn("χαμηλός όγκος 1", text)

    def test_wait_cost_of_miltos_entries_and_the_move_of_the_ones_that_never_entered(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            write(out, "yankos_paper_trades_latest.json", {"run_timestamp": "2026-10-13T16:40:00+03:00", "openings": [
                {"ticker": "AAA", "playbook_name": "support_bounce_swing", "trade_direction": "long",
                 "order_status": "filled", "miltos_activated_at": "2026-10-13T18:02:00+03:00",
                 "order_response": {"filled_at": "2026-10-13T15:02:00Z", "filled_avg_price": "102"}},
                {"ticker": "SSS", "playbook_name": "early_accumulation_swing", "trade_direction": "short",
                 "order_status": "filled", "miltos_activated_at": "2026-10-13T18:02:00+03:00",
                 "order_response": {"filled_at": "2026-10-13T15:02:00Z", "filled_avg_price": 49}},
                {"ticker": "BBB", "playbook_name": "momentum_12_1", "trade_direction": "long", "order_status": "filled",
                 "order_response": {"filled_at": "2026-10-13T13:40:00Z", "filled_avg_price": 10}},
                {"ticker": "CCC", "playbook_name": "support_bounce_swing", "trade_direction": "long",
                 "order_status": "waiting_confirmation", "confirmation_checks": {"trigger": False}},
                {"ticker": "DDD", "playbook_name": "support_bounce_swing", "trade_direction": "long",
                 "order_status": "waiting_confirmation", "confirmation_checks": {"trigger": False}}]})
            asked = []

            def prices(tickers):
                asked.extend(tickers)
                return {"AAA": {"at_0935": 100.0, "close": 103.0}, "SSS": {"at_0935": 50.0, "close": 48.0},
                        "CCC": {"at_0935": 20.0, "close": 21.0}}          # DDD has no price: stays unknown
            report = psr.build(out, TODAY, spy_move=0.0, prices=prices)
        self.assertEqual(sorted(asked), ["AAA", "CCC", "DDD", "SSS"])     # trader-at-start entries are not priced
        rows = {r["playbook"]: r for r in report["miltos_wait_cost"]["by_strategy"]}
        bounce = rows["support_bounce_swing"]
        self.assertEqual((bounce["miltos_entries"], bounce["average_wait_cost_pct"]), (1, 2.0))   # paid 102 vs 100
        self.assertEqual((bounce["never_entered"], bounce["priced_never_entered"],
                          bounce["average_move_if_entered_at_0935_pct"]), (2, 1, 5.0))
        self.assertEqual(rows["early_accumulation_swing"]["average_wait_cost_pct"], 2.0)   # short sold 49 < 50: worse
        self.assertNotIn("momentum_12_1", rows)
        self.assertIn("Κόστος αναμονής του Miltos", psr.render(report))

    def test_no_price_source_keeps_the_wait_cost_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            write(out, "yankos_paper_trades_latest.json", {"run_timestamp": "2026-10-13T16:40:00+03:00", "openings": [
                {"ticker": "AAA", "playbook_name": "support_bounce_swing", "trade_direction": "long",
                 "order_status": "filled", "miltos_activated_at": "2026-10-13T18:02:00+03:00",
                 "order_response": {"filled_at": "2026-10-13T15:02:00Z", "filled_avg_price": 102}}]})
            row = psr.build(out, TODAY, spy_move=0.0)["miltos_wait_cost"]["by_strategy"][0]
        self.assertEqual((row["miltos_entries"], row["average_wait_cost_pct"], row["priced_entries"]), (1, None, 0))


if __name__ == "__main__":
    unittest.main()
