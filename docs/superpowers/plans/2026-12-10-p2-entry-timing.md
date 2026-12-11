# P2-C: entry at the open vs Miltos — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pre-register and judge P2-C. Within period P2, every candidate of a live strategy that reached Miltos is compared two ways: entering at the open against what Miltos actually did.

**Architecture:** A fourth experiment kind, `entry_vs_open`, in `period_experiments.py`.
- It has its own read-only row loader, which joins:
  - the ledger records of kind `trade` and `approved_not_entered`, except the openings with `entry_mode == "open"`
    (owner 2026-12-11, RULES_REVIEW section 33: from 2026-12-21 the swing longs enter at the session's first cycle
    without Miltos, so they are not his decision; a record without `entry_mode` is an older Miltos entry). In the
    ledger (main e74b399) they carry `miltos_confirmation.entry_mode == "open"` and `judged_by_miltos` False
  - the P2 yardstick shadow (`week/fixed`)
  - the open price of the entry day
- `judge` receives those rows beside the existing ones.
- The existing daily-difference t-test and the P2 Holm family are reused unchanged. The family grows to 4 tests.
- The side measures are reported but do not judge.

**Tech Stack:** Python 3.12, sqlite3 (read-only URI), `price_history_store` via `holding_shadow.store_frames` (imported, not modified), unittest.

**Spec:** `docs/superpowers/specs/2026-12-10-p2-entry-timing-design.md`

## Global Constraints

- **Where to work:** in a worktree whose branch starts from `origin/main` at 47d18fe or later. That commit changed `period_experiments.py` and `period_experiments.json` (`repeats`, P2 verdicts). The momentum-12-1 worktree is behind it, so do not implement there.
- **Commits and merging:** commit on that branch. Merge to `main` only with the parent session or the owner. It must be on `main` before 2026-12-21.
- **Files not to modify:**
  - `holding_shadow.py`
  - `paper_learning.py`
  - `trader_advice.py`
  - `sokratis_suggestions.py`
  - any Alpaca file
  - any file in `release_manifest.json`
- **P1 stays byte-identical.** `test_p1_block_unchanged_and_p2_registered` keeps its P1 assertions.
- **Unknown stays unknown:**
  - A trade without `entry_price`, without an open price or without a matured yardstick shadow is left out. It is never counted as 0.
  - An `approved_not_entered` candidate counts as 0 on the Miltos leg (no position), but only when its shadow is known.
- **Read-only:** the ledger is opened with `mode=ro`.
- **Coordination (2026-12-10):** the controlled_breakout session is also adding two `tag_in_cell` experiments to P2 (`P2-CB1`, `P2-CB2`), plus an optional per-experiment flag, `"beta_adjusted": true`.
  - The id `P2-C` stays as it is.
  - P2's Holm family is now 6 tests (A1, A2, B, C, CB1, CB2), not 4. Change the note to say "six".
  - P2-C does not set that flag: its beta measure is a side measure (`entry_side`). Read `period_experiments.py` and `.json` fresh before each edit.
- **Lean:** `"worse"`. The lesson's group ("inside") is Miltos and the rest is the open, so `inside − rest < 0` means Miltos costs.

## Review Focus

- **No beta columns yet.** The live DB may not have `beta`/`beta_excess_pct` until the next holding_shadow pass migrates it. The loader must still work, with the beta side measure left unknown.
- **No price file.** A trade whose ticker has no price file is left out, with no crash.
- **Short trades.** The sign handling for a short (fill against open, exit/fill) is tested with numbers.
- **Sessions with no trades.** A session with only `approved_not_entered` candidates still gives a daily difference: the open's mean minus 0.
- **Lazy loading.** The CLI must not load price frames when no period has an `entry_vs_open` experiment. The existing tests use P1-only roots.

---

### Task 1: the `entry_vs_open` kind (loader, groups, side measures)

**Files:**
- Modify: `period_experiments.py`
- Test: `tests/test_period_experiments.py`

