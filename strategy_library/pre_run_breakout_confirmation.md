# pre_run_breakout_confirmation

What the code does, as read on 2026-12-12 (owner's decision, RULES_REVIEW section 36; evidence:
`docs/PRE_RUN_BREAKOUT_CONFIRMATION_REVIEW_2026-12.md`). The name promises a squeeze before a breakout; the code
does not read one. P2 (2026-12-21..2027-01-22) measures whether it should.

## Philosophy

- Validate that a name nearing a breakout still has enough structure to be early rather than late.
- In practice the long is a second `early_accumulation_swing` long: 100 of the 166 live candidates
  (2026-10-15..12-09) were the same, and 99% of the five-year signals carry early_accumulation's timing.
- The short has no rule of its own. It is the shared swing short score (`build_short_case`), exactly
  early_accumulation's short (125 of 125 live, 3,746 of 3,746 in the legacy lab).

## Setup Rules (long, `periklis_strategy_agent.pre_run_breakout_confirmation`)

A score built from many small parts. A candidate from 7.2, at least 0.35 above the short score.
- Common stock, low or medium risk, fresh filings.
- Timing: `pre_run_watch` +1.5, `early_accumulation` +1.0, `pullback_watch` +0.5.
- Position in the 20-day range 58-92%, in the 60-day range 34-85%.
- 20-day return 0-20%, RSI(14) 46-68, MACD histogram supportive.
- Volume at least 0.95x average (1.2x counts as strong).
- ATR at most 8.5%.
- Candles, net cash and FCF/OCF.
- No Bollinger width and no squeeze measure. The `pre_run_watch` bonus rewards a state that the volume, MACD and
  range terms then penalise: over five years only 22 of 1,869 signals with that timing became candidates.

## Disqualifiers

- The score loses its points when the move is already stretched: 20-day range position above 92, RSI outside
  46-68, 20-day return above 20%.
- Not common stock, a high-risk name, or stale filings.

## Entry, hold and exit

- Entry: until P2, Miltos's 15-minute confirmation (trigger, participation, momentum, holding now). The live trades
  entered in the afternoon (median 14:39 New York, +3.0% above the 09:35 price). From 2026-12-21 the swing longs
  enter at the open (section 33).
- Hold: a week (5 sessions, swing long, section 6), with `thesis_exit`: out at the next open once the nightly board
  rejects the playbook (`setup_gone`). Four of the six live week positions left that way, three at the first open.
- Short: shadow only from 2026-12-21 (section 27). Koulis sends no order; the candidates are still measured.

## Outcome Tracking (pre-registered for P2, section 36)

- **P2-PR1**: the fixed week with the plan's stop against today's `setup_gone` exit, on every long candidate,
  beta-adjusted too. In sample fixed minus thesis +0.74 [-0.22, +1.71] beta-adjusted (32 sessions).
- **P2-PR2**: the candidates with their own squeeze (tag `own_squeeze`: 20-day Bollinger width in the bottom 30%
  of the stock's own year, `feature_registry.bollinger_squeeze`) against the rest. Unknown width is in neither
  group. Five years: +0.54 [-0.37, +1.32] beta-adjusted against +0.06 for all signals.
- If neither passes in P2, the long goes to `research` too, since early_accumulation covers the same signals.
- Over five years neither side has an edge at any horizon: long +0.06 beta-adjusted at 5 sessions
  [-0.15, +0.39], short +0.04. None of 12 variants passed Holm.

## Analysis Template

- Volume confirmation: part of the score, not a gate.
- Range control: matters more than the distance from local lows.
- Squeeze: named but not measured (see P2-PR2).
- Fundamental improvement and sector wake-up: helpful, not required.
- Dilution or structural risk: should stay low.

## Source Basis

- Direct sources:
  - https://www.schwab.com/learn/story/ins-and-outs-swing-trade
  - https://www.schwab.com/learn/story/trading-stocks-with-macd
  - https://international.schwab.com/story/average-true-range-indicator-and-volatility
  - https://www.interactivebrokers.com/campus/trading-course/cme-building-a-trade-plan/
- Internal inference notes:
  - This is an internal synthesis of controlled breakout logic, not a verbatim external strategy.
  - The review of 2026-12 (`docs/PRE_RUN_BREAKOUT_CONFIRMATION_REVIEW_2026-12.md`) compares the code with the
    squeeze literature (Bollinger width at a low, then a range break); the literature's clean squeeze breakout gave
    no edge over 10,421 signals.
