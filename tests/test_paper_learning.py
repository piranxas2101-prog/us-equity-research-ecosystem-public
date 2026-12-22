"""Learning from paper trades: ledger records, counterfactuals, judgement only with enough trades, proposals as
candidates only, and the period reports."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

import paper_learning as pl
import paper_trade_ledger as ledger

SESSION = date(2026, 10, 15)


def write(folder: Path, name: str, payload) -> None:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")


def session_files(out: Path) -> None:
    intent = {"agent": "yankos", "playbook_name": "support_bounce_swing", "trade_direction": "long",
              "signal_score": 10.0, "strategy_rank_pct": 0.95, "notional_usd": 250.0}
    write(out, "koulis_order_intents_latest.json", {
        "generated_at": "2026-10-15T13:35:00+00:00", "run_id": "full_research_x",
        "approved_intents": [{**intent, "ticker": "PGY"}, {**intent, "ticker": "ASND"}, {**intent, "ticker": "KARO"}],
        "blocked_intents": [{**intent, "ticker": "LEFT", "block_reason": "portfolio_order_limit"},
                            {**intent, "ticker": "OLD", "block_reason": "stale_primary_data"}]})
    write(out, "trader_paper_trading_run_latest.json", {"risk_settings": {
        "holding_period_rule": "same_day_flat", "stop_loss_pct": 0.03, "take_profit_pct": 0.06}})
    fill = lambda price, at: {"filled_avg_price": str(price), "filled_at": at}  # noqa: E731
    write(out, "yankos_paper_trades_latest.json", {"openings": [
        {"ticker": "PGY", "playbook_name": "support_bounce_swing", "trade_direction": "long", "order_status": "filled",
         "refreshed_order_response": fill(16.8, "2026-10-15T14:46:13.245975238Z")},
        {"ticker": "ASND", "playbook_name": "support_bounce_swing", "trade_direction": "long", "order_status": "filled",
         "refreshed_order_response": fill(233.846, "2026-10-15T14:05:48Z")},
        {"ticker": "KARO", "playbook_name": "support_bounce_swing", "trade_direction": "long",
         "order_status": "waiting_confirmation"}]})
    write(out, "paper_session/actions_20261015.jsonl", json.dumps({
        "agent": "yankos", "ticker": "PGY", "action_type": "close_position", "position_plpc": 0.066,
        "decision_reason": "yankos closes PGY because today's paper positions must be flat before the session ends.",
        "refreshed_response_payload": fill(17.91, "2026-10-15T19:56:05Z")}) + "\n")
    write(out, "preopen/preopen_check_latest.json", {"checked_at": "2026-10-15T13:02:00+00:00", "rows": [
        {"agent": "yankos", "ticker": "PGY", "playbook": "support_bounce_swing", "direction": "long", "decision": "kept",
         "gap_pct": -2.38},
        {"agent": "yankos", "ticker": "TSM", "playbook": "rsi2_mean_reversion", "direction": "long",
         "decision": "demoted_to_watch", "gap_pct": -3.39, "demote_reasons": ["gap"]}]})
    write(out, "macro_environment_latest.json", {"market": {"state": "up_calm"}})


class LedgerTests(unittest.TestCase):
    def test_a_session_becomes_trades_and_the_decisions_that_did_not_trade(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            session_files(out)
            broker = lambda day: [  # noqa: E731 - only the missing ASND exit comes from the broker
                {"symbol": "ASND", "side": "sell", "status": "filled", "filled_avg_price": "226.97",
                 "filled_at": "2026-10-15T15:10:00Z"}]
            records = {(r["kind"], r["ticker"]): r for r in ledger.build_records(out, SESSION, orders=broker)}
            pgy = records[("trade", "PGY")]
            self.assertEqual((pgy["exit_reason"], pgy["result_pct"], pgy["market_state"]), ("end_of_day", 6.607, "up_calm"))
            self.assertEqual(pgy["preopen"]["gap_pct"], -2.38)
            asnd = records[("trade", "ASND")]
            self.assertEqual((asnd["exit_reason"], asnd["exit_reason_inferred"], asnd["result_pct"]),
                             ("stop_loss", True, -2.94))
            self.assertIn(("approved_not_entered", "KARO"), records)
            self.assertIn(("preopen_demoted", "TSM"), records)
            self.assertIn(("koulis_left_out", "LEFT"), records)
            self.assertNotIn(("koulis_left_out", "OLD"), records)           # not a portfolio-limit block
            self.assertEqual(ledger.build_records(out, date(2026, 10, 14)), [])  # no session that day

    def test_an_idea_the_recheck_at_the_open_restored_is_a_candidate_not_a_take_down(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            session_files(out)
            write(out, "preopen/yankos_strategy_preopen_latest.json", {"results": [
                {"ticker": "TSM", "playbook_name": "rsi2_mean_reversion", "trade_direction": "long",
                 "signal_verdict": "candidate", "signal_score": 8.0, "execution_eligible": True,
                 "open_recheck": {"decision": "restored"}}]})
            records = {(r["kind"], r["ticker"]): r for r in ledger.build_records(out, SESSION, orders=lambda day: [])}
            self.assertNotIn(("preopen_demoted", "TSM"), records)
            self.assertEqual(records[("shadow_candidate", "TSM")]["categories"]["open_recheck"], "restored")
            self.assertEqual(records[("trade", "PGY")]["categories"]["open_recheck"], "none")

    def test_fundamental_composites_and_the_filter_are_tagged_and_blocked_entries_are_measured(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            session_files(out)
            write(out, "giannis_rule_based_latest.json", {"results": [
                {"ticker": "TSM", "fundamental_factors": {"composites": {"long_quality": 90.0, "avoid": 5.0}}},
                {"ticker": "APP", "fundamental_factors": {"composites": {"long_quality": 88.0, "avoid": None}}}]})
            blocked = {"mode": "active", "blocked": True, "rule": "short_max_long_quality",
                       "reason": "fundamental_filter_short_on_quality", "eligible_before": True}
            write(out, "preopen/yankos_strategy_preopen_latest.json", {"results": [
                {"ticker": "TSM", "playbook_name": "rsi2_mean_reversion", "trade_direction": "long",
                 "signal_verdict": "candidate", "signal_score": 8.0, "execution_eligible": True,
                 "fundamental_filter": {"mode": "active", "blocked": False, "rule": None}},
                {"ticker": "APP", "playbook_name": "rsi2_mean_reversion", "trade_direction": "short",
                 "signal_verdict": "candidate", "signal_score": 7.0, "execution_eligible": False,
                 "fundamental_filter": blocked}]})
            records = {(r["kind"], r["ticker"]): r for r in ledger.build_records(out, SESSION, orders=lambda day: [])}
            tsm = records[("shadow_candidate", "TSM")]["categories"]
            self.assertEqual((tsm["long_quality"], tsm["avoid"], tsm["fundamental_filter"]),
                             ("top 20%", "bottom 20%", "pass"))
            app = records[("filter_blocked", "APP")]
            self.assertEqual(app["block_reason"], "fundamental_filter_short_on_quality")
            self.assertEqual((app["categories"]["avoid"], app["categories"]["fundamental_filter"]),
                             ("unknown", "blocked"))  # an unknown composite stays the label "unknown"
            self.assertNotIn(("shadow_candidate", "APP"), records)
            pgy = records[("trade", "PGY")]["categories"]
            self.assertEqual((pgy["long_quality"], pgy["fundamental_filter"]), ("unknown", "unknown"))
            evaluation = pl.evaluate(list(records.values()))
            check = next(c for c in evaluation["control_team"] if c["check"] == "fundamental_filter")
            self.assertEqual(check["other"]["known"], 0)

    def test_the_filter_is_compared_with_what_it_let_through_in_the_same_cell(self):
        # Periklis review 2026-12-12: blocked shorts against the passed shorts of the same agent/playbook/direction,
        # never against every shadow candidate (longs and the other trader included)
        def rec(kind, ticker, direction, tag, agent="periklis", playbook="momentum_12_1", day="2026-12-01"):
            return {"record_id": f"{kind}{ticker}", "kind": kind, "agent": agent, "playbook": playbook,
                    "direction": direction, "ticker": ticker, "session_date": day,
                    "categories": {"fundamental_filter": tag}}
        blocked = [rec("filter_blocked", "AAA", "short", "blocked")]
        records = blocked + [
            rec("shadow_candidate", "BBB", "short", "pass"),
            rec("shadow_candidate", "CCC", "long", "pass"),                              # other direction
            rec("shadow_candidate", "DDD", "short", "pass", agent="yankos"),             # other trader
            rec("shadow_candidate", "EEE", "short", "pass", playbook="gap_fade"),         # other playbook
            rec("shadow_candidate", "FFF", "short", "unknown"),                          # unknown tag: neither
            rec("shadow_candidate", "GGG", "short", None),                               # no tag: neither
            rec("shadow_candidate", "JJJ", "short", "pass", day="2026-12-02"),           # other session (P3)
            rec("trade", "HHH", "short", "pass")]                                        # measured otherwise
        self.assertEqual([r["ticker"] for r in pl.filter_counterparts(blocked, records)], ["BBB"])
        self.assertEqual(pl.filter_counterparts([], records), [])

    def test_a_complete_record_is_never_rewritten_and_an_incomplete_one_is_completed(self):
        with tempfile.TemporaryDirectory() as folder, closing(ledger.connect(Path(folder) / "l.db")) as conn:
            base = {"record_id": "ptr_1", "session_date": "2026-10-15", "kind": "trade", "complete": False}
            self.assertEqual(ledger.store(conn, [base])["inserted"], 1)
            self.assertEqual(ledger.store(conn, [{**base, "complete": True, "result_pct": 1.0}])["completed"], 1)
            self.assertEqual(ledger.store(conn, [{**base, "complete": True, "result_pct": 9.0}])["kept"], 1)
            self.assertEqual(ledger.load(conn)[0]["result_pct"], 1.0)


def trade(day: int, outcome: float, playbook: str = "rsi2_mean_reversion", kind: str = "trade") -> dict:
    return {"record_id": f"r{day}{playbook}{outcome}{kind}", "session_date": f"2026-11-{day:02d}", "kind": kind,
            "agent": "yankos", "ticker": "T", "playbook": playbook, "direction": "long", "holding_class": "day",
            "market_state": "up_calm", "exit_reason": "end_of_day", "outcome_pct": outcome, "excess_pct": outcome - 0.2}


class EvaluationTests(unittest.TestCase):
    def test_few_trades_are_insufficient_and_nothing_is_proposed(self):
        evaluation = pl.evaluate([trade(1, 2.0), trade(2, -1.0)])
        self.assertEqual(evaluation["overall"]["status"], "insufficient_sample")
        self.assertEqual(pl.proposals(evaluation), [])
        self.assertFalse(evaluation["active_decisions_changed"])

    def test_a_losing_strategy_with_enough_trades_becomes_a_candidate_proposal(self):
        rows = [trade(1 + i % 12, -1.0 if i % 3 else 0.5) for i in range(36)]
        evaluation = pl.evaluate(rows)
        cell = evaluation["strategies"]["yankos · rsi2_mean_reversion · long"]
        self.assertEqual(cell["status"], "judged")
        found = pl.proposals(evaluation)
        self.assertTrue(any(p["criterion_id"].startswith("live_strategy_underperforms:yankos:rsi2") for p in found))

    def test_the_control_team_is_judged_from_what_would_have_happened(self):
        traded = [trade(1 + i % 12, -0.5, kind="shadow_candidate") for i in range(36)]  # what the check kept
        demoted = [trade(1 + i % 12, 1.5, kind="preopen_demoted") for i in range(36)]
        check = {c["check"]: c for c in pl.evaluate(traded + demoted)["control_team"]}["preopen_check"]
        self.assertEqual(check["verdict"], "the other side did better")
        self.assertTrue(any(p["criterion_id"] == "control_team:preopen_check"
                            for p in pl.proposals(pl.evaluate(traded + demoted))))

    def test_miltos_is_judged_only_on_the_entries_he_judged(self):
        # code review 2026-12-11: from 2026-12-21 a swing long enters at the open (RULES_REVIEW s.33) and is recorded
        # with judged_by_miltos False; those trades are not his, so they must not make a lesson about him
        at_open = {"miltos_confirmation": {"entry_mode": "open", "judged_by_miltos": False, "confirmed": None}}
        mine = [trade(1 + i % 12, 1.5, kind="approved_not_entered") for i in range(36)]
        his = [{**trade(1 + i % 12, 1.0), "record_id": f"h{i}",
                "miltos_confirmation": {"judged_by_miltos": True, "confirmed": True}} for i in range(36)]
        opens = [{**trade(1 + i % 12, -3.0), "record_id": f"o{i}", **at_open} for i in range(36)]
        check = {c["check"]: c for c in pl.evaluate(mine + his + opens)["control_team"]}["miltos"]
        self.assertEqual(check["traded"]["known"], 36)
        self.assertEqual(check["other_minus_traded_pct"], 0.5)  # 1.5 against his 1.0, not against the open entries
        skipped = [{**r, "record_id": "x" + r["record_id"], **at_open} for r in mine]
        self.assertEqual({c["check"]: c for c in pl.evaluate(skipped + his)["control_team"]}["miltos"]["other"]["known"],
                         0)

    def test_counterfactuals_come_from_the_store_once_the_session_is_there(self):
        with tempfile.TemporaryDirectory() as folder, closing(ledger.connect(Path(folder) / "l.db")) as conn:
            record = {**trade(15, 0.0, kind="preopen_demoted"), "session_date": "2026-10-15", "ticker": "TSM"}
            prices = lambda t, d: (100.0, 103.0) if t == "TSM" else (500.0, 505.0)  # noqa: E731
            self.assertEqual(pl.fill_counterfactuals(conn, [record], lambda t, d: (None, None)), 0)  # not stored yet
            self.assertEqual(pl.fill_counterfactuals(conn, [record], prices), 1)
            pl.attach_counterfactuals(conn, [record])
            self.assertEqual((record["open_close_pct"], record["spy_open_close_pct"], record["excess_pct"]), (3.0, 1.0, 2.0))


def shadow(day: int, sector: str, beats: bool, i: int) -> dict:
    return {"record_id": f"s{day}-{sector}-{i}", "session_date": f"2026-11-{day:02d}", "kind": "shadow_candidate",
            "agent": "periklis", "ticker": f"T{i}", "playbook": "momentum_12_1", "direction": "long",
            "outcome_pct": 1.0 if beats else -1.0, "excess_pct": 0.5 if beats else -0.5,
            "categories": {"sector": sector, "piotroski": "unknown"}}


class CategoryTests(unittest.TestCase):
    DAYS = [2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 16, 17]  # three weeks of sessions

    def test_a_real_and_repeated_difference_is_found(self):
        rows = []
        for day in self.DAYS:
            rows += [shadow(day, "Technology", i < 4, i) for i in range(5)]     # 80% beat SPY
            rows += [shadow(day, "Industrials", i < 2, i + 5) for i in range(5)]  # 40% beat SPY
        found = pl.category_findings(rows)["findings"]
        tech = [f for f in found if f["value"] == "Technology"]
        self.assertEqual(len(tech), 1)
        self.assertEqual((tech[0]["effect_pct_points"], tech[0]["weeks_same_direction"]), (40.0, 3))
        self.assertFalse([f for f in found if f["value"] == "unknown"])           # unknown is never a finding
        proposed = [p["criterion_id"] for p in pl.proposals({"strategies": {}, "control_team": [],
                                                              "category_findings": {"findings": tech}})]
        self.assertEqual(proposed, ["category:prefer:periklis:momentum_12_1:long:sector=Technology"])

    def test_a_difference_from_a_single_lucky_week_is_not_a_finding(self):
        rows = []
        for day in self.DAYS:
            lucky = day <= 6  # Technology beats only in the first week
            rows += [shadow(day, "Technology", lucky or i < 2, i) for i in range(5)]
            rows += [shadow(day, "Industrials", i < 2, i + 5) for i in range(5)]
        result = pl.category_findings(rows)
        self.assertEqual([f for f in result["findings"] if f["value"] == "Technology"], [])

    def test_too_few_records_are_not_tested(self):
        rows = [shadow(day, "Technology", True, 0) for day in self.DAYS[:3]]
        self.assertEqual(pl.category_findings(rows)["tests"], 0)


class ReportTests(unittest.TestCase):
    def test_periods_and_what_is_due_each_night(self):
        self.assertEqual(pl.period_bounds("week", date(2026, 10, 16))[:2], (date(2026, 10, 12), date(2026, 10, 18)))
        self.assertEqual(pl.period_bounds("quarter", date(2026, 11, 5))[2], "2026-Q4")
        self.assertEqual(pl.period_bounds("quarter", date(2026, 12, 31))[1], date(2026, 12, 31))
        self.assertEqual(pl.due_periods(date(2026, 10, 17)), [("week", date(2026, 10, 16))])        # a Saturday
        self.assertEqual([p for p, _ in pl.due_periods(date(2027, 1, 1))], ["month", "quarter", "year"])
        self.assertEqual(pl.due_periods(date(2026, 10, 20)), [])

    def test_the_report_states_what_it_cannot_judge_yet(self):
        evaluation = pl.evaluate([trade(1, 2.0)])
        text = pl.render_report("week", "2026-W45", date(2026, 11, 2), date(2026, 11, 8), evaluation,
                                pl.trade_review([{**trade(1, 2.0), "agent": "yankos"}]), [])
        self.assertIn("ανεπαρκές δείγμα", text)
        self.assertIn("Sokratis", text)
        self.assertIn("Καμία ακόμη", text)


def held(day: int, outcome: float | None, horizon: int = 60, exit_reason: str = "scaled_stop") -> dict:
    """A quarter trade entered on 2026-10-<day>; ``outcome`` None = still open."""
    return {**trade(day, 0.0), "record_id": f"h{day}{outcome}{exit_reason}", "session_date": f"2026-10-{day:02d}",
            "holding_class": "quarter", "holding_horizon_sessions": horizon, "playbook": "support_bounce_swing",
            "exit_reason": exit_reason if outcome is not None else "held_on_horizon", "outcome_pct": outcome,
            "result_pct": outcome, "excess_pct": None if outcome is None else outcome - 0.2,
            "ticker": "LMAT", "entry_price": 100.0}


class MaturityTests(unittest.TestCase):
    """Owner 2026-11-15: a held trade is judged only once its planned window has passed."""

    def test_sessions_are_counted_on_the_exchange_calendar(self):
        import trading_clock
        self.assertEqual(trading_clock.sessions_after(date(2026, 11, 13), date(2026, 11, 16)), 1)  # Fri -> Mon
        self.assertEqual(trading_clock.sessions_after(date(2026, 11, 13), date(2026, 11, 13)), 0)
        self.assertEqual(trading_clock.sessions_after(date(2026, 11, 20), date(2026, 11, 30)), 5)  # Thanksgiving

    def test_a_quarter_trade_stopped_early_is_not_judged_before_its_window(self):
        rows = [trade(1 + i % 12, 0.5) for i in range(36)] + [held(26, -6.0), held(26, None)]
        evaluation = pl.evaluate(rows, as_of=date(2026, 11, 13))
        self.assertEqual(evaluation["trades"], 38)
        self.assertEqual(evaluation["trades_judged"], 36)
        self.assertEqual(evaluation["overall"]["mean_pct"], 0.5)
        self.assertNotIn("yankos · support_bounce_swing · long", evaluation["strategies"])
        self.assertNotIn("scaled_stop", evaluation["exit_reasons"])
        cell = evaluation["maturity"]["classes"]["quarter"]
        self.assertEqual((cell["records"], cell["closed_early"], cell["open"]), (2, 1, 1))
        self.assertEqual(cell["closed_early_mean_pct"], -6.0)

    def test_once_the_window_has_passed_the_whole_cohort_is_judged(self):
        rows = [held(1, -6.0), held(1, 4.0, exit_reason="horizon_end")]
        evaluation = pl.evaluate(rows, as_of=date(2027, 1, 30))
        self.assertEqual(evaluation["trades_judged"], 2)
        self.assertEqual(evaluation["overall"]["mean_pct"], -1.0)
        self.assertEqual(evaluation["maturity"]["immature"], 0)

    def test_same_day_trades_are_mature_at_once(self):
        self.assertEqual(pl.maturity(trade(13, 1.0), date(2026, 11, 13)), "mature")

    def test_an_open_trade_is_marked_at_the_last_close_and_unknown_without_a_price(self):
        long, short = held(26, None), {**held(27, None), "direction": "short"}
        missing = {**held(28, None), "ticker": "NONE"}
        prices = lambda t, d: (None, None) if t == "NONE" else (101.0, 95.0)  # noqa: E731
        pl.attach_open_marks([long, short, missing], prices, date(2026, 11, 13))
        self.assertEqual(long["open_mark_pct"], -5.0)
        self.assertEqual(short["open_mark_pct"], 5.0)
        self.assertIsNone(missing["open_mark_pct"])
        summary = pl.maturity_summary([long, short, missing], date(2026, 11, 13))["classes"]["quarter"]
        self.assertEqual((summary["open"], summary["open_marked"], summary["open_mark_mean_pct"]), (3, 2, 0.0))

    def test_an_open_trade_takes_the_latest_stored_close_when_the_day_is_not_stored_yet(self):
        # owner 2026-11-17: the evening evaluation runs before the nightly stores the day's bar
        record = held(26, None)
        prices = lambda t, d: (101.0, 95.0) if d == date(2026, 11, 13) else (None, None)  # noqa: E731
        pl.attach_open_marks([record], prices, date(2026, 11, 16))
        self.assertEqual((record["open_mark_pct"], record["open_mark_session"]), (-5.0, "2026-11-13"))
        summary = pl.maturity_summary([record], date(2026, 11, 16))["classes"]["quarter"]
        self.assertEqual(summary["open_mark_sessions"], ["2026-11-13"])
        stale = held(26, None)
        pl.attach_open_marks([stale], lambda t, d: (None, None), date(2026, 11, 16))
        self.assertEqual((stale["open_mark_pct"], stale["open_mark_session"]), (None, None))

    def test_the_report_shows_the_immature_trades_apart(self):
        evaluation = pl.evaluate([trade(1, 2.0), held(26, -6.0)], as_of=date(2026, 11, 13))
        text = pl.render_report("week", "2026-W46", date(2026, 11, 9), date(2026, 11, 13), evaluation,
                                pl.trade_review([]), [])
        self.assertIn("δεν έχουν ωριμάσει", text)
        self.assertIn("μόνο ώριμα trades", text)


class LateCloseTests(unittest.TestCase):
    """Owner 2026-12-15 ("yes, apart"): a same-day trade no one closed is shown on its own line and judged nowhere."""

    def late(self, **more) -> dict:
        return {**trade(20, -9.0), "exit_reason": ledger.LATE_CLOSE, "holding_class": "day", "result_pct": -9.0,
                "simulation": {"entered": True, "result_pct": 1.0}, **more}

    def test_it_changes_no_judged_figure_and_opens_no_lesson(self):
        rows = [trade(1 + i % 12, -1.0) for i in range(pl.MIN_TRADES - 1)]
        as_of = date(2026, 11, 30)
        without, with_late = (pl.evaluate(r, as_of=as_of) for r in (rows, rows + [self.late()]))
        for key in ("overall", "strategies", "holding_classes", "market_states", "exit_reasons", "control_team",
                    "simulation_fidelity", "category_findings", "strategy_tiers", "trades_judged", "maturity"):
            self.assertEqual(with_late[key], without[key], key)
        self.assertEqual(pl.proposals(with_late), [])
        self.assertEqual((with_late["trades"], with_late["trades_with_result"]), (pl.MIN_TRADES, pl.MIN_TRADES))
        self.assertEqual((with_late["late_closes"]["known"], with_late["late_closes"]["mean_pct"]), (1, -9.0))

    def test_a_lesson_does_not_count_it_either(self):
        rows = [trade(1 + i % 12, -1.0) for i in range(5)]
        for criterion in ("live_strategy_underperforms:yankos:rsi2_mean_reversion:long",
                          "category:avoid:yankos:rsi2_mean_reversion:long:sector=Tech"):
            tagged = [{**r, "categories": {"sector": "Tech"}} for r in rows] + [
                {**r, "categories": {"sector": "Energy"}} for r in rows]
            late = [self.late(categories={"sector": s}) for s in ("Tech", "Energy")]
            self.assertEqual(pl.lesson_sample(criterion, tagged + late), pl.lesson_sample(criterion, tagged))

    def test_only_a_trade_no_one_closed_is_left_out(self):
        as_of = date(2026, 12, 15)
        self.assertFalse(pl.judged(self.late(), as_of))
        # BB, BMI, ETON of 2026-12-11: closed at the end of the day, only the fill came at the next open
        queued = {**trade(11, -2.0), "exit_session": "2026-11-12", "result_basis": "fill"}
        # the held trades of 2026-11-26 / 2026-12-03, repaired at their fills: their own rule closed them
        repaired = {**held(1, -5.1, horizon=10, exit_reason="thesis_direction_flip"), "exit_session": "2026-10-30",
                    "exit_order_ids": ["rejected", "real"], "result_basis": "fill"}
        for record in (queued, repaired):
            self.assertTrue(pl.judged(record, as_of))

    def test_the_report_gives_it_its_own_line_only_when_there_is_one(self):
        def text(rows):
            return pl.render_report("day", "x", date(2026, 10, 1), date(2026, 10, 30), pl.evaluate(rows), pl.trade_review(rows), [])
        self.assertIn("Καθυστερημένα κλεισίματα", text([trade(1, 1.0), self.late()]))
        self.assertNotIn("Καθυστερημένα κλεισίματα", text([trade(1, 1.0)]))


class MarketReadingTests(unittest.TestCase):
    """Owner 2026-11-15: every record read with the five-sided market reading of the night before."""

    TIMELINE = {"2026-11-03": {"session": "2026-11-03", "trend": "down", "mood": "anxious", "participation": "narrow",
                               "appetite": "on", "rewards": "both"},
                "2026-11-04": {"session": "2026-11-04", "trend": "down", "mood": "calm", "participation": "mixed",
                               "appetite": None, "rewards": "shorts"}}

    def test_the_reading_is_the_night_before_and_a_missing_side_stays_unknown(self):
        record = {**trade(5, 1.0), "categories": {"sector": "Tech"}}
        pl.attach_market_reading([record], self.TIMELINE)
        self.assertEqual(record["market_reading_session"], "2026-11-04")
        self.assertEqual(record["market_trend_mood"], "down · calm")
        self.assertEqual(record["market_appetite"], "unknown")
        self.assertEqual(record["categories"]["market_rewards"], "shorts")
        self.assertEqual(record["categories"]["sector"], "Tech")

    def test_the_night_of_the_session_itself_is_not_used(self):
        record = trade(4, 1.0)
        pl.attach_market_reading([record], self.TIMELINE)
        self.assertEqual(record["market_reading_session"], "2026-11-03")

    def test_without_a_timeline_the_records_own_reading_stands_in_else_unknown(self):
        own = {**trade(5, 1.0), "market_reading": {"session": "2026-11-04", "trend": "up", "mood": "calm"}}
        bare = trade(6, 1.0)
        pl.attach_market_reading([own, bare], {})
        self.assertEqual(own["market_trend_mood"], "up · calm")
        self.assertEqual(own["market_rewards"], "unknown")
        self.assertEqual(bare["market_trend_mood"], "unknown · unknown")

    def test_the_evaluation_groups_and_the_report_show_the_reading(self):
        rows = [trade(4, 1.0), trade(5, -1.0)]
        pl.attach_market_reading(rows, self.TIMELINE)
        evaluation = pl.evaluate(rows)
        self.assertEqual(set(evaluation["market_readings"]), {"down · anxious", "down · calm"})
        self.assertEqual(set(evaluation["market_sides"]["rewards"]), {"both", "shorts"})
        text = pl.render_report("week", "w", date(2026, 11, 2), date(2026, 11, 6), evaluation, pl.trade_review([]), [])
        self.assertIn("down · anxious", text)

    def test_the_timeline_is_read_from_the_review_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "review.json"
            path.write_text(json.dumps({"timeline": list(self.TIMELINE.values())}), encoding="utf-8")
            self.assertEqual(set(pl.load_market_timeline(path)), {"2026-11-03", "2026-11-04"})
            self.assertEqual(pl.load_market_timeline(Path(folder) / "missing.json"), {})


class HoldingCategoryTextTests(unittest.TestCase):
    def test_avoid_says_less_often_and_prefer_says_more_often(self):
        # 2026-11-18: the "avoid" lessons said "more often" although their numbers said less often
        findings = [{"class": "week", "tag": "sector", "value": "Materials", "effect_pct_points": -19.6, "records": 803},
                    {"class": "week", "tag": "sector", "value": "Financials", "effect_pct_points": 11.8, "records": 1137}]
        texts = {p["criterion_id"].rsplit(":", 1)[1]: p["proposed_change"] for p in
                 pl.proposals({"strategies": {}, "control_team": {}, "holding_category_findings": {"findings": findings}})
                 if p["criterion_id"].startswith("holding_by_category:")}
        self.assertIn("avoid the week hold", texts["avoid"])
        self.assertIn("less often than elsewhere", texts["avoid"])
        self.assertIn("prefer the week hold", texts["prefer"])
        self.assertIn("more often than elsewhere", texts["prefer"])

if __name__ == "__main__":
    unittest.main()
