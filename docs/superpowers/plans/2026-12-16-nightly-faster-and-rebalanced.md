# Nightly run: faster and rebalanced - Implementation Plan

**Goal:** Cut the weekday night from ~11 to 7-8 hours and take the data collection off Babis, with every decision unchanged.

**Architecture:** Independent changes, each with its own tests and its own revert. First the ones that need no provider
trial (SEC calendar, learning reads), then the install guard and the launcher, then Babis's bulk prices behind a switch.

**Spec:** `docs/superpowers/specs/2026-12-16-nightly-faster-and-rebalanced-design.md` (approved by the owner 2026-12-16).

## Global constraints

- Work only on `claude/nightly-run-upgrade-95387d`; nothing lands in the main checkout before 2026-12-21. The orchestrator
  session integrates. No run, launcher or scheduled task is started; `.env` is never read; the live database is read only.
- Unknown stays unknown; no score, threshold, limit, gate or order changes.
- Same output for the same database: old and new code must agree except for `generated_at`.
- Shared files (`scanner_config.json`, `jarvis_health.py`) are named to the orchestrator before they are edited.
- Python 3.12, `unittest`, no new dependency.

## Review focus

1. A federal holiday on which the SEC did publish an index: it is read, never recorded as empty.
2. Good Friday (exchange closed, SEC open): a 403 stays "not yet published".
3. A stored outcome whose return changed: still stops with "Immutable outcome changed".
4. A setup with an empty sector column: its payload is still read, so the same sector appears.
5. A crash in the middle of the learning sync: nothing half-written, the next night picks all of it up.

## Tasks

### 1. SEC holidays (`research_registry/sec_filing_index.py`, `insider_transactions.py`)
- [x] Tests: `test_sec_filing_index`, `test_insider_transactions` - Christmas 2026 settles on the first 403; an index that
  exists on a holiday is read; Good Friday 2027-03-26 waits.
- [x] `no_index_is_final(day: date, today: date) -> bool`: weekend, federal holiday, or `SETTLED_AFTER_DAYS` passed. Both
  sync loops use it. Federal holidays from `pandas.tseries.holiday.USFederalHolidayCalendar`.

### 2. No useless downloads (`companyfacts_cache.py`, `companyfacts_prefetch.py`)
- [x] Tests: a copy blocked only by a calendar gap is counted `waiting_calendar` and not downloaded; missing and expired
  copies still are.
- [x] `CompanyFactsCache.copy_status(cik) -> str`: `current | missing | expired | new_filing | calendar_gap`;
  `is_current` becomes `copy_status(cik) == "current"`.

### 3. Learning sync (`fundamental_learning_evaluator.py`, `agent_learning_control_plane.py`)
- [x] Tests: a second sync writes nothing and re-hashes nothing; a changed return raises; the full check finds changed
  evidence; a failure leaves no partial rows.
- [x] `record_outcome(..., commit: bool = True)`; `sync_matured_outcomes(conn, *, full_check: bool = False)`;
  `--full-check auto|always|never` (`auto` = Saturday).

### 4. Outcome evaluator (`outcome_evaluator.py`)
- [x] Test: a decision with several horizons is unpacked once; labels and rows as before.

### 5. Scorecard rows (`strategy_scorecards.py`, release file: speed only, owner's yes 2026-12-16)
- [x] Tests: values unchanged for filled and empty columns; a signal with several horizons is parsed once; a filled
  setup's payload is not read.

### 7. Learning failures warn instead of failing the run (`after_run_steps.ps1`, `run_full_research_control_plane.ps1`)
- [x] Tests: `test_after_run_steps`, one case in `test_daily_agent_report`. A step after the research that fails is named in
  `after_run_warnings`; only a learning step that changed a decision still fails the run. Jarvis does not show it yet
  (`jarvis_health.py` is shared with the afternoon run).

### 6. Install guard, version at start and end
- [x] `install_release.py` (`check | install <commit> | rollback | history`), tests `test_install_release`. One command for
  the nightly and the afternoon run; the owner agreed to its use from 2026-12-20. Inside a measurement period a change of
  a release file needs `--owner-ok`. A rollback is a new commit with the old files; the tests are not run again for it.
- [x] `daily_pipeline.run_pipeline(..., code_version=)`: `code_version.start/end` in the run's state, a warning when they
  differ.

### 8. Bulk prices, `off | shadow | on` (`stage1_bulk_bars.py`, step `bulk_prices` right before `babis`)
- [x] Same request as the single one (`us_equity_monitor.alpaca_bars_request`), 100 symbols at a time, all pages or nothing;
  one SQLite file under `cache/` instead of one file per symbol (5,650 small files a night). Tests:
  `test_stage1_bulk_bars`, one case in `test_daily_pipeline`.
- [x] Shadow: Babis unchanged, differences counted as window start / last bar / other, one line per night in
  `output/stage1_bulk_bars_shadow_history.jsonl`. The comparison can never change Babis's provider.
- [x] First real request, with the owner's yes («Ναι, με 200», 2026-12-16 12:26, `tools/bulk_bars_trial.py`): 200 symbols
  asked both ways, 200 identical in every bar (107,530 bars, 20 names with a sign among them). Bulk: 12 requests, 25 s.
  One by one: 200 requests, 164 s. For 5,649 symbols that is about 12 minutes instead of 77 (an estimate; the nightly
  measured 70). Asked at noon: whether the last bar is already final at 00:50 is for the shadow nights to show.
- [ ] The switch itself (`scanner_config.json`, shared file): `shadow` for three nights, then `on` with the owner's yes.
### 9. SEC lane inside Babis (`sec_lane.py`, `pipeline.stage1_sec_lane`, off)
- [x] One worker, ten symbols ahead, every answer or error at its own symbol's turn. Tests: `test_sec_lane` (the whole scan
  gives the same result with and without it).

### 10. Declared steps (`daily_pipeline.STEPS`, `BLOCKS`, `readers_of`, `step_table`)
- [x] Every step has a block, what it does and the steps it needs; tests check the order and the files named in the code. A
  warning names the steps that read the failed one.
- Not done, on purpose: moving the market block before the learning steps. Today's order has no mistake, and with task 5 the
  learning steps before it take minutes, so the move would gain little and change both runners.

### 11. Runbook
- [x] `docs/NIGHTLY_RUNBOOK.md`; its step table comes from the code and a test keeps it equal. Start time corrected in
  `CLAUDE.md`.
