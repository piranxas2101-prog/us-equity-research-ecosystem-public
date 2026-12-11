# early_accumulation_swing: at most two new orders a day, from period P2 (design, 2026-12-11)

## Intent

The owner's decision, 2026-12-11: «Ναι, 2 τη μέρα από P2» and «Α, μόνο για το early_accumulation». The review
`docs/EARLY_ACCUMULATION_SWING_REVIEW_2026-12.md` found no edge for the strategy, live or over five years. On
2026-12-09 Koulis approved five of its longs in one session, four of them technology names with high or very high
volatility. The playbook's `weight` (1.3) cannot limit this: it only ranks the catalog's perspectives. Koulis's own
per-strategy limit can, but it is switched off because `paper_session.new_orders_limit` is "none".

## Goals, non-goals

- Goal: Koulis approves at most 2 new `early_accumulation_swing` intents a session, from period P2 (2026-12-21).
  He keeps the 2 with the best standing inside the strategy (`strategy_rank_pct`, the current selection).
- Goal: the ones left out keep the existing `portfolio_strategy_limit` reason. The ledger already records them as
  `koulis_left_out`, so they are still measured in shadow.
- Non-goal: no other strategy gets a cap. `new_orders_limit = "none"` keeps its meaning for everyone else.
- Non-goal: no change to held positions, size, notional, stops, exits, Miltos or Thymios. A swing long held for a
  week can still leave up to about ten open positions of the strategy. The cap counts new orders, not held ones.
- Anti-goal: a mistyped or unreadable cap must not stop the session or silently cap everything.

## Approaches considered

- **A. A cap for this playbook only, in config (chosen by the owner).** `paper_session.strategy_order_caps =
  {"early_accumulation_swing": 2}`. It holds even when the order limits are "none".
- B. Turn the per-strategy limit of 2 back on for every strategy. Rejected: it reverses "as many trades as they
  want" for every trader and cuts the trades of strategies measured in P2.
- C. Lower the playbook's `weight`. Rejected: it does not reach Koulis's selection.

## Design

- `koulis_risk_gate.strategy_order_caps(config)` reads `paper_session.strategy_order_caps`: playbook → positive
  integer. Entries that are not a positive integer (bool, 0, negative, text) are ignored, so they cap nothing.
  An unreadable config or a missing key caps nothing (same convention as `strategy_tiers.shadow_only`).
- `build_gate(..., strategy_caps=None)`: in the approval loop, a candidate whose playbook has a cap and whose
  (agent, playbook) count has reached it is blocked with `portfolio_strategy_limit`. This applies alongside the
  global `max_per_strategy` (the stricter of the two wins). `portfolio_limits.strategy_order_caps` records the caps
  used.
- `main()` passes `strategy_caps=strategy_order_caps()` after the "none" mode has set the global limits.
- `scanner_config.json`: `"strategy_order_caps": {"early_accumulation_swing": 2}`.
- Both files are in the release manifest. The change goes on branch `claude/momentum-long-pause-p2` and reaches
  `main` with the other P2 changes after P1 ends (Jarvis check `momentum_long_pause`, 2026-12-19).
- Documentation: RULES_REVIEW section 35, plus the review's section 8.

## Tests

- The cap leaves 2 of 4 early_accumulation candidates with no global limit. The 2 kept are the best by standing,
  and the rest get `portfolio_strategy_limit`.
- Another strategy with the same number of candidates is not capped.
- Reader: valid map read; invalid values ignored; missing key or unreadable file → {}.
- `scanner_config.json` carries `early_accumulation_swing: 2`.

## Left to the builder

The exact test fixtures, and the wording of the RULES_REVIEW section.
