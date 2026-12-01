# FINRA Short Interest (shadow) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store FINRA's twice-monthly short interest history (through OpenBB 5) and use it point in time as three shadow factors in the lab, Giannis's tag and the outcome evaluator.

**Architecture:** `finra_short_interest.py` mirrors `insider_transactions.py`: a gzip JSON store fed in symbol chunks through `obb.equity.shorts.short_interest(provider="finra")`, pure point-in-time `factors()`, `annotate()` for Giannis rows, a budgeted rolling `sync_nightly()`. The lab, Giannis, the evaluator and the universe preparation call it the way they call the insider module.

**Tech Stack:** Python 3.12, openbb-core 2.0.1 + openbb-finra 2.0.0 (already locked), unittest.

**Spec:** `docs/superpowers/specs/2026-12-01-finra-short-interest-design.md`

## Global Constraints

- Research/shadow only: no score, limit, gate or `release_manifest.json` file changes; `release_guard` fingerprint unchanged.
- Unknown stays unknown: no report, a pending refresh, a failed chunk, a stale store, a split report or a different issuer => `None`.
- Availability = settlement date + 8 business days (Mon-Fri); nothing is used before it.
- `STALE_DAYS = 35` (newest available report older than that on the day => unknown).
- Factor signs: `short_interest_pct_shares` -1, `days_to_cover` -1, `short_interest_change_pct` -1.
- Store: `cache/finra_short/short_interest.json.gz`, schema `ecosystem.finra_short.v1`.
- Nightly budget `NIGHTLY_BUDGET_SECONDS = 600`; chunk `CHUNK = 100` symbols; pause 2 s between chunks.
- No network in tests; OpenBB is injected as a `fetch(symbols) -> list[dict]` callable.

## Review Focus

1. A report used before its availability date (e.g. settlement 2026-11-13 used on 2026-11-20) — expected unknown/previous report; pinned by `test_factors_respect_availability` (Task 1).
2. A failed chunk recorded as "no short interest" — expected: symbols keep their old rows and `fetched_at`; pinned by `test_sync_failed_chunk_keeps_old_rows` (Task 1).
3. Ticker reused by another issuer — expected: older rows with a different `issue_name` first word dropped; pinned by `test_rows_of_another_issuer_dropped` (Task 1).
4. A symbol not refreshed since the newest report became available, tagged as known — expected pending => unknown; pinned by `test_annotate_pending_symbol_unknown` (Task 2).
5. Symbols with `.`/`-` (BRK.B) — expected stored under our ticker, looked up by our ticker; pinned by `test_sync_maps_alnum_symbol_back` (Task 1).

---

### Task 1: Store, sync and point-in-time factors

**Files:** Create `finra_short_interest.py`; Test `tests/test_finra_short_interest.py`

**Interfaces (produces):**
- `available_on(settlement: date) -> date` (settlement + 8 business days).
- `Fetch = Callable[[list[str]], list[dict]]`; `default_fetch() -> Fetch` (OpenBB call, rows as dicts with the OpenBB field names).
- `sync(fetch: Fetch, symbols: list[str], store_path: Path = STORE, *, now: datetime | None = None, budget_seconds: float | None = None, pause: float = 2.0) -> dict` — returns `{"fetched": n, "failed": [symbols], "stopped_by_budget": bool}`; merges rows per symbol (our ticker as key; FINRA symbol = alphanumeric of ours), sets `fetched_at` only for symbols in successful chunks.
- `load(store_path: Path = STORE) -> ShortStore` with `.rows(symbol) -> list[list]`, `.fetched_at(symbol) -> str | None`, `.newest_settlement -> str | None`.
- Row layout: `[settlement_date, short_position, previous_short_position, avg_daily_volume, days_to_cover, change_pct, revised, stock_split, issue_name]`.
- `factors(rows: list[list] | None, as_of: date, shares: float | None) -> dict` with keys `short_interest_pct_shares`, `days_to_cover`, `short_interest_change_pct`, `settlement_date`.

- [ ] **Step 1: failing tests** — `test_available_on_counts_business_days` (2026-11-13 -> 2026-11-25), `test_factors_respect_availability` (as_of 2026-11-24 uses the 10-30 report, 2026-11-25 the 11-13 one), `test_factors_values` (short 66,905,913 / shares 7.43e9 ≈ 0.009; dtc 2.25; change_pct 9.79 -> 0.0979), `test_factors_unknown_without_report_or_stale` (none available, newest available > 35 days old), `test_factors_split_report_unknown`, `test_factors_shares_unknown_only_pct_unknown`, `test_rows_of_another_issuer_dropped`, `test_sync_merges_and_sets_fetched_at`, `test_sync_failed_chunk_keeps_old_rows`, `test_sync_maps_alnum_symbol_back` (BRK.B -> query BRKB -> stored under BRK.B), `test_sync_stops_at_budget`.
- [ ] **Step 2: run** `.\.venv-next\Scripts\python.exe -m unittest tests.test_finra_short_interest` → FAIL (module missing).
- [ ] **Step 3: implement** `finra_short_interest.py` (module docstring in the style of `insider_transactions.py`; CLI `sync [--symbols-file F | --all-prices] [--budget S]`, `status`).
- [ ] **Step 4: run** the tests → PASS; ruff clean.
- [ ] **Step 5: commit** `finra_short_interest: FINRA short interest store and point-in-time factors (shadow, owner 2026-12-01)`.