**Interfaces (produces):**
- **Kind:** `KINDS` gains `"entry_vs_open"`. `_check_period` refuses an `entry_vs_open` experiment that sets `agent`, `playbook` or `direction`.
- **Prices:** `Opens = Callable[[str, date], float | None]` gives a ticker's open on a session.
- **Loader:** `load_entry_rows(db: Path, yardstick: tuple[str, str], opens: Opens) -> list[dict]`.
  - Each row carries `record_id, session_date, kind, agent, playbook, direction, open_excess, miltos_excess, open_beta_excess, miltos_beta_excess, delay_pct`. Whatever is not known is `None`.
  - `delay_pct` is set for trades only: `sign·(fill/open − 1)·100`. A positive value means the fill was worse than the open.
- **Miltos leg:**
  - For a trade, the return from the fill to the shadow's exit is `r_m = sign·((open/fill)·(1 + sign·r/100) − 1)·100`, where `r` is the shadow's `result_pct`.
  - Its excess is `r_m − spy` for a long and `r_m + spy` for a short. The beta version uses `beta·spy` in place of `spy`.
  - For an `approved_not_entered` candidate, both Miltos fields are 0.0.
- **Groups:** `groups(rows, exp, yardstick)` for `entry_vs_open` returns `(miltos, open)`. Both contain the same rows (known `open_excess` and `miltos_excess`), each with `excess_pct` set to its own leg.
- **Side measures:** `entry_side(rows) -> dict` with these keys:
  - `beta_mean_daily_difference_pct`: the same daily test on the beta fields, or None when no row has a beta.
  - `delay_trades`, `delay_mean_pct`, `delay_median_pct`.
  - `by_cell`: a list of `{agent, playbook, direction, candidates, open_mean_pct, miltos_mean_pct}`.
- **Judge:** `judge(config, rows, *, today, start, end, baseline=False, entry_rows=None)`. An `entry_vs_open` experiment uses `entry_rows` limited to the window, and its result item gains `"side": entry_side(window_rows)`.

- [ ] **Step 1: Write the failing tests**
  - `test_entry_vs_open_needs_no_cell`:
    - `ENTRY = {"id": "C", "title": "c", "lesson_ids": [], "kind": "entry_vs_open", "lean": "worse"}` loads.
    - The same experiment with `**CELL` added raises `ValueError`.
  - `test_entry_rows_trade_and_not_entered`:
    - Setup: a temporary DB with three records on 2026-12-21. `opens` returns 100.
      - a long `trade` with `entry_price` 102; its week/fixed shadow has `result_pct` 4.0, `spy_pct` 1.0, `excess_pct` 3.0
      - an `approved_not_entered` whose shadow has `excess_pct` −2.0
      - a `shadow_candidate`
    - Expected: 2 rows.
      - The trade has `open_excess` 3.0 and `delay_pct` ≈ 2.0.
      - The trade's `miltos_excess` ≈ (100/102·1.04 − 1)·100 − 1 = 0.961 (places 3).
      - The `approved_not_entered` row has `miltos_excess` 0.0.
      - The beta fields are None, because the table has no beta column.
  - `test_entry_rows_short_sign`:
    - Setup: a short trade, open 100, fill 98, shadow `result_pct` 4.0 (exit 96), `spy_pct` −1.0.
    - Expected: `miltos_excess` ≈ (1 − 96/98)·100 + (−1.0) = 1.041.
    - Expected: `delay_pct` ≈ 2.0, because a short filled 2% lower is worse.
  - `test_entry_rows_unknown_fill_is_left_out`:
    - A trade without `entry_price` gives no row.
    - A trade for which `opens` returns None gives no row.
    - With no DB file, nothing is created.
  - `test_entry_vs_open_judged_per_session`:
    - Setup: 16 sessions from 2026-12-21. In each, open is 1.0 and Miltos 0.0.
    - Call: `judge` with today 2027-02-03, window 2026-12-21..2027-01-22, `entry_rows=rows`.
    - Expected: `passed`, `mean_daily_difference_pct` −1.0, and `side["delay_trades"]` equal to the number of trade rows.
  - `test_p1_block_unchanged_and_p2_registered` (updated):
    - `set(exps) == {"P2-A1", "P2-A2", "P2-B", "P2-C"}`.
    - `(exps["P2-C"]["kind"], exps["P2-C"]["lean"]) == ("entry_vs_open", "worse")`.
    - The P1 assertions stay as they are.
