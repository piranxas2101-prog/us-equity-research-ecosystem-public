# early_accumulation_swing daily cap Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Koulis approves at most 2 new `early_accumulation_swing` intents a session from period P2. No other
strategy changes.

**Architecture:** A config map `paper_session.strategy_order_caps` (playbook → positive int) is read by
`koulis_risk_gate.strategy_order_caps()`. It is passed to `build_gate(strategy_caps=...)`, which blocks a candidate
with the existing reason `portfolio_strategy_limit` once its (agent, playbook) has reached its cap. The cap applies
even when `new_orders_limit` is "none".

**Tech Stack:** Python 3.12, unittest (`.venv-next`).

**Spec:** `docs/superpowers/specs/2026-12-11-early-accumulation-daily-cap-design.md`

## Global Constraints

- Branch `claude/momentum-long-pause-p2` only. It reaches `main` after P1 (2026-12-18), never before. It is pushed
  to its own remote branch only.
- Cap value: `{"early_accumulation_swing": 2}`. Block reason: `portfolio_strategy_limit` (unchanged string).
- Invalid cap entries (bool, int ≤ 0, non-int) are ignored. A missing key or unreadable config → `{}`.
- No change to any other limit, to the selection order, sizes, Miltos, Thymios or exits.

## Review Focus

- `new_orders_limit = "none"` sets `max_per_strategy = 0`: the cap must still apply (test in Task 1).
- A cap and a global `max_per_strategy` together: the stricter one wins (test in Task 1).
- A candidate of a capped playbook blocked earlier for another reason (duplicate ticker, shadow-only) must not use
  up a slot (the counter only counts approvals; covered by placing the check in the approval loop).
- `True` as a cap value must not count as 1 (reader test in Task 1).

---

### Task 1: The cap in Koulis, the config entry, the record

**Files:**
- Modify: `koulis_risk_gate.py` (`build_gate` signature + approval loop + `portfolio_limits`; new reader;
  `main()`)
- Modify: `scanner_config.json` (`paper_session.strategy_order_caps`)
- Test: `tests/test_risk_gate.py`
- Docs: `docs/RULES_REVIEW.md` section 35

**Interfaces:**
- Produces: `strategy_order_caps(config: Path = SCANNER_CONFIG) -> dict[str, int]`;
  `build_gate(..., strategy_caps: dict[str, int] | None = None)`; `payload["portfolio_limits"]["strategy_order_caps"]`.

- [ ] **Step 1: Write the failing tests** in `tests/test_risk_gate.py`:
  - `test_strategy_order_cap_keeps_the_two_best_early_accumulation_with_no_global_limit`: 4 periklis
    `early_accumulation_swing` longs (scores 9.0, 8.8, 8.6, 8.4) and 4 `pre_run_breakout_confirmation` longs, with
    `max_total_orders=NO_LIMIT_ORDERS, max_per_strategy=0, max_total_notional=NO_LIMIT_NOTIONAL,
    strategy_caps={"early_accumulation_swing": 2}`. Expect: approved early_accumulation tickers == the two
    highest; 2 early_accumulation blocked with `portfolio_strategy_limit`; all 4 pre_run approved;
    `portfolio_limits["strategy_order_caps"] == {"early_accumulation_swing": 2}`.
  - `test_strategy_order_cap_and_global_limit_the_stricter_wins`: cap 2 and `max_per_strategy=1` → 1 approved.
  - `test_strategy_order_caps_reader`: a temporary config with
    `{"paper_session": {"strategy_order_caps": {"a": 2, "b": 0, "c": -1, "d": true, "e": "2", "f": 1.5}}}` →
    `{"a": 2}`. Missing key → `{}`. Missing file → `{}`.
  - `test_scanner_config_caps_early_accumulation_at_two`: `strategy_order_caps()` on the repo config contains
    `early_accumulation_swing: 2`, and only that key.

- [ ] **Step 2: Run, expect FAIL** (`strategy_caps` unexpected keyword / no `strategy_order_caps`):
  `.\.venv-next\Scripts\python.exe -m unittest tests.test_risk_gate`

- [ ] **Step 3: Implement.** Reader next to `new_orders_limit_mode`, following the same try/except. In the loop, after
  the global `portfolio_strategy_limit` check: `cap = caps.get(item["playbook_name"])` and block when
  `cap is not None and per_strategy.get(strategy_key, 0) >= cap`. Record `dict(caps)` in `portfolio_limits`. In
  `main()`, pass `strategy_caps=strategy_order_caps()`. Add the config entry with a comment-free key (JSON).

- [ ] **Step 4: Run the module, then the full suite and the release guard:**
  `.\.venv-next\Scripts\python.exe -m unittest tests.test_risk_gate tests.test_release_guard tests.test_strategy_tiers`
  then `.\.venv-next\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`. Expected: OK.

- [ ] **Step 5: RULES_REVIEW section 35** (owner's words, why, what changes, from 2026-12-21, test name), then the
  `invariants` skill, then commit on `claude/momentum-long-pause-p2` ("stricter risk limit" in the message) and
  push that branch.
