# OpenBB 5.0.0 Upgrade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the ecosystem from `openbb` 4.7.2 to 5.0.0 with the four calls in `openbb_adapter.py` returning the same fields, units and statuses as today.

**Architecture:** A read-only parity tool snapshots the adapter's four calls for the same symbols under the old runtime (`.venv-next`, 4.7.2) and a scratch venv (5.0.0), then compares them field by field. The new hashed lock keeps every non-OpenBB pin unchanged unless the resolver forces it. The adapter changes only where the parity report shows a difference. The owner's `.venv-next` is reinstalled last, at a time the owner picks.

**Tech Stack:** Python 3.12, `openbb` 5.0.0 / `openbb-core` 2.x, pandas, unittest, `uv pip compile` (scratch venv only) for the hashed lock, ruff 0.15.22, pip-audit.

**Spec:** `docs/superpowers/specs/2026-12-01-openbb-5-upgrade-design.md`

## Global Constraints

- Never install into, or modify, `.venv-next` before Task 5, and in Task 5 only at the time the owner gives (never between 01:00 Athens and the end of the afternoon session's report).
- Scratch venv: `<scratchpad>/venv-openbb5`, built from `%LOCALAPPDATA%\Programs\Python\Python312\python.exe`.
- No file listed in `release_manifest.json` changes. No threshold, Giannis rule, short-gate value, Koulis/Thymios logic or Alpaca code changes.
- Unknown stays unknown: a field that cannot be read is `None` plus an entry in `errors`, never 0.
- `short_percent_of_float`, `institution_ownership`, `insider_ownership`, `institution_float_ownership` stay fractions (0.12 = 12%).
- Every non-OpenBB pin in `requirements-windows-py312.lock` stays as it is unless the resolver forces a change; each forced change is listed in the commit message.
- `openbb-yfinance` 2.x is AGPL-3.0: a dependency only, no code copied from it.
- No OpenBB MCP server, REST API (`openbb-api`) or CLI is installed or started.
- Commit messages say the change is made inside P1 at the owner's decision of 2026-12-01 and that it changes data reaching Giannis and the short gate, not their code.
- Before each commit run the `invariants` skill.

## Review Focus

1. `short_percent_of_float` returned as a percentage (12.0) instead of a fraction (0.12) by 5.0's yfinance provider: Giannis's 8% rule and the squeeze gate would read every name as crowded. Expected: the adapter keeps fractions; pinned by `test_share_statistics_short_float_stays_fraction` (Task 4).
2. A share-statistics field renamed in 5.0 (e.g. `short_percent_of_float` → another name): the value silently becomes `None` for every symbol. Expected: the parity report flags "known in old, missing in new"; pinned by `test_compare_flags_known_to_missing` (Task 1).
3. `obb.equity.darkpool.otc` gone or moved in 5.0: Expected: `fetch_research_context` returns `status` "partial", a `darkpool_otc:` error, `darkpool_activity_ratio` `None`; pinned by `test_research_context_partial_when_darkpool_missing` (Task 4).
4. Form 4 `transaction_type` / `footnote` wording changed in 5.0's SEC provider: open-market buys silently counted as 0, flipping the smart-money signal. Expected: the parity report flags a count that drops from >0 to 0; pinned by `test_compare_flags_count_drop_to_zero` (Task 1).
5. Price history returned with a timezone-aware or renamed date column: `_normalize_history` raises for every symbol. Expected: same `Date/Open/High/Low/Close/Volume` frame; pinned by `test_normalize_history_accepts_v5_frame` (Task 4).

---

### Task 1: Parity tool

**Files:**
- Create: `tools/openbb_parity.py`
- Test: `tests/test_openbb_parity.py`

**Interfaces:**
- Consumes: `openbb_adapter.fetch_equity_history`, `_fetch_share_statistics`, `_fetch_insider_activity`, `_fetch_darkpool_otc` (unchanged signatures).
- Produces:
  - `snapshot(symbols: list[str]) -> dict[str, Any]` → `{"openbb_version": str, "taken_at": iso str, "symbols": {SYM: {"history": {...} | {"error": str}, "share_statistics": {...} | {"error": str}, "insider_trading": {...} | {"error": str}, "darkpool_otc": {...} | {"error": str}}}}`. `history` holds `rows`, `last_date`, `last_close`.
  - `compare(old: dict, new: dict, rel_tol: float = 0.02) -> list[dict[str, Any]]` → one row per difference: `{"symbol", "dataset", "field", "old", "new", "kind"}`, `kind` ∈ `"known_to_missing"`, `"missing_to_known"`, `"value_differs"`, `"count_drop_to_zero"`, `"scale_x100"`, `"error_new"`, `"error_fixed"`.
  - `report_markdown(old: dict, new: dict, diffs: list[dict]) -> str`.
  - CLI: `python tools/openbb_parity.py snapshot --symbols-file <json> [--limit 30] --out <json>` and `python tools/openbb_parity.py compare <old.json> <new.json> --out <md>`. `--symbols-file` accepts `output/babis_shortlist_latest.json` (read the symbol list from it; builder checks its shape).

- [ ] **Step 1: Write the failing tests** (pure functions, no network)

```python
def test_compare_flags_known_to_missing():
    old = _snap({"ABC": {"share_statistics": {"short_percent_of_float": 0.12}}})
    new = _snap({"ABC": {"share_statistics": {"short_percent_of_float": None}}})
    kinds = {d["kind"] for d in compare(old, new)}
    assert kinds == {"known_to_missing"}

def test_compare_flags_scale_x100():
    old = _snap({"ABC": {"share_statistics": {"short_percent_of_float": 0.12}}})
    new = _snap({"ABC": {"share_statistics": {"short_percent_of_float": 12.0}}})
    assert compare(old, new)[0]["kind"] == "scale_x100"

def test_compare_flags_count_drop_to_zero():
    old = _snap({"ABC": {"insider_trading": {"open_market_buy_count": 3}}})
    new = _snap({"ABC": {"insider_trading": {"open_market_buy_count": 0}}})
    assert compare(old, new)[0]["kind"] == "count_drop_to_zero"

def test_compare_within_tolerance_is_silent():
    old = _snap({"ABC": {"share_statistics": {"float_shares": 1_000_000.0}}})
    new = _snap({"ABC": {"share_statistics": {"float_shares": 1_010_000.0}}})
    assert compare(old, new) == []

def test_compare_flags_new_error():
    old = _snap({"ABC": {"darkpool_otc": {"activity_ratio": 1.1}}})
    new = _snap({"ABC": {"darkpool_otc": {"error": "no command"}}})
    assert compare(old, new)[0]["kind"] == "error_new"
```

`_snap` is a test helper building `{"openbb_version": "x", "taken_at": "t", "symbols": ...}`. `scale_x100` = both known, `new / old` within `rel_tol` of 100. Lists (`recent_owner_names`) compare as sets; strings exactly.

- [ ] **Step 2: Run to verify they fail**

Run: `".venv-next\Scripts\python.exe" -m unittest tests.test_openbb_parity -v`
Expected: FAIL / ImportError (`tools.openbb_parity` missing). If `tools` is not importable as a package, load the module by path in the test (as other tests in `tests/` do for scripts; builder checks).

- [ ] **Step 3: Implement `tools/openbb_parity.py`** with the interfaces above. `snapshot` catches each dataset's exception into `{"error": str(exc)}`; it sleeps 0.5 s between symbols. Read-only: no writes except `--out`.

- [ ] **Step 4: Run the tests and ruff**

Run: `...\.venv-next\Scripts\python.exe -m unittest tests.test_openbb_parity -v` → all PASS.
Run: `ruff check tools/openbb_parity.py tests/test_openbb_parity.py` (ruff 0.15.22) → no findings.

- [ ] **Step 5: Commit** on the worktree branch: `tools: OpenBB parity snapshot/compare (read-only) for the 5.0 upgrade`.

### Task 2: Baseline snapshot under 4.7.2

**Files:** none committed. Output: `<scratchpad>\parity\old.json`.

- [ ] **Step 1: Take the baseline** with the owner's runtime, read-only, outside 01:00–end of the afternoon session:

Run (from the worktree): `".venv-next\Scripts\python.exe" tools/openbb_parity.py snapshot --symbols-file "<repo>\output\babis_shortlist_latest.json" --limit 30 --out <scratchpad>\parity\old.json`
Expected: `openbb_version` "4.7.2"; at least 25 of 30 symbols with a non-error `share_statistics`. If fewer, stop and report (provider trouble, not an upgrade finding).

### Task 3: New lock and scratch venv with 5.0.0

**Files:**
- Modify: `requirements-windows-py312.lock`
- Modify: `requirements.txt` (`openbb>=4.7.0` → `openbb>=5.0.0,<6`)

- [ ] **Step 1: Build the input.** In the scratchpad write `lock-input.txt`: every `name==version` from the current lock **except** the `openbb*` family, plus `openbb==5.0.0` and the 2.x extensions the adapter needs: `openbb-core`, `openbb-equity`, `openbb-sec`, `openbb-yfinance`, `openbb-finra`, `openbb-fred` (exact set: what `obb.equity.price.historical`, `obb.equity.ownership.share_statistics`, `obb.equity.ownership.insider_trading`, `obb.equity.darkpool.otc` or their 5.0 equivalents need; nothing more). Pins of non-OpenBB packages go in as `>=` only where the resolver refuses the exact pin.

- [ ] **Step 2: Compile the hashed lock** in the scratch venv (`pip install uv` there only):
`uv pip compile lock-input.txt --python-version 3.12 --python-platform windows --generate-hashes -o requirements-windows-py312.lock`.
Then `git diff --stat requirements-windows-py312.lock` and list every non-OpenBB version change (expected at least `fastapi` → ≥0.137.2) and every removed `openbb-*` package (expected: benzinga, econdb, fmp, intrinio, regulators, congress-gov, tiingo, tradingeconomics and other unused routers).

- [ ] **Step 3: Install into the scratch venv**
`<scratch venv>\Scripts\python.exe -m pip install --require-hashes -r requirements-windows-py312.lock`
Expected: success, `openbb` 5.0.0. TA-Lib: if the lock's wheel fails, report and stop.

- [ ] **Step 4: Audit**: `<scratch venv>\Scripts\python.exe -m pip install pip-audit==2.10.1` (scratch only) then `pip-audit -r requirements-windows-py312.lock --require-hashes --disable-pip` → no known vulnerabilities, or report each.

- [ ] **Step 5: Full suite in the scratch venv** (from the worktree): `<scratch venv>\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → same pass count as under `.venv-next` (record both numbers). Failures go to Task 4.

- [ ] **Step 6: Commit** `requirements-windows-py312.lock` and `requirements.txt` on the branch, with the list from Step 2 in the message.

### Task 4: Parity under 5.0.0 and adapter fixes

**Files:**
- Modify (only as the parity report requires): `openbb_adapter.py`
- Test: `tests/test_openbb_adapter.py` (create)
- Modify: `tests/test_full_research_preflight.py:23` fixture value `"openbb": "4.7.2"` → `"5.0.0"` only if the test reads the real lock (builder checks; otherwise leave it).

**Interfaces:**
- Consumes: Task 1 CLI, Task 2 `old.json`, Task 3 scratch venv.
- Produces: `openbb_adapter` public behaviour unchanged: `fetch_equity_history(...) -> pd.DataFrame` with `Date, Open, High, Low, Close, Volume`; `fetch_research_context(symbol, cfg) -> {"enabled", "status", "summary", "datasets", "errors"}`, same keys and units as under 4.7.2.

- [ ] **Step 1: Snapshot under 5.0.0 and compare**
`<scratch venv>\Scripts\python.exe tools/openbb_parity.py snapshot --symbols-file <same file> --limit 30 --out <scratchpad>\parity\new.json`, then `... compare old.json new.json --out <scratchpad>\parity\report.md`. Read the report: every row is either explained by data moving between the two snapshot times (values within a day) or is an adapter fix below.

- [ ] **Step 2: Write the failing tests** with fixture frames shaped as 5.0 returns them (taken from the scratch venv's real responses, saved under `tests/fixtures/openbb_v5/`, no network in tests; mock `openbb.obb` with `unittest.mock.patch.dict(sys.modules, ...)`):

```python
def test_share_statistics_short_float_stays_fraction():
    stats, err = _fetch_share_statistics("ABC")   # obb mocked with the v5 fixture
    assert err is None
    assert 0 <= stats["short_percent_of_float"] < 1

def test_share_statistics_missing_field_is_none_not_zero():
    # fixture row without short fields
    assert stats["short_percent_of_float"] is None and stats["days_to_cover"] is None

def test_research_context_partial_when_darkpool_missing():
    # obb.equity.darkpool raises AttributeError
    ctx = fetch_research_context("ABC", {"enabled": True})
    assert ctx["status"] == "partial"
    assert any(e.startswith("darkpool_otc:") for e in ctx["errors"])
    assert ctx["summary"]["darkpool_activity_ratio"] is None

def test_insider_open_market_buy_counted_from_v5_rows():
    insider, err = _fetch_insider_activity("ABC")  # v5 fixture with one open-market purchase
    assert insider["open_market_buy_count"] == 1

def test_normalize_history_accepts_v5_frame():
    out = _normalize_history(v5_history_frame)
    assert list(out.columns) == ["Date", "Open", "High", "Low", "Close", "Volume"]
```

- [ ] **Step 3: Run them** with the scratch venv → the ones the report predicted fail.

- [ ] **Step 4: Fix `openbb_adapter.py`** only where a test fails: map renamed fields / commands to the same output keys; if a percentage arrives, divide by 100 only when the provider's 5.0 field is documented as a percentage (never by guessing from the value); if the dark-pool command no longer exists, leave the existing `except` path to report it (no replacement source in this step).

- [ ] **Step 5: Re-run** the new tests, the full suite in the scratch venv, a second parity snapshot + compare (report must have no `known_to_missing`, `scale_x100`, `count_drop_to_zero` or `error_new` rows other than an accepted dark-pool removal), and `ruff check .`.

- [ ] **Step 6: Commit** adapter + tests + fixtures; message lists each adapter change and the final parity summary (counts per kind).

### Task 5: P1 note and go-live (with the owner)

**Files:**
- Modify: `docs/RULES_REVIEW.md` (section 14, append a dated paragraph)

- [ ] **Step 1: Write the P1 note**: date the new OpenBB takes effect (filled in Step 4), merge commit, that it changes the source data of `short_percent_of_float`/float/ownership reaching Giannis's 8% rule, Petros's features and the squeeze gate (code unchanged), the parity summary, and that measurements of the short-float rules are split before/after that date. Commit.

- [ ] **Step 2: Run the `invariants` skill** on the branch diff → no STOP.

- [ ] **Step 3: Ask the owner for the go-live time** (outside 01:00–end of the afternoon report). Nothing below runs before the answer.

- [ ] **Step 4: At that time**: merge the branch into `main`, push (never force), run `.\.venv-next\Scripts\python.exe publish_public.py --push`, then in the main checkout reinstall the runtime:
`.\.venv-next\Scripts\python.exe -m pip install --require-hashes -r requirements-windows-py312.lock`, then uninstall the `openbb-*` packages no longer in the lock (list from Task 3 Step 2).

- [ ] **Step 5: Verify**: `.\.venv-next\Scripts\python.exe -c "import openbb; from openbb import obb; print(openbb.__version__ if hasattr(openbb,'__version__') else 'ok')"`; the preflight's core-package check passes (`full_research_preflight` reports openbb 5.0.0 matching the lock); full test suite under `.venv-next` passes with the same count as Task 3 Step 5.

- [ ] **Step 6: Rollback path** (only if Step 5 fails and the owner says so): `git revert` the merge, push, reinstall `.venv-next` from the reverted lock.
