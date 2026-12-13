# FINRA short interest as learning evidence (shadow), step A

Owner 2026-12-01: take FINRA's official short interest through OpenBB 5 (`openbb-finra`, installed since the OpenBB 5
upgrade), first as learning evidence in shadow (A), later as a second source for the short squeeze gate (B, after
period P1 ends on 2026-12-18 and after it has been measured). This document covers A. The owner picked approach 1:
the same shape as the Form 4 insider work of 2026-11-16 (`insider_transactions.py`).

## Why

What the ecosystem already does with short interest keeps working its own way: `short_percent_of_float` comes from
yfinance (whose number is itself FINRA's report divided by the float; MSFT 2026-11-13: 66.9M / float = 0.009 in both)
and feeds Giannis's 8% rule, the smart-money summary and the squeeze gate. What is missing, and what FINRA adds:

- the **trend** (short position now vs the previous report, `change_pct`),
- the official **days to cover** (`days_to_cover` = short position / average daily volume),
- **point-in-time history since 2017-12-29** for every listed name, so these can be tested out of sample like every
  other factor (owner's principle: every datum feeds learning), and
- a value where yfinance has none.

## What FINRA gives (`obb.equity.shorts.short_interest`, provider `finra`)

Twice a month (settlement on the 15th and at month end; published about 7 business days later): `settlement_date`,
`symbol`, `current_short_position`, `previous_short_position`, `avg_daily_volume`, `days_to_cover`, `change`,
`change_pct`, `revised`, `stock_split`, `market_class`, `issue_name`. No float. Many symbols per request (comma
separated); measured 2026-12-01: 100 symbols with full history = 33 s, 16,632 rows; the lab's 5,398 price files ≈ 30
minutes for a full load. Symbols are sent alphanumeric only (OpenBB strips `.`/`-`: BRK.B -> BRKB).

## Goals

1. `finra_short_interest.py` (new, research/shadow only), modelled on `insider_transactions.py`:
   - **store**: every report row kept per symbol in `cache/finra_short/short_interest.json.gz` (schema id, built_at,
     per symbol the sorted rows `[settlement_date, short_position, previous, avg_daily_volume, days_to_cover,
     change_pct, revised, stock_split]`), plus the list of settlement dates loaded;
   - **sync**: through OpenBB in chunks of symbols (chunk size and pauses: builder's call, starting near 100);
     a chunk that fails is retried later, never written as "no short interest"; `sync` takes the symbol list;
   - **point in time**: a report counts from its **availability date = settlement date + 8 business days**
     (FINRA publishes about 7 business days after settlement; one day of margin). `factors(rows, as_of, shares)`
     uses only the latest report available on `as_of`;
   - **CLI**: `sync [--symbols-file F | --all-prices]`, `status`, like `insider_transactions.py`.
2. **Three factors** (direction from the literature: more shorting, lower returns; Asquith-Pathak-Ritter 2005,
   Boehmer-Huszar-Jordan 2010, Hong-Li-Ni-Scheinkman-Yan 2016 "Days to cover"):
   - `short_interest_pct_shares` = short position / shares outstanding on that day (sign -1). In the lab the shares
     come from SEC companyfacts point in time (`fundamental_lab._shares(raw, day)`); in Giannis's tag from the row's
     outstanding shares (already in the shortlist from share statistics). Unknown when either side is unknown.
   - `days_to_cover` as FINRA reports it (sign -1).
   - `short_interest_change_pct` = the report's `change_pct` / 100 as a fraction (sign -1: shorts rising).
   All three unknown (None) when no report is available on the day, when the newest available report is older than
   `STALE_DAYS` (builder: about 35 days, i.e. two missed reports), or when the row is a stock-split report.
3. **`fundamental_lab.py`**: the three factors join `FACTOR_SIGNS` and the per-month rows exactly as the insider
   factors do (passed to `company_rows` in the task tuple, computed per month start). They are reported in the lab's
   markdown with a Greek line saying what they are and where they come from. Not part of any score.
4. **Giannis shadow tag** (`giannis_rule_based_from_shortlist.py`, next to `insider_transactions.annotate`):
   `finra_short_interest.annotate(scored)` adds `finra_short` = `{"as_of", "settlement_date", the three factors}` to
   each row, all unknown when the store is stale or the symbol has no report. Never part of the score; a failure
   prints a warning and never stops the scoring (same `try/except` as the insider tag).
5. **`outcome_evaluator.py`**: one ordering label for the tag, like `giannis_insider_opp_buy`
   (builder: e.g. days to cover "high (top 20%)" / "middle" / "low", ranked across the run).
6. **Nightly**: `prepare_full_research_universe.py` gets `sync_finra_short()` next to `sync_insiders()`. Nightly it
   refreshes only when a new report should be available (today ≥ availability date of the next settlement after the
   newest stored one); the first full load (~30 min) is a one-off command the owner runs (`sync --all-prices`), not
   the nightly. The step has a time budget (builder: ~10 minutes a night); what is not done continues the next night.
   Skipped when `refresh_sources` is off, as the insider step.

## Non-goals

- No change to Giannis's score, the smart-money summary, the squeeze gate, Koulis, Petros or any
  `release_manifest.json` file. (Step B, the squeeze gate's second source, comes after 2026-12-18 with its own design.)
- No FINRA daily short *volume* (a different dataset), no float from FINRA (it has none).
- No direct FINRA API client (approach 2 rejected: the owner takes missing data from OpenBB).

## Anti-goals (a failure even if it works)

- A report used before it was published (look-ahead): every factor must respect the availability date.
- A symbol with no report, a failed chunk or a stale store read as zero short interest.
- The nightly slowed by the 30-minute full load, or FINRA rate limits ending a nightly run.
- Factors leaking into any live score.

## Constraints

- P1 release freeze (2026-11-23..2026-12-18): none of the touched files is in `release_manifest.json`
  (`giannis_rule_based_from_shortlist.py`, `fundamental_lab.py`, `outcome_evaluator.py`,
  `prepare_full_research_universe.py` are research/shadow). Verify with `release_guard` before committing.
- Unknown stays unknown; the lab's existing conventions (quintiles, `EVENT_FACTORS` only for sparse events, t-gates).
- `openbb-finra` 2.0.0 is in the lock already; no new dependency.
- Tests are deterministic, no network (fixtures for OpenBB responses).
- Invariants skill before each commit; commit + push to main + `publish_public.py --push` per CLAUDE.md, but the
  first full load and any long run is the owner's (CLAUDE.md: no long runs without asking).

## Approaches considered

1. **(picked)** Own store fed through OpenBB in symbol chunks, point-in-time factors, lab + Giannis tag + evaluator,
   nightly refresh only when a new report is due. Same shape as Form 4; reusable for step B.
2. Direct FINRA Query API, whole market per settlement date: faster loads, but a client of our own to maintain and
   against the owner's "take it from OpenBB".
3. Only a live Giannis tag for the 50 shortlist names: cheap, but no history, so nothing can be tested in the lab.

## Decisions after the builder check (Claude's calls, 2026-12-01; the owner was away and asked for it finished)

- **Rolling refresh.** `openbb-finra` filters only by symbol and always returns the full history, so a new report
  costs a full ~30-minute pass. The nightly step refreshes in priority order within its budget: yesterday's
  shortlist (`output/babis_shortlist_latest.json`) and held names first, then the symbols fetched longest ago. The
  store keeps `fetched_at` per symbol. A symbol not fetched since the availability date of the newest settlement
  seen in the store is **pending**: Giannis's tag reads it as unknown. The lab (history) is not affected.
- **Ticker reuse.** FINRA files by ticker, not issuer. Per symbol, rows whose `issue_name` first word differs from
  the newest row's are another issuer under the same ticker: dropped (unknown, never someone else's value). A
  company that changed ticker (FB -> META) has no rows before the change: unknown, accepted.
- The owner asked on 2026-12-01 for this to be finished by the evening; that is taken as approval of this design.
  The first full load runs once from this session (read-only, FINRA only, no rate-limited provider the trading
  session uses); the lab run is read-only too.

## Left to the builder

Chunk size, pauses and retry policy; exact `STALE_DAYS`; the store's file layout details; how the nightly decides
which symbols to refresh (all stored symbols + new listings, or the lab universe); the evaluator's label buckets;
how revised rows are handled (keep the latest value; note in the docstring that a revised report can carry a value
that was not known on its first availability date — a small, accepted look-ahead the store cannot avoid).