- [ ] **Step 2: Run the tests and confirm they fail.**
  - Run: `.venv-next\Scripts\python.exe -m unittest tests.test_period_experiments`
  - Expected: the new tests fail on the unknown kind or the missing function.
- [ ] **Step 3: Implement.**
  - `load_entry_rows` selects `l.record_id, l.session_date, l.kind, l.record_json` and the shadow's `result_pct, spy_pct, excess_pct`.
    - It adds `beta, beta_excess_pct` when `PRAGMA table_info(paper_holding_shadows)` lists them.
    - It joins on the yardstick, keeps `l.kind IN ('trade', 'approved_not_entered')`, and returns `[]` on `sqlite3.OperationalError`.
  - `main()` creates `opens` lazily from `holding_shadow.store_frames(root / "data" / "price_history")`, taking the `Open` on the session date. It calls `load_entry_rows` only when some block has an `entry_vs_open` experiment.
  - `markdown()` adds one line under each `entry_vs_open` experiment with:
    - the beta difference
    - the delay: mean, median, n
    - the by-cell table, sorted by candidates
- [ ] **Step 4: Run the tests and confirm they pass.** Use the same command. Expected: the whole module passes.

### Task 2: register P2-C

**Files:**
- Modify: `period_experiments.json`, in `next_periods[0].experiments`. In the P2 block's note, "Holm over P2's three tests only" becomes "four".

- [ ] **Step 1: Add the experiment.**
  ```json
  {"id": "P2-C", "title": "Είσοδος στο άνοιγμα ή επιβεβαίωση Miltos (όλες οι ζωντανές στρατηγικές)",
   "note": "owner 2026-12-10 (docs/GAP_CONTINUATION_REVIEW_2026-12.md §5Β): every trade/approved_not_entered candidate; open = the week/fixed shadow, Miltos = the same window from the fill (0 if not entered). In sample, gap_continuation short: entries a median 3.15% after the open; intraday lab 09:30 +1.34 vs <= 0 after 12:00. Side measures (beta, delay, per cell) do not judge.",
   "lesson_ids": [], "kind": "entry_vs_open", "lean": "worse"}
  ```
- [ ] **Step 2: Run the module, then the CLI.**
  - Run the test module, then `python period_experiments.py --today 2026-12-10`.
  - Expected: `PERIOD P2 not_started ... P2-C=not_started`.

### Task 3: the shadow lesson, the full suite and the invariants

**Files:**
- Create: `docs/decisions/entry_timing_lessons_2026-12-10.json`, with the same schema as `momentum_lessons_2026-12-10.json`. It has one item:
  - `target_agent`: `"miltos"`
  - `criterion_id`: `"entry_review:miltos:all:confirmation_vs_open"`
  - `proposed_change`: the 15-minute confirmation costs against entering at the open
  - evidence: `median_open_to_entry_pct` 3.15 (gap_continuation short) and `period_test` `"P2-C"`

- [ ] **Step 1: Write the JSON and record the lesson.** Record it with `paper_learning.record_lessons`, as the momentum lessons were recorded, but only once the nightly run (`daily_pipeline`) is not running. Then put the returned `lesson_id` in P2-C's `lesson_ids`.
- [ ] **Step 2: Run the full suite.** Run `-m unittest discover -s tests -p "test_*.py"`. Expected: OK.
- [ ] **Step 3: Run the invariants check.** Run the `invariants` skill on the diff. Expected: no STOP.
- [ ] **Step 4: Commit on the branch.** Use a message naming the owner's decision of 2026-12-10, and state that no file in the release manifest changed.