### Task 2: Giannis tag, nightly rolling sync, evaluator label

**Files:** Modify `finra_short_interest.py` (add `annotate`, `sync_nightly`, `priority_symbols`), `giannis_rule_based_from_shortlist.py` (next to the insider tag, ~line 544), `prepare_full_research_universe.py` (`sync_finra_short()` next to `sync_insiders()`, result key `finra_short_interest`), `outcome_evaluator.py` (label `giannis_finra_days_to_cover`); Tests in `tests/test_finra_short_interest.py`, `tests/test_outcome_evaluator.py` (existing file if present).

**Interfaces:**
- Consumes Task 1.
- `annotate(rows: list[dict], store: ShortStore | None = None, today: date | None = None) -> int` — sets `row["finra_short"] = {"as_of": today, **factors}` using `row["shares_outstanding"]`; pending (fetched_at before `available_on(newest_settlement)`) or unknown symbol => all `None`; returns how many have a known `days_to_cover`.
- `priority_symbols(today) -> list[str]`: shortlist (`output/babis_shortlist_latest.json`, `shortlist[].ticker`) + held names (`output/trader_position_monitors_latest.json`, any `ticker`/`symbol` fields; missing file => none), then every stored symbol and every price-file ticker ordered by `fetched_at` (never fetched first).
- `sync_nightly(today: date, fetch: Fetch | None = None) -> dict` — if no new report can be available (`today < available_on(next settlement after newest_settlement)`) and no symbol is pending, skip; else `sync(priority_symbols…, budget_seconds=600)`.
- Evaluator: `LABEL_ORDER["giannis_finra_days_to_cover"] = ("finra_days_to_cover", ("low (<2 days)", "middle (2-5 days)", "high (>=5 days)"))`, task `fundamental_quality`, label from `decision["finra_short"]["days_to_cover"]`.

- [ ] **Step 1: failing tests** — `test_annotate_sets_factors`, `test_annotate_pending_symbol_unknown`, `test_annotate_missing_store_all_unknown`, `test_priority_symbols_shortlist_first`, `test_sync_nightly_skips_when_nothing_due`, evaluator `test_factor_labels_finra_days_to_cover` (1.5 -> low, 3 -> middle, 6 -> high, None -> None).
- [ ] **Step 2: run** → FAIL.
- [ ] **Step 3: implement**; Giannis call wrapped exactly like the insider tag (`try/except Exception`, `[INFO]`/`[WARN]` print); `sync_finra_short()` mirrors `sync_insiders()` (failure surfaced, research continues; no env needed).
- [ ] **Step 4: run** the module tests + `tests.test_giannis*`, `tests.test_outcome_evaluator*`, `tests.test_prepare_full_research_universe*` (whichever exist) → PASS.
- [ ] **Step 5: commit** `FINRA short interest: Giannis shadow tag, nightly rolling refresh, evaluator label`.

### Task 3: Lab factors

**Files:** Modify `fundamental_lab.py` (`company_rows` task tuple gets the FINRA rows; `FACTOR_SIGNS` + the three names; Greek explanation line in the markdown next to the insider line); Test `tests/test_fundamental_lab*.py`.

**Interfaces:** consumes `finra_short_interest.load/factors`; shares in the lab = `_shares(raw, day)` (as filed, not split-swapped).

- [ ] **Step 1: failing test** `test_company_rows_include_finra_factors` (a fixture company with two FINRA rows: month starts before availability unknown, after it known with the expected values).
- [ ] **Step 2: run** → FAIL. **Step 3: implement.** **Step 4: run** lab tests + full suite → PASS.
- [ ] **Step 5: commit** `fundamental_lab: FINRA short interest factors point in time (shadow)`.

### Task 4: Load, measure, ship

- [ ] **Step 1:** full suite under `.venv-next`; invariants skill → no STOP.
- [ ] **Step 2:** merge `origin/main`, push to `main`, local main `git pull --ff-only`, `publish_public.py --push`.
- [ ] **Step 3:** first full load from the main checkout: `.\.venv-next\Scripts\python.exe finra_short_interest.py sync --all-prices` (~30 min, read-only, FINRA only; run in the background, not during 16:30-16:40 Athens order time is not needed — FINRA is not a trading provider).
- [ ] **Step 4:** `fundamental_lab.py` run (read-only) and read the three factors' results; report them to the owner in Greek with what they mean. Update RULES_REVIEW only if a factor passes the lab's gate (as a waiting candidate; promotion stays the owner's).
- [ ] **Step 5:** memory note; final message with the calls made.
