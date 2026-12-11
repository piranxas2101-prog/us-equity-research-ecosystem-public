# Swing long entry at the open + setup_gone shadow — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** From 2026-12-21, approved swing longs submit at the session's first cycle without waiting for Miltos. Alongside, a read-only lab measures a `setup_gone` week exit that ignores "extended" rejects.

**Architecture:** Task 1 adds a config switch plus a bypass in `alpaca_paper_trader.run`, on the pause branch (release-manifest files). Task 2 adds a new read-only lab, `setup_gone_shadow.py`, run by Jarvis as a producer; it goes to main. Task 3 covers docs and the P2-C note.

**Tech Stack:** Python 3.12 (`.venv-next`), unittest, pandas/numpy, existing `thesis_exit.replay`, `price_history_store`, `shadow_verdict_lock`.

**Spec:** `docs/superpowers/specs/2026-12-11-swing-long-entry-at-open-design.md`

## Global Constraints

- Task 1 only in a separate worktree of the branch ( `claude/momentum-long-pause-p2`). Commit and push that branch only; never to main before 2026-12-19.
- Tasks 2-3 in the shared worktree: no commit (the starting session commits). Do not touch `holding_shadow.py`, `paper_learning.py`, `trader_advice.py`, `sokratis_suggestions.py`, `thesis_exit.py`.
- No Alpaca call in any test (patch `entry_confirmation` and `submit_paper_order`).
- Unknown stays unknown: no extended flag from unknown fields, no beta 1 for unknown beta.
- Extension thresholds: `technical_timing == "already_extended"`, `price_position_20d_pct > 92`, `rsi_14 > 72`.
- Pass test: >= 30 cases, >= 10 sessions, mean diff >= 0.5, Wilson lower bound > 0.5, on both excess and beta-adjusted. Judged entries from 2026-12-14.

## Review Focus

- `swing_long_entry` missing, misspelled or config unreadable → Miltos (test in Task 1).
- A short of a swing playbook → still waits for Miltos (test in Task 1).
- Board row with all three extension fields missing → not extended, live rule applies (test in Task 2).
- A case with unknown beta → counted in excess, left out of the beta yardstick (test in Task 2).
- A final verdict reached once stays locked when later data changes (test in Task 2 via `shadow_verdict_lock`).

---

### Task 1: Entry at the open (pause branch)

**Files:**
- Modify: `alpaca_paper_trader.py` (loop at the `entry_confirmation` call, ~line 803)
- Modify: `scanner_config.json` (`paper_session.swing_long_entry: "open"`)
- Test: `tests/test_swing_long_entry_at_open.py`

**Interfaces:**
- Produces: `swing_long_entry_mode(config: Path = CONFIG) -> str` (`"open"` | `"miltos"`); `enters_at_open(row: dict, mode: str, swing: set[str]) -> bool`; opening field `entry_mode`.

- [ ] Step 1: tests:
  - `test_mode_reads_open_only_for_exact_value`: `"open"`→open; `"Open"`, `"x"`, missing key and missing file → `"miltos"`.
  - `test_enters_at_open_only_for_swing_long`: long + swing + open → True; short → False; long with playbook `momentum_12_1` → False; mode miltos → False.
  - `test_run_submits_swing_long_without_confirmation`: patch `entry_confirmation` (assert not called) and `submit_paper_order`; the opening has `entry_mode == "open"` and `entry_status == "entry_at_open"`, and is submitted.
  - `test_run_keeps_miltos_for_swing_short`: the opening is `waiting_confirmation` and `entry_mode == "miltos"`.
  - `test_branch_config_is_open`: the real `scanner_config.json` gives `"open"`.
- [ ] Step 2: run `.\.venv-next\Scripts\python.exe -m unittest tests.test_swing_long_entry_at_open`. Expected: FAIL.
- [ ] Step 3: implement. Swing set from `holding_horizon.swing_long_playbooks()`. Read the mode once per `run`. Reason text: `"swing long: entry at the open (owner 2026-12-11, RULES_REVIEW section 33)"`.
- [ ] Step 4: the module passes; the full suite passes; run the `invariants` skill.
- [ ] Step 5: commit on the pause branch, with the message saying it is a measurement-period change approved by the owner for P2. Push the branch.

### Task 2: `setup_gone_shadow.py` (lab, Jarvis producer)

**Files:**
- Create: `setup_gone_shadow.py`
- Modify: `jarvis_checks.py` (`PRODUCERS["setup_gone_shadow"] = ["setup_gone_shadow.py"]`)
- Modify: `jarvis_checks.json` (check `setup_gone_no_extension`, `every_pass`, output `output/strategy_lab/setup_gone_shadow_latest.json`, `verdict_path` `verdict`, waiting `["collecting"]`, ready `["extension exit hurts", "no clear gain"]`, rules_review "section 33")
- Test: `tests/test_setup_gone_shadow.py`

**Interfaces:**
- Consumes: `thesis_exit.replay`, `thesis_exit.nightly_sessions`, `thesis_exit.STATE_PLAYBOOKS`, `thesis_exit.RUN_NAME`, `AGENTS`, `MIN_BOARD_ROWS`; `shadow_verdict_lock.apply`.
- Produces:
  - `extended(row) -> bool`
  - `strip_extended_rejects(board) -> Board`
  - `load_boards(runs_dir) -> list[tuple[date, Board]]`, with extra fields `technical_timing`, `price_position_20d_pct`, `rsi_14`
  - `cases(runs_dir, price_dir) -> pd.DataFrame`, with columns `ticker, session, thesis_excess, noext_excess, thesis_beta, noext_beta, in_sample`
  - `judge(frame) -> dict` (`verdict`, `judged`, stats per yardstick)
  - `main(argv) -> int`

- [ ] Step 1: tests:
  - `extended` at each threshold edge (92/92.1, 72/72.1, timing), and all three unknown → False.
  - Synthetic board: the stock rejected one night as extended → `thesis` exits at the next open, `noext` holds to `time_stop`.
  - A case with entry before 2026-12-14 → `in_sample` True and outside `judged`.
  - `judge` on 30 cases over 10 sessions, +1.0 each → `"extension exit hurts"`; on +0.2 each → `"no clear gain"`; on 29 cases → `"collecting"`.
  - Unknown beta: `noext_beta` is NaN and the case is excluded from the beta count only.
  - The producer and check are present and the registry loads.
- [ ] Step 2: run `.\.venv-next\Scripts\python.exe -m unittest tests.test_setup_gone_shadow`. Expected: FAIL.
- [ ] Step 3: implement. Case = long candidate of `STATE_PLAYBOOKS`, week class, where the two replays differ in exit. Beta = cov/var of 252 daily returns before entry vs SPY (`< 60` returns → unknown). Wilson on "noext better" share. Lock via `vl.apply(root, "setup_gone_shadow:week:no_extension", ...)` with `final=("extension exit hurts", "no clear gain")`.
- [ ] Step 4: the tests pass; run the lab once on the real archive (read-only) and note the in-sample reading.

### Task 3: Docs and P2-C note

**Files:** `docs/RULES_REVIEW.md` (§33), `docs/CONTROLLED_BREAKOUT_SWING_REVIEW_2026-12.md` §7.1, `docs/superpowers/plans/2026-12-10-p2-entry-timing.md` (exclude `entry_mode == "open"`), the handover note, a message to the gap-continuation session.

- [ ] Step 1: write the texts; run `tests.test_jarvis_checks` and the full suite.
