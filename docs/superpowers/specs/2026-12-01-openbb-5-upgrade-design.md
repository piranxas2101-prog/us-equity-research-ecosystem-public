# OpenBB 5.0.0 upgrade (step 1 of the OpenBQ work)

Owner 2026-12-01: upgrade OpenBB to 5.0.0 now, inside measurement period P1. Where the
ecosystem already does a job, it keeps doing it its own way; what is missing is taken from
OpenBB and adapted to our rules. This document covers step 1 only: the upgrade with the same
behaviour as today. The new data (FINRA short interest, SEC fails-to-deliver, 13F, CBOE implied
volatility, CFTC COT) come after it, one small change each, each with its own short design.

## Why

OpenBB the company wound down (Aug 2026); the code moved to the OpenBQ foundation
(github.com/openbq-org, Apache-2.0). 4.7.2 will get no fixes; 5.0.0 (core 2.x) is where the
project continues and where the endpoints we want next live.

## What OpenBB does in the ecosystem today (unchanged by this step)

`openbb_adapter.py`, called only by `us_equity_monitor.py` (Babis's scanner, shortlist enrichment):

- `obb.equity.price.historical` - price history when a provider list names `openbb[:provider]`
  (not in today's `provider_priority`; fallback in `unknown_data_contract.json`).
- `obb.equity.ownership.share_statistics` (yfinance) - float, short interest,
  `short_percent_of_float`, days to cover, ownership. Flows into Giannis's rule
  (short float >= 8%), Petros's features and, through Giannis's results, the short squeeze gate
  in `alpaca_short_gate_data.py` (a release-manifest file).
- `obb.equity.ownership.insider_trading` (sec) - Form 4 rows for the smart-money summary.
- `obb.equity.darkpool.otc` (finra) - OTC weekly volume for the smart-money summary.

## Goals

- `openbb` 5.0.0 and its 2.x extensions in `requirements-windows-py312.lock` (hashed) and
  `requirements.txt`; the four calls above return the same fields as today.
- Extensions removed in 5.0 and unused by our code leave the lock: fmp, benzinga, intrinio,
  tiingo, tradingeconomics, econdb, regulators, congress-gov (and any other the 5.0 metapackage
  no longer pulls).
- If a call no longer exists or changed shape (the FINRA dark-pool call is not confirmed in 5.0),
  the adapter is adapted; if no equivalent exists, that part reports an explicit unknown /
  error status, never a zero.

## Owner's decision during the build (2026-12-01): no openbb-sec

`openbb-sec` 2.x requires `diskcache` 5.6.3, which has a known vulnerability with no fixed release
(CVE-2025-69872 / PYSEC-2026-2447: pickle in the cache directory). The owner chose to leave `openbb-sec`
(and with it `diskcache`) out of the lock. The Form 4 part of the smart-money summary is read from our own
index instead (`insider_transactions.InsiderSource`, SEC quarterly data sets + daily Form 4 filings,
`cache/sec_insider`), with the same output keys: open-market buys/sells are Form 4 codes P/S, values are
shares x price, the window is the `insider_lookback_days` before the last covered day. Where the index is
missing, stale (more than `insider_transactions.LIVE_STALE_DAYS` behind) or the symbol has no CIK, the
dataset is an explicit error (unknown), never zeros. Our index has no transaction dates or owner names:
`latest_transaction_date` is `None` and `recent_owner_names` is empty (both are report-only fields).

Owner's second decision (2026-12-01, after a review from the code-review session): no `openbb-yfinance`
either (it pulls ~60 packages: fastmcp/mcp, pywry/pytauri, redis, plotly; AGPL-3.0). Share statistics are
read straight from yfinance with the fields OpenBB 4.7.2's yfinance provider read. The `openbb` 5.0.0
metapackage is not installed (it carries no code and pulls the MCP server, CLI, Flask, TMX and charting);
the lock has `openbb-core[pandas]` 2.0.1, `openbb-equity` 2.0.0 and `openbb-finra` 2.0.0. The preflight
checks `openbb-core`. OpenBB no longer serves price history (no config routes history through it).

Owner's third decision (2026-12-01, after the whole-branch review): in production the Form 4 and FINRA
dark-pool datasets have failed for every shortlist name since at least 2026-09-02 (4.7.2's SEC provider
raises `UnboundLocalError`; `openbb-finra` was never installed), so Giannis and Petros have not seen them.
After the upgrade they work and change smart-money scores inside P1. The owner accepted that ("Να
δουλέψουν τώρα"); the P1 note records it. Where an insider dataset is missing, the smart-money summary's
insider fields are `None` (unknown), not zeros.

## Non-goals

- No new data, no new endpoints (later steps).
- No change to thresholds, Giannis's rules, the short gate, Koulis, Thymios or any
  release-manifest file.
- No OpenBB MCP server, REST API or CLI (LLMs stay local through Ollama).

## Anti-goals (a failure even if it installs)

- A field that was known becomes silently `None`/0, or changes units (e.g. 0.12 vs 12 for
  short % of float), and the short gate or Giannis read it without anyone noticing.
- The owner's live `.venv-next` broken before tonight's nightly (01:30) or the pre-open session.

## Constraints

- Inside P1 (2026-11-23..2026-12-18): the release-manifest files do not change; the lock is not
  in the manifest, but the upgrade changes data that reaches orders. The owner chose to do it now;
  the commit message says so, and the date the new OpenBB took effect is recorded in the P1 notes
  (`docs/RULES_REVIEW.md` section 14) so measurements on short-float rules can be split before/after.
- Python 3.12, hashed lock, `pip-audit` in CI, ruff, the preflight's core-package check.
- `openbb-yfinance` 2.x is still AGPL-3.0 on PyPI (as 4.7.2's stack was): used as a dependency,
  no code copied.

## Approaches

- **A (picked):** upgrade alone first, with tests; then each new datum as its own small change.
  If something breaks, the cause is one change.
- B: upgrade and all new data in one change - faster, but a break is hard to place, and new data
  would land in shadow tangled with the upgrade.
- Wait until after 2026-12-18 - the cleanest for P1; the owner chose not to.

## Design

1. **Build in a separate scratch venv**, never in `.venv-next`: install 5.0.0 + the extensions we
   use (equity, sec, yfinance, finra, fred and whatever the metapackage needs), regenerate the
   hashed lock from it.
2. **Parity check** (a small read-only script, kept under `tools/` or as a test helper - builder's
   call): for ~30 shortlist names, call the four adapter functions under 4.7.2 and 5.0.0 and compare
   field by field (presence, units, values within tolerance; short % of float as a fraction).
   Output a short markdown table; differences are reviewed before anything is merged.
3. **Adapter changes** only where the parity check shows them; unit tests with fixtures for the
   new response shapes (no network in tests).
4. **Lock, requirements.txt, preflight** updated; full test suite, compileall, ruff, pip-audit.
5. **Owner's runtime:** `.venv-next` is reinstalled from the new lock only after the tests pass and
   at a moment the owner picks (not between 01:00 and the end of the afternoon session); the
   previous lock stays in git for a one-command rollback.
6. P1 note in RULES_REVIEW section 14 with the date, commit, and parity result.

## Left to the builder

Exact extension list, where the parity script lives, tolerance values, how the lock is regenerated
(`pip-compile --generate-hashes` or `uv pip compile`), wording of the P1 note.
