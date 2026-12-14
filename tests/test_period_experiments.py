"""The measurement period's pre-registered experiments: one yardstick, one observation per session, Holm, verdicts
only after the judge date, unknown categories in neither group, and the ledger opened read-only."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import period_experiments as pe

ROOT = Path(__file__).resolve().parents[1]
CELL = {"agent": "yankos", "playbook": "support_bounce_swing", "direction": "long"}
TAG = {"id": "T", "title": "t", "lesson_ids": ["l1"], "kind": "tag_in_cell", **CELL, "tag": "market_cap",
       "value": "mega", "lean": "worse"}
BOOK = {"id": "B", "title": "b", "lesson_ids": ["l2"], "kind": "cell_vs_book", **CELL, "lean": "worse"}
HOLD = {"id": "H", "title": "h", "lesson_ids": ["l3"], "kind": "hold_in_cell", **CELL, "lean": "better",
        "short": {"holding_class": "week", "rule": "fixed"}, "long": {"holding_class": "month", "rule": "fixed"},
        "judge_date": "2027-01-25"}
WEEK, MONTH = ("week", "fixed"), ("month", "fixed")


def config(*experiments: dict) -> dict:
    return {"period": {"id": "P", "start": "2026-11-23", "end": "2026-12-18", "judge_date": "2026-12-29"},
            "yardstick": {"holding_class": "week", "rule": "fixed", "description": "d"}, "min_sessions": 15,
            "alpha": 0.05, "experiments": list(experiments)}


def row(day: int, excess: float, *, cap: str | None = "mid", cell: dict | None = None, month: float | None = None,
        week: bool = True) -> dict:
    cats = {} if cap is None else {"market_cap": cap}
    holds = {WEEK: excess} if week else {}
    if month is not None:
        holds[MONTH] = month
    return {"session_date": f"2026-12-{day:02d}", "kind": "shadow_candidate", **(cell or CELL),
            "categories": cats, "holds": holds}


def days(n: int) -> list[int]:
    return list(range(1, n + 1))


class PeriodExperimentsTests(unittest.TestCase):
    def test_the_registry_is_valid_and_names_the_kept_lessons(self) -> None:
        cfg = pe.load_config(ROOT / "period_experiments.json")
        self.assertEqual(len(cfg["experiments"]), 6)
        self.assertEqual(sum(len(e["lesson_ids"]) for e in cfg["experiments"]), 6)
        self.assertLess(cfg["period"]["end"], cfg["period"]["judge_date"])
        e1a = next(e for e in cfg["experiments"] if e["id"] == "E1a")  # owner 2026-11-18: the hold, not the entry
        self.assertEqual((e1a["kind"], e1a["lean"], e1a["judge_date"]), ("hold_in_cell", "better", "2027-01-25"))
        self.assertEqual(pe.measures(cfg), {WEEK, MONTH})

    def test_bad_registries_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            for bad in (config(TAG, TAG), config({**TAG, "kind": "other"}), config({**TAG, "value": "unknown"}),
                        config({**HOLD, "long": HOLD["short"]}), config({**HOLD, "long": {}}),
                        config({**HOLD, "judge_date": "2026-12-10"}),
                        {**config(TAG), "period": {"id": "P", "start": "2026-12-18", "end": "2026-12-01",
                                                   "judge_date": "2026-12-29"}}):
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError):
                    pe.load_config(path)

    def test_unknown_category_is_in_neither_group(self) -> None:
        rows = [row(1, -1.0, cap="mega"), row(1, 1.0, cap="mid"), row(1, 9.0, cap="unknown"), row(1, 9.0, cap=None)]
        inside, rest = pe.groups(rows, TAG)
        self.assertEqual([r["excess_pct"] for r in inside], [-1.0])
        self.assertEqual([r["excess_pct"] for r in rest], [1.0])

    def test_cell_vs_book_compares_with_every_other_candidate(self) -> None:
        other = {"agent": "periklis", "playbook": "momentum_12_1", "direction": "long"}
        inside, rest = pe.groups([row(1, 1.0), row(1, 2.0, cell=other)], BOOK)
        self.assertEqual((len(inside), len(rest)), (1, 1))

    def test_one_observation_per_session(self) -> None:
        # ten candidates on one day count as one difference, not ten cases
        rows = [row(1, -1.0, cap="mega") for _ in range(10)] + [row(1, 1.0), row(2, -1.0, cap="mega")]
        diffs = pe.daily_differences(*pe.groups(rows, TAG))
        self.assertEqual(diffs, [("2026-12-01", -2.0)])  # day 2 has no comparison group: left out

    def test_holm_adjusts_and_an_undefined_test_still_counts_in_m(self) -> None:
        out = pe.holm({"a": 0.01, "b": 0.04, "c": None, "d": 0.03})
        self.assertEqual(out["c"], None)
        self.assertAlmostEqual(out["a"], 0.04)  # m = 4: the undefined test counts as p = 1
        self.assertAlmostEqual(out["d"], 0.09)
        self.assertAlmostEqual(out["b"], 0.09)  # monotone: never below the previous step

    def test_hold_in_cell_compares_the_same_candidates_held_two_ways(self) -> None:
        rows = [row(1, 1.0, month=-1.0), row(1, 3.0, month=0.0), row(1, 9.0),  # month not matured: left out
                row(1, 5.0, month=-5.0, cell={"agent": "periklis", "playbook": "x", "direction": "long"})]
        short, long = pe.groups(rows, HOLD)
        self.assertEqual(([r["excess_pct"] for r in short], [r["excess_pct"] for r in long]), ([1.0, 3.0], [-1.0, 0.0]))
        self.assertEqual(pe.daily_differences(short, long), [("2026-12-01", 2.5)])

    def test_an_experiment_with_its_own_judge_date_waits_and_counts_as_one_for_the_others(self) -> None:
        rows = [r for d in days(18) for r in (row(d, -2.0 - d % 3, cap="mega", month=-5.0 - d % 2), row(d, 1.0))]
        cfg = config(TAG, HOLD)
        early = pe.judge(cfg, rows, today=date(2026, 12, 29), start=date(2026, 12, 1), end=date(2026, 12, 18))
        tag, hold = early["experiments"]
        self.assertEqual((early["verdict"], tag["verdict"], hold["verdict"]), ("judged", "passed", "collecting"))
        alone = pe.judge(config(TAG), rows, today=date(2026, 12, 29), start=date(2026, 12, 1), end=date(2026, 12, 18))
        self.assertGreaterEqual(tag["p_holm"], alone["experiments"][0]["p_holm"])  # m = 2 even before H is judged
        late = pe.judge(cfg, rows, today=date(2027, 1, 25), start=date(2026, 12, 1), end=date(2026, 12, 18))
        self.assertEqual(late["experiments"][1]["verdict"], "passed")  # week beat month on every day

    def test_before_the_judge_date_nothing_is_decided(self) -> None:
        rows = [r for d in days(18) for r in (row(d, -2.0 - d % 3, cap="mega"), row(d, 1.0))]
        result = pe.judge(config(TAG), rows, today=date(2026, 12, 28), start=date(2026, 12, 1), end=date(2026, 12, 18))
        self.assertEqual(result["verdict"], "collecting")
        self.assertEqual(result["experiments"][0]["verdict"], "collecting")
        self.assertEqual(result["experiments"][0]["sessions"], 18)

    def test_after_the_judge_date_a_consistent_effect_passes(self) -> None:
        rows = [r for d in days(18) for r in (row(d, -2.0 - d % 3, cap="mega"), row(d, 1.0))]
        result = pe.judge(config(TAG), rows, today=date(2026, 12, 29), start=date(2026, 12, 1), end=date(2026, 12, 18))
        self.assertEqual(result["verdict"], "judged")
        self.assertEqual(result["experiments"][0]["verdict"], "passed")

    def test_an_effect_in_the_other_direction_fails(self) -> None:
        rows = [r for d in days(18) for r in (row(d, 2.0 + d % 3, cap="mega"), row(d, 1.0))]
        result = pe.judge(config(TAG), rows, today=date(2026, 12, 29), start=date(2026, 12, 1), end=date(2026, 12, 18))
        self.assertEqual(result["experiments"][0]["verdict"], "failed")

    def test_beta_adjusted_experiment_must_pass_both_yardsticks(self) -> None:
        beta_tag = {**TAG, "beta_adjusted": True}

        def beta_row(d: int, excess: float, beta_excess: float | None, **kw) -> dict:
            r = row(d, excess, **kw)
            r["beta_holds"] = {} if beta_excess is None else {WEEK: beta_excess}
            return r
        both = [r for d in days(18) for r in (beta_row(d, -2.0 - d % 3, -2.0 - d % 3, cap="mega"),
                                              beta_row(d, 1.0, 1.0))]
        result = pe.judge(config(beta_tag), both, today=date(2026, 12, 29), start=date(2026, 12, 1),
                          end=date(2026, 12, 18))
        exp = result["experiments"][0]
        self.assertEqual((exp["verdict"], exp["beta"]["sessions"]), ("passed", 18))
        self.assertIsNotNone(exp["beta"]["p_holm"])
        # over SPY it leans the lesson's way, beta-adjusted it does not: failed
        flips = [r for d in days(18) for r in (beta_row(d, -2.0 - d % 3, 2.0 + d % 3, cap="mega"),
                                               beta_row(d, 1.0, 1.0))]
        result = pe.judge(config(beta_tag), flips, today=date(2026, 12, 29), start=date(2026, 12, 1),
                          end=date(2026, 12, 18))
        self.assertEqual(result["experiments"][0]["verdict"], "failed")
        # unknown beta is left out (never beta 1): too few sessions beta-adjusted -> insufficient, not passed
        unknown = [r for d in days(18) for r in (beta_row(d, -2.0 - d % 3, -2.0 if d <= 5 else None, cap="mega"),
                                                 beta_row(d, 1.0, 1.0))]
        result = pe.judge(config(beta_tag), unknown, today=date(2026, 12, 29), start=date(2026, 12, 1),
                          end=date(2026, 12, 18))
        self.assertEqual((result["experiments"][0]["verdict"], result["experiments"][0]["beta"]["sessions"]),
                         ("insufficient_sample", 5))
        # an unflagged experiment is judged as before, with no beta block
        plain = pe.judge(config(TAG), flips, today=date(2026, 12, 29), start=date(2026, 12, 1), end=date(2026, 12, 18))
        self.assertEqual(plain["experiments"][0]["verdict"], "passed")
        self.assertNotIn("beta", plain["experiments"][0])
        self.assertIn("διόρθωση beta", pe.markdown(result))

    def test_beta_adjusted_must_be_a_boolean(self) -> None:
        with self.assertRaises(ValueError):
            pe._check_period(config({**TAG, "beta_adjusted": "yes"}))

    def test_too_few_sessions_is_insufficient_not_failed(self) -> None:
        rows = [r for d in days(10) for r in (row(d, -2.0 - d % 3, cap="mega"), row(d, 1.0))]
        result = pe.judge(config(TAG), rows, today=date(2026, 12, 29), start=date(2026, 12, 1), end=date(2026, 12, 18))
        self.assertEqual(result["experiments"][0]["verdict"], "insufficient_sample")

    def test_sessions_outside_the_window_do_not_count(self) -> None:
        rows = [r for d in days(18) for r in (row(d, -2.0 - d % 3, cap="mega"), row(d, 1.0))]
        result = pe.judge(config(TAG), rows, today=date(2026, 12, 29), start=date(2026, 12, 10), end=date(2026, 12, 18))
        self.assertEqual(result["experiments"][0]["sessions"], 9)

    def test_the_ledger_is_read_only_and_missing_tables_give_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "paper_learning.db"
            self.assertEqual(pe.load_rows(db, {WEEK}), [])  # no file: nothing created
            self.assertFalse(db.exists())
            sqlite3.connect(db).close()
            self.assertEqual(pe.load_rows(db, {WEEK}), [])
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE paper_trade_ledger (record_id TEXT, session_date TEXT, kind TEXT,"
                             " complete INTEGER, record_json TEXT, recorded_at TEXT)")
                conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT, holding_class TEXT, rule TEXT,"
                             " excess_pct REAL)")
                conn.execute("INSERT INTO paper_trade_ledger VALUES ('r1','2026-12-01','trade',1,?, 't')",
                             (json.dumps({**CELL, "categories": {"market_cap": "mega"}}),))
                conn.execute("INSERT INTO paper_holding_shadows VALUES ('r1','week','fixed',-1.5)")
                conn.execute("INSERT INTO paper_holding_shadows VALUES ('r1','day','fixed',9.0)")
            conn.close()
            rows = pe.load_rows(db, {WEEK})
            self.assertEqual([(r["kind"], r["holds"]) for r in rows], [("trade", {WEEK: -1.5})])
            rows = pe.load_rows(db, {WEEK, ("day", "fixed")})
            self.assertEqual(rows[0]["holds"], {WEEK: -1.5, ("day", "fixed"): 9.0})
            self.assertEqual(rows[0]["beta_holds"], {})  # a table stored before the beta measure

    def test_the_ledger_beta_column_is_read_and_unknown_beta_stays_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "paper_learning.db"
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE paper_trade_ledger (record_id TEXT, session_date TEXT, kind TEXT,"
                             " complete INTEGER, record_json TEXT, recorded_at TEXT)")
                conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT, holding_class TEXT, rule TEXT,"
                             " excess_pct REAL, beta REAL, beta_excess_pct REAL)")
                for rid in ("r1", "r2"):
                    conn.execute("INSERT INTO paper_trade_ledger VALUES (?,'2026-12-01','shadow_candidate',1,?, 't')",
                                 (rid, json.dumps(CELL)))
                conn.execute("INSERT INTO paper_holding_shadows VALUES ('r1','week','fixed',-1.5,0.8,-0.7)")
                conn.execute("INSERT INTO paper_holding_shadows VALUES ('r2','week','fixed',2.0,NULL,NULL)")
            conn.close()
            rows = {r["record_id"]: r for r in pe.load_rows(db, {WEEK})}
            self.assertEqual(rows["r1"]["beta_holds"], {WEEK: -0.7})
            self.assertEqual(rows["r2"]["beta_holds"], {})

    def test_jarvis_runs_it_and_raises_only_a_judged_period(self) -> None:
        import jarvis_checks

        self.assertEqual(jarvis_checks.PRODUCERS["period_experiments"], ["period_experiments.py"])
        check = next(c for c in jarvis_checks.load_registry(ROOT / "jarvis_checks.json")
                     if c["id"] == "period_experiments_p1")
        self.assertTrue(check["report_only"])  # proposals come per experiment (jarvis_decisions)
        self.assertEqual(check["output"], "output/paper_learning/period_experiments_latest.json")

    def test_cli_writes_the_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "period_experiments.json").write_text(json.dumps(config(TAG)), encoding="utf-8")
            self.assertEqual(pe.main(["--root", str(root), "--today", "2026-11-20"]), 0)
            out = json.loads((root / "output" / "paper_learning" / "period_experiments_latest.json"
                              ).read_text(encoding="utf-8"))
            self.assertEqual(out["verdict"], "collecting")
            self.assertTrue((root / "output" / "paper_learning" / "period_experiments_latest.md").exists())
            self.assertEqual(pe.main(["--root", str(root), "--baseline"]), 0)
            base = json.loads((root / "output" / "paper_learning" / "period_experiments_baseline.json"
                               ).read_text(encoding="utf-8"))
            self.assertEqual(base["verdict"], "baseline")


    # ----- next periods (owner 2026-12-10, RULES_REVIEW section 25) -----

    ENTRY = {"id": "C", "title": "c", "lesson_ids": [], "kind": "entry_vs_open", "lean": "worse"}

    def entry_db(self, folder: str, records: list[dict], shadows: dict[str, tuple]) -> Path:
        db = Path(folder) / "paper_learning.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE paper_trade_ledger (record_id TEXT, session_date TEXT, kind TEXT, record_json TEXT)")
        conn.execute("CREATE TABLE paper_holding_shadows (record_id TEXT, holding_class TEXT, rule TEXT, result_pct REAL,"
                     " spy_pct REAL, excess_pct REAL)")
        for r in records:
            conn.execute("INSERT INTO paper_trade_ledger VALUES (?,?,?,?)", (r["id"], "2026-12-21", r["kind"], json.dumps(
                {"ticker": r["id"], **CELL, "direction": r.get("direction", "long"), "entry_price": r.get("fill"),
                 "order_status": r.get("status", "waiting_confirmation" if r["kind"] != "trade" else None),
                 "miltos_confirmation": r.get("miltos", {"entry_mode": r.get("mode")})})))
        for record_id, values in shadows.items():
            conn.execute("INSERT INTO paper_holding_shadows VALUES (?,'week','fixed',?,?,?)", (record_id, *values))
        conn.commit()
        conn.close()
        return db

    def entry_rows(self, records: list[dict], shadows: dict[str, tuple], open_price: float | None = 100.0) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            rows = pe.load_entry_rows(self.entry_db(tmp, records, shadows), WEEK, lambda ticker, day: open_price and (open_price, open_price - 3, open_price + 3))
        return {r["record_id"]: r for r in rows}

    def test_entry_vs_open_takes_no_cell(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            path.write_text(json.dumps(config(self.ENTRY)), encoding="utf-8")
            self.assertEqual(len(pe.load_config(path)["experiments"]), 1)
            path.write_text(json.dumps(config({**self.ENTRY, **CELL})), encoding="utf-8")
            with self.assertRaises(ValueError):
                pe.load_config(path)

    def test_miltos_is_judged_from_his_fill_to_the_same_exit(self) -> None:
        rows = self.entry_rows([{"id": "L", "kind": "trade", "fill": 102.0}, {"id": "N", "kind": "approved_not_entered"},
                                {"id": "S", "kind": "trade", "direction": "short", "fill": 98.0},
                                {"id": "C", "kind": "shadow_candidate"},
                                {"id": "O", "kind": "trade", "fill": 102.0, "mode": "open"}],
                               {"L": (4.0, 1.0, 3.0), "N": (-1.0, 1.0, -2.0), "S": (4.0, -1.0, 3.0), "C": (1.0, 1.0, 0.0),
                                "O": (4.0, 1.0, 3.0)})
        self.assertEqual(set(rows), {"L", "N", "S"})  # an entry at the open was not Miltos's decision
        self.assertEqual(rows["L"]["open_excess"], 3.0)
        self.assertAlmostEqual(rows["L"]["miltos_excess"], (104 / 102 - 1) * 100 - 1, places=6)
        self.assertAlmostEqual(rows["L"]["delay_pct"], 2.0, places=6)
        self.assertAlmostEqual(rows["S"]["miltos_excess"], (1 - 96 / 98) * 100 - 1, places=6)
        self.assertAlmostEqual(rows["S"]["delay_pct"], 2.0, places=6)  # a short filled lower is worse
        self.assertEqual((rows["N"]["open_excess"], rows["N"]["miltos_excess"], rows["N"]["delay_pct"]), (-2.0, 0.0, None))

    def test_an_approval_that_never_reached_miltos_is_not_his_zero(self) -> None:
        """Code review 2026-12-14 (D1): 2124 approvals had no opening at all, yet each counted as Miltos staying out."""
        judged = {"entry_mode": None, "judged_by_miltos": True, "confirmed": False}
        records = [
            {"id": "WAITING", "miltos": judged}, {"id": "OLD_WAITING", "miltos": None},  # before 2026-12-11: no record
            {"id": "UNFILLED", "status": "canceled", "miltos": {**judged, "confirmed": True}},
            {"id": "NO_OPENING", "status": None, "miltos": None},
            {"id": "REFUSED", "status": "submit_failed", "miltos": {**judged, "confirmed": True}},
            {"id": "REFUSED_BEFORE_HIM", "status": "submit_failed", "miltos": None},
            {"id": "NOT_HIS", "miltos": {**judged, "judged_by_miltos": False}}]
        rows = self.entry_rows([{"kind": "approved_not_entered", **r} for r in records],
                               {r["id"]: (4.0, 1.0, 3.0) for r in records})
        self.assertEqual(set(rows), {"WAITING", "OLD_WAITING", "UNFILLED"})

    def test_an_unknown_fill_or_open_is_left_out(self) -> None:
        known = {"L": (4.0, 1.0, 3.0)}
        self.assertEqual(self.entry_rows([{"id": "L", "kind": "trade"}], known), {})
        self.assertEqual(self.entry_rows([{"id": "L", "kind": "trade", "fill": 102.0}], known, open_price=None), {})
        self.assertEqual(self.entry_rows([{"id": "L", "kind": "trade", "fill": 102.0}], {}), {})
        self.assertEqual(pe.load_entry_rows(Path("none.db"), WEEK, lambda t, d: (1.0, 1.0, 1.0)), [])

    def test_a_fill_on_another_price_basis_is_left_out(self) -> None:
        # SNDK 2026-10-19: filled at 1406.41, the store (adjusted for a later split) opens at 169.88
        known = {"L": (4.0, 1.0, 3.0)}
        self.assertEqual(self.entry_rows([{"id": "L", "kind": "trade", "fill": 800.0}], known), {})
        self.assertEqual(set(self.entry_rows([{"id": "L", "kind": "trade", "fill": 104.0}], known)), {"L"})  # 1% past the high

    def test_entry_vs_open_is_judged_per_session(self) -> None:
        entry = [{"session_date": f"2026-12-{d:02d}", **CELL, "open_excess": 1.0 + d % 2 / 10, "miltos_excess": 0.0,
                  "delay_pct": 2.0 if d % 2 else None} for d in days(16)]
        result = pe.judge(config(self.ENTRY), [], today=date(2026, 12, 30), start=date(2026, 12, 1),
                          end=date(2026, 12, 18), entry_rows=entry)["experiments"][0]
        self.assertEqual((result["verdict"], result["sessions"], result["side"]["delay_trades"]), ("passed", 16, 8))
        self.assertAlmostEqual(result["mean_daily_difference_pct"], -1.05)
        self.assertEqual(result["side"]["by_cell"][0]["candidates"], 16)

    def test_p2_compares_miltos_with_the_open(self) -> None:
        p2 = pe.period_configs(pe.load_config(ROOT / "period_experiments.json"))[1]
        exp = {e["id"]: e for e in p2["experiments"]}["P2-C"]  # owner 2026-12-10 and 2026-12-14
        self.assertEqual((exp["kind"], exp["lean"], exp["lesson_ids"]), ("entry_vs_open", "worse", []))

    P1_FROZEN = {"id": "P1", "start": "2026-11-23", "end": "2026-12-18", "judge_date": "2026-12-29"}

    def test_p1_block_unchanged_and_p2_registered(self) -> None:
        cfg = pe.load_config(ROOT / "period_experiments.json")
        self.assertEqual(cfg["period"], self.P1_FROZEN)
        self.assertEqual([e["id"] for e in cfg["experiments"]], ["E1a", "E1b", "E2", "E3", "E4", "E5"])
        p1, p2 = pe.period_configs(cfg)
        self.assertEqual(p1["experiments"], cfg["experiments"])
        self.assertEqual(p2["period"], {"id": "P2", "start": "2026-12-21", "end": "2027-01-22",
                                        "judge_date": "2027-02-02"})
        self.assertEqual((p2["min_sessions"], p2["alpha"], p2["correction"]), (15, 0.05, "holm"))
        self.assertEqual(pe.measure(p2["yardstick"]), WEEK)
        exps = {e["id"]: e for e in p2["experiments"]}
        # other experiments may join P2 before it starts (owner's yes each time): check the ones named here
        self.assertLessEqual({"P2-A1", "P2-A2", "P2-B", "P2-R1", "P2-R2", "P2-CB1", "P2-CB2"}, set(exps))
        # owner 2026-12-10 (RULES_REVIEW section 28): controlled_breakout long tags, judged beta-adjusted too
        for exp_id, tag, value, lean in (("P2-CB1", "vol_126d", "50pct_plus", "worse"),
                                         ("P2-CB2", "giannis_v2", "60_plus", "better")):
            e = exps[exp_id]
            self.assertEqual((e["agent"], e["playbook"], e["direction"], e["kind"], e["tag"], e["value"], e["lean"],
                              e["beta_adjusted"]),
                             ("yankos", "controlled_breakout_swing", "long", "tag_in_cell", tag, value, lean, True))
        self.assertEqual((exps["P2-A1"]["short"], exps["P2-A1"]["long"], exps["P2-A1"]["lean"]),
                         ({"holding_class": "day", "rule": "fixed"}, {"holding_class": "week", "rule": "atr_bracket"},
                          "worse"))
        self.assertEqual((exps["P2-B"]["direction"], exps["P2-B"]["tag"], exps["P2-B"]["value"]),
                         ("short", "volatility", "very_high"))
        # owner 2026-12-12 (RULES_REVIEW section 25): the momentum tests are judged beta-adjusted too
        self.assertEqual({exps[i].get("beta_adjusted") for i in ("P2-A1", "P2-A2", "P2-B")}, {True})
        self.assertLessEqual({WEEK, ("day", "fixed"), ("week", "atr_bracket")}, pe.measures(p2))

    def test_p2_holds_gap_fade_short_without_the_direction_flip(self) -> None:
        """Owner 2026-12-11 (RULES_REVIEW section 32, docs/GAP_FADE_REVIEW_2026-12.md): gap_fade short, today's exit on
        the nightly board's opposite candidate (week/thesis) against holding the week (week/fixed), beta-adjusted too;
        no lesson, measured only here."""
        p2 = pe.period_configs(pe.load_config(ROOT / "period_experiments.json"))[1]
        exp = {e["id"]: e for e in p2["experiments"]}["P2-GF1"]
        self.assertEqual((exp["kind"], exp["agent"], exp["playbook"], exp["direction"], exp["lean"], exp["beta_adjusted"]),
                         ("hold_in_cell", "yankos", "gap_fade", "short", "worse", True))
        self.assertEqual((exp["short"], exp["long"]),
                         ({"holding_class": "week", "rule": "thesis"}, {"holding_class": "week", "rule": "fixed"}))
        self.assertEqual(exp["lesson_ids"], [])
        self.assertIn(("week", "thesis"), pe.measures(p2))
        self.assertNotIn("judge_date", exp)  # a week hold matures before P2's judge date

    def test_p2_holds_rsi2_same_day_against_the_sma5_exit(self) -> None:
        """Owner 2026-12-10 (RULES_REVIEW section 30): rsi2_mean_reversion same day vs the Connors exit, both sides."""
        p2 = pe.period_configs(pe.load_config(ROOT / "period_experiments.json"))[1]
        exps = {e["id"]: e for e in p2["experiments"]}
        for exp_id, direction, lesson in (("P2-R1", "long", "lesson_d4fdeb057186fe40f6a9020a"),
                                          ("P2-R2", "short", "lesson_3b50dc75d402e1d8f6391d5f")):
            exp = exps[exp_id]
            self.assertEqual((exp["kind"], exp["agent"], exp["playbook"], exp["direction"], exp["lean"]),
                             ("hold_in_cell", "yankos", "rsi2_mean_reversion", direction, "worse"))
            self.assertEqual((exp["short"], exp["long"]),
                             ({"holding_class": "day", "rule": "fixed"}, {"holding_class": "week", "rule": "sma5"}))
            self.assertEqual(exp["lesson_ids"], [lesson])
        self.assertIn(("week", "sma5"), pe.measures(p2))

    def test_next_periods_refused_when_ids_repeat_or_windows_overlap(self) -> None:
        nxt = {**config({**TAG, "id": "N", "lesson_ids": ["n1"]}), "period": {"id": "P2", "start": "2026-12-21", "end": "2027-01-22",
                                                        "judge_date": "2027-02-02"}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            for bad in ({**config(TAG), "next_periods": [{**nxt, "experiments": [TAG]}]},  # id T in both
                        {**config(TAG), "next_periods": [{**nxt, "period": {**nxt["period"], "start": "2026-12-18"}}]},
                        {**config(TAG), "next_periods": [{**nxt, "period": {**nxt["period"], "id": "P"}}]}):
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError):
                    pe.load_config(path)
            path.write_text(json.dumps({**config(TAG), "next_periods": [nxt]}), encoding="utf-8")
            self.assertEqual(len(pe.period_configs(pe.load_config(path))), 2)

    def test_next_period_judged_on_its_own_window_with_its_own_holm(self) -> None:
        nxt = {**config({**TAG, "id": "N", "lesson_ids": ["n1"]}), "period": {"id": "P2", "start": "2026-12-21", "end": "2027-01-22",
                                                        "judge_date": "2027-02-02"}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "period_experiments.json").write_text(
                json.dumps({**config(TAG, BOOK), "next_periods": [nxt]}), encoding="utf-8")
            self.assertEqual(pe.main(["--root", str(root), "--today", "2026-12-10"]), 0)
            out = root / "output" / "paper_learning"
            first = json.loads((out / "period_experiments_latest.json").read_text(encoding="utf-8"))
            second = json.loads((out / "period_experiments_P2_latest.json").read_text(encoding="utf-8"))
            self.assertEqual((first["period"]["id"], len(first["experiments"])), ("P", 2))
            self.assertEqual((second["verdict"], [e["verdict"] for e in second["experiments"]]),
                             ("not_started", ["not_started"]))
            self.assertTrue((out / "period_experiments_P2_latest.md").exists())
        # judged inside its own window only: sessions of the first period do not count, m = its own experiments
        rows = [r for d in days(18) for r in (row(d, -2.0 - d % 3, cap="mega"), row(d, 1.0))]
        later = [{**r, "session_date": "2027-01-%02d" % int(r["session_date"][-2:])} for r in rows]
        result = pe.judge(nxt, rows + later, today=date(2027, 2, 2), start=date(2026, 12, 21), end=date(2027, 1, 22))
        self.assertEqual(result["experiments"][0]["sessions"], 18)
        self.assertEqual(result["experiments"][0]["verdict"], "passed")
        alone = pe.judge(config(TAG), later, today=date(2027, 2, 2), start=date(2026, 12, 21), end=date(2027, 1, 22))
        self.assertEqual(result["experiments"][0]["p_holm"], alone["experiments"][0]["p_holm"])

    def test_the_first_period_result_is_the_same_with_or_without_next_periods(self) -> None:
        cfg = pe.load_config(ROOT / "period_experiments.json")
        plain = {k: v for k, v in cfg.items() if k != "next_periods"}
        rows = [r for d in days(18) for r in (row(d, -2.0 - d % 3, cap="mega"), row(d, 1.0))]
        kwargs = {"today": date(2026, 12, 29), "start": date(2026, 11, 23), "end": date(2026, 12, 18)}
        strip = lambda res: [{k: v for k, v in e.items()} for e in res["experiments"]]  # noqa: E731
        self.assertEqual(strip(pe.judge(pe.period_configs(cfg)[0], rows, **kwargs)), strip(pe.judge(plain, rows, **kwargs)))

    def test_jarvis_leaves_next_period_lessons_to_their_test(self) -> None:
        import jarvis_decisions

        ids = jarvis_decisions.period_lesson_ids(ROOT)
        self.assertIn("lesson_f4019a11aca913eba87adc8a", ids)  # P1 E4
        self.assertIn("lesson_630e77a651a544ef05821ac7", ids)  # P2-A1
        self.assertIn("lesson_1e84312a1484981eba3a9df0", ids)  # P2-B

    def test_jarvis_reminds_to_pause_momentum_long_after_p1(self) -> None:
        import jarvis_checks

        check = next(c for c in jarvis_checks.load_registry(ROOT / "jarvis_checks.json")
                     if c["id"] == "momentum_long_pause")
        self.assertEqual(check["due"], {"kind": "after_date", "date": "2026-12-19"})
        self.assertFalse(jarvis_checks.is_due(check, today=date(2026, 12, 18), is_saturday_nightly=False, sessions_since=lambda _d: 0))
        self.assertTrue(jarvis_checks.is_due(check, today=date(2026, 12, 19), is_saturday_nightly=False, sessions_since=lambda _d: 0))


    def test_a_lesson_in_two_periods_must_say_which_experiment_it_repeats(self) -> None:
        # code review 2026-12-10: E1b's lesson is measured again in P2-A2; only a declared repeat is allowed
        nxt = {**config({**BOOK, "id": "N", "lesson_ids": ["l1"]}),
               "period": {"id": "P2", "start": "2026-12-21", "end": "2027-01-22", "judge_date": "2027-02-02"}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            for repeats in (None, "B", "N"):  # undeclared, an experiment without the lesson, itself
                exp = {**nxt["experiments"][0], **({"repeats": repeats} if repeats else {})}
                path.write_text(json.dumps({**config(TAG, BOOK), "next_periods": [{**nxt, "experiments": [exp]}]}),
                                encoding="utf-8")
                with self.assertRaises(ValueError, msg=repeats):
                    pe.load_config(path)
            exp = {**nxt["experiments"][0], "repeats": "T"}
            path.write_text(json.dumps({**config(TAG, BOOK), "next_periods": [{**nxt, "experiments": [exp]}]}),
                            encoding="utf-8")
            self.assertEqual(len(pe.period_configs(pe.load_config(path))), 2)
        real = {e["id"]: e for b in pe.period_configs(pe.load_config(ROOT / "period_experiments.json"))
                for e in b["experiments"]}
        self.assertEqual(real["P2-A2"]["repeats"], "E1b")

    def test_jarvis_reminds_to_merge_the_rsi2_short_sma5_exit_after_p1_until_it_is_in_the_config(self) -> None:
        """Owner 2026-12-10 (RULES_REVIEW section 30): the branch claude/rsi2-short-sma5-exit goes to main after P1."""
        import jarvis_checks

        check = next(c for c in jarvis_checks.load_registry(ROOT / "jarvis_checks.json")
                     if c["id"] == "rsi2_short_sma5_exit")
        self.assertFalse(jarvis_checks.is_due(check, today=date(2026, 12, 18), is_saturday_nightly=False,
                                              sessions_since=lambda _d: 0))
        self.assertTrue(jarvis_checks.is_due(check, today=date(2026, 12, 19), is_saturday_nightly=False,
                                             sessions_since=lambda _d: 0))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(jarvis_checks.is_done(check, root=root))
            (root / "scanner_config.json").write_text(json.dumps(
                {"paper_session": {"mean_reversion_exit": ["rsi2_mean_reversion:short"]}}), encoding="utf-8")
            self.assertTrue(jarvis_checks.is_done(check, root=root))

    def test_the_pause_reminder_ends_once_the_pause_is_in_the_config(self) -> None:
        # code review 2026-12-10: an after_date reminder stayed due after its work was merged
        import jarvis_checks

        check = next(c for c in jarvis_checks.load_registry(ROOT / "jarvis_checks.json")
                     if c["id"] == "momentum_long_pause")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(jarvis_checks.is_done(check, root=root))  # no config: unknown, still reminds
            (root / "scanner_config.json").write_text(json.dumps(
                {"paper_session": {"shadow_only_strategies": ["gap_fade:long"]}}), encoding="utf-8")
            self.assertFalse(jarvis_checks.is_done(check, root=root))
            (root / "scanner_config.json").write_text(json.dumps(
                {"paper_session": {"shadow_only_strategies": ["gap_fade:long", "momentum_12_1:long"]}}),
                encoding="utf-8")
            self.assertTrue(jarvis_checks.is_done(check, root=root))

if __name__ == "__main__":
    unittest.main()
