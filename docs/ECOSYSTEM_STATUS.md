# Ecosystem status

This page records the current operating state of the local US-equity research ecosystem as of 2026-12-07. It covers research and paper-trading controls; it does not establish investment performance or authorize live trading. Detailed decisions live in [RULES_REVIEW](RULES_REVIEW.md) and the [ADRs](adr/).

## Where we are now

- **Measurement period P1 (2026-11-23 to 2026-12-18), release freeze.** Everything that decides which trade opens, how big and when it closes is listed in [`release_manifest.json`](../release_manifest.json) and fingerprinted by `release_guard.py` ([ADR-002](adr/ADR-002-operating-model.md)). Inside the period those files change only for a bug fix or a stricter risk limit. Research, reports, Jarvis and the Control Center change freely.
- **Pre-registered experiments.** Six tests (E1a, E1b, E2-E5) in [`period_experiments.json`](../period_experiments.json), judged with Holm over all six (RULES_REVIEW section 14).
- **Daily operation.** "Ecosystem Nightly Research" (01:30) runs the research pipeline; "Ecosystem Preopen Check" (Mon-Fri, waits for 09:00 New York) runs the pre-open check, paper orders at 09:35 New York and the session report after the close. Both are started by the owner's scheduled tasks on the paper account.
- **Jarvis** (operator, since 2026-11-15) runs at the end of both: health checks, due re-checks, shadow verdicts, proposals for the owner's yes/no/later and the daily report on the Control Center page. It decides nothing that touches scores, limits, strategies, orders or positions.

## Next dated steps

| Date | Step |
| --- | --- |
| 2026-12-18 | P1 ends; experiments are judged on the pre-registered test. |
| 2026-12-19 | Jarvis raises `trader_advice_live`. |
| 2026-12-21 | Sokratis's proposals become readable by the traders (`trader_advice.py`), wired into the traders' code with Claude after P1, only for proposals that passed the pre-registered test. |

## Implemented architecture

- **Universe and routing:** Babis catalogs the full US-listed universe, separates operating companies from funds, warrants and other instruments (linked to their issuer), and routes each symbol to its lane.
- **Fundamental research:** 12 sector sub-agents feed Giannis's deterministic scoring and Petros's synthesis and valuation. Unknown values stay explicitly unknown. SEC companyfacts, Form 4 insider trades, FINRA short interest and OpenBB 5 data feed the research side.
- **Traders and teaching:** Yankos (short horizon) and Periklis (swing) keep separate playbooks with strategy tiers. Sokratis teaches the traders and writes daily proposals per candidate (rehearsal until 2026-12-18).
- **Control team:** Miltos confirms entries on 15-minute bars, Koulis applies portfolio risk limits, Thymios validates order intents. Broker submission is a separate, paper-only service. Default and full-universe workflows cannot submit orders.
- **Learning:** candidate, shadow, champion with manual promotion. Since 2026-12-07 new lessons go straight to shadow (RULES_REVIEW section 24). Shadows running now include the direction flip, re-entry after a stop, profit lock, Giannis v2, Petros's gate, the debate shadow and the stop shadow; each verdict reaches the owner through Jarvis.
- **Local LLMs only:** Ollama on the owner's machine, never a hosted model. They write opinions and candidate evidence in shadow and never open, size or close a position. The Jarvis coder pilot (since 2026-12-03) writes small pre-written tasks in its own branch; nothing merges without Claude's review and the owner's yes.
- **Reproducibility and security:** frozen, hashed research packets and run manifests, receipts, evidence gaps, CI on Windows with Python 3.12, ruff, pip-audit and zizmor, and a public mirror published by `publish_public.py`.

See the [pipeline overview](../PIPELINE_OVERVIEW.md), [how Jarvis works](JARVIS_HOW_IT_WORKS.md), [paper learning](PAPER_LEARNING.md) and [security readiness](SECURITY_AND_OPENCLAW_READINESS.md).

## Validation boundaries

- Paper results are evidence, not proof. ADR-002 recorded on 2026-11-18 that no signal had yet shown a stable edge over SPY; P1 exists to measure one fixed release.
- Shadow lessons and LLM opinions change no active score, limit or order until the owner promotes them.
- Provider quotas, unsupported instruments and unavailable facts remain explicit in receipts instead of being replaced with assumed values.
- Per-run figures (symbols processed, routes, blocked analyses, step times) are kept locally in `output/run_performance_history.md`, written at the end of every run.

## History

The first verified full-catalog run, `full_research_20260924_134838`, processed 13,241 US-listed symbols (5,494 company routes, 7,747 instrument observation routes, 0 stage-1 technical errors). September 20 reviews are kept under [archive/runs](archive/runs/) for audit context; they describe older universes and are not the current state.

Runtime data under `data/`, `output/`, `logs/`, `cache/`, `models/`, virtual environments and `.env` stays local and is excluded from Git.
