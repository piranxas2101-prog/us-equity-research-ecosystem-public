# CLAUDE.md

US Equity Research Ecosystem — local, evidence-first research for US-listed symbols with a multi-agent pipeline and an explicitly separate, paper-only execution path. Owner: the project owner (Greek-speaking; reply in Greek).

## Working model

- Everything runs on the owner's Windows machine. Claude helps design, edit, test and review; the owner runs the long pipelines and all trading workflows.
- Commit and push finished, tested changes to `main` automatically (owner's standing instruction, 2026-10-01); skip when the owner says not to. Never force-push.
- Public mirror (owner's decision 2026-10-22): after every push to the private `main`, run `.\.venv-next\Scripts\python.exe publish_public.py --push`. It publishes one clean snapshot commit to `us-equity-research-ecosystem-public` (owner's name and private links rewritten, no private history, blocked on personal markers or gitleaks findings). Never change repository visibility.
- Do not start full-research runs, background daemons, Slack gateways or any `start_*` / `run_*` / `resume_*` launcher without asking — they run for hours and hit rate-limited providers.
- Never run or modify behavior of anything that talks to Alpaca (`alpaca_*.py`, `start_trader_*`, `thymios_order_intent.py`, `koulis_risk_gate.py`) without explicit approval. Paper trading is started by the owner: manually, or by the owner-registered Mon-Fri task "Ecosystem Preopen Check" running `start_trader_afternoon_session.ps1` (owner's decision 2026-10-13; paper account, launcher's default limits).
- Scheduled tasks: "Ecosystem Nightly Research" (01:30 in summer, 00:30 in winter: the task keeps a fixed UTC offset; `docs/NIGHTLY_RUNBOOK.md`) and "Ecosystem Preopen Check" (Mon-Fri 15:00 Athens, the script waits for 09:00 New York so the clock changes of Europe and the US never move it past the open; `start_trader_afternoon_session.ps1`: pre-open check, paper orders at 09:35 New York, session report after the close) both wake the computer; the computer is kept awake only while there is work: after the nightly run, after the afternoon session's report, when the afternoon has nothing to trade, or after an error (always notified), `hibernate_if_idle.ps1` hibernates it if idle 15 min on mains power (switches `power.hibernate_after_nightly` / `power.hibernate_after_afternoon` in scanner_config.json). A third task, "Ecosystem Results Reading" (Mon-Fri 14:30 Athens, wakes the computer, `results_today.py preopen`; registered 2026-12-26 with the owner's yes), waits for 08:40 New York, ends by 08:50 and sends no order. PowerShell launchers call native programs only through `Invoke-Logged` (stderr must not end a Windows PowerShell 5.1 script; `tests/test_powershell_native_calls.py`).
- Never read or print `.env`. Credentials come from `.env` (template: `.env.example`).

## Commands

Use the locked runtime `.venv-next` (Python 3.12):

```powershell
.\.venv-next\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"   # full test suite
.\.venv-next\Scripts\python.exe -m unittest tests.test_<module>               # one test module
.\.venv-next\Scripts\python.exe agent_assimilation.py verify --contract ecosystem_theory_contract.json --reports-dir docs/agent_reports
.\.venv-next\Scripts\python.exe agent_personality_practical_exam.py
.\run_py.cmd <script.py> ...                                                  # launcher wrapper
.\build_demo.ps1                                                              # rebuild local HTML dashboards from saved runs
.\.venv-next\Scripts\python.exe daily_pipeline.py plan --full-market         # research-only Python runner: show the steps, run nothing
.\.venv-next\Scripts\python.exe daily_pipeline.py run --resume <run_id>       # continue a failed run from the failed step (its own saved options)
.\run_full_research_control_plane.ps1 -ResumeRunId <run_id>                   # same for a failed nightly: also its guards, after-run steps and pointer (a direct resume of it is refused)
.\.venv-next\Scripts\python.exe shadow_replay.py --variant shadow_variants/<file>.json  # test a trader variant on archived runs (read-only)
.\.venv-next\Scripts\python.exe filing_llm_extractor.py run --limit 5         # local-Ollama evidence pilot on cached 10-Ks (model in filing_llm_extraction_config.json)
.\.venv-next\Scripts\python.exe filing_llm_extractor.py review                # review CSV/MD under output/
.\start_control_center.ps1                                                    # Κέντρο Ελέγχου at http://127.0.0.1:8770 (localhost only)
.\.venv-next\Scripts\python.exe pending_board.py show|write <desk> <file.json>  # each desk's open items (data/pending_board), shown on the Control Center page Εκκρεμότητες (owner 2026-12-28)
.\start_full_research_with_notify.ps1                                         # research-only full run in background, notifies on end or failure
.\.venv-next\Scripts\python.exe -m research_registry.classification_reassessment [--apply]  # multi-source classification reassessment
.\.venv-next\Scripts\python.exe -m research_registry.sec_evidence_refresh plan|run|preview  # SEC code, type and filing list for companies without a record (at most 200 requests; `run` feeds the next nightly reassessment: ask first; nightly switch `universe.sec_evidence_refresh`, on since 2026-12-28)
.\.venv-next\Scripts\python.exe -m research_registry.instrument_links build   # link warrants/preferreds/units/rights to their issuer (rerun after a universe build)
.\.venv-next\Scripts\python.exe -m research_registry.sec_filing_index sync    # read missing days of the SEC daily form index (also run by the universe preparation)
.\.venv-next\Scripts\python.exe companyfacts_cache.py status|shadow           # SEC companyfacts store; mode in scanner_config (off/populate/reuse)
.\.venv-next\Scripts\python.exe retention.py [auto --dry-run]               # disk retention report; `auto` runs after a finished nightly and removes only copies archived in output/runs (owner 2026-12-15)
.\.venv-next\Scripts\python.exe run_archive_compression.py [--dry-run]     # output/runs stored compressed by Windows, same bytes and hashes; runs after a finished nightly (owner 2026-12-15)
.\.venv-next\Scripts\python.exe pack_market_intel.py                       # prepare the compressed copy of market_intel.db, then `compact_market_intel.py swap` (planned 2026-12-19, RULES_REVIEW)
.\.venv-next\Scripts\python.exe run_performance_log.py backfill|record --run-id <id>  # per-run performance history: output/run_performance_history.csv (+ .md), written at the end of every run
.\.venv-next\Scripts\python.exe exit_lab.py --horizon-curve                 # evidence for the agents' holding horizons (output/strategy_lab/horizon_curve_latest.json, read-only, ~5 min)
.\.venv-next\Scripts\python.exe fundamental_lab.py [--paper-positions]      # fundamental rules + factors point in time (output/strategy_lab/fundamental_factors_latest.md, read-only; docs/FUNDAMENTAL_FACTORS_PLAN.md)
.\.venv-next\Scripts\python.exe petros_model_lab.py                      # five-year test of Petros's fundamental-only model (judged 2026-12-29: failed, RULES_REVIEW s.54; read-only, ~7 min)
.\.venv-next\Scripts\python.exe tier_beta_check.py                       # Giannis tiers: SPY vs beta-adjusted outcomes (output/strategy_lab/giannis_tier_beta_latest.md, read-only, ~5 min)
.\.venv-next\Scripts\python.exe insider_transactions.py sync|build|daily|status   # Form 4 open-market trades: SEC quarterly data sets + daily filings (cache/sec_insider; needs SEC_USER_AGENT; nightly in the universe preparation); fundamental_lab + Giannis shadow tag
.\.venv-next\Scripts\python.exe flip_shadow.py                            # the opposite position after a direction flip, in shadow (output/paper_learning/flip_shadow_latest.md)
.\.venv-next\Scripts\python.exe reentry_shadow.py                         # buying back after a held position's stop, in shadow (owner 2026-12-02; output/paper_learning/reentry_shadow_latest.md, RULES_REVIEW s.16)
.\.venv-next\Scripts\python.exe jarvis_coder.py status|run|review <attempt> --verdict pass|fixed|reject|merge <attempt>  # coder pilot (owner 2026-12-03): Jarvis writes, Claude reviews, the owner says yes
.\.venv-next\Scripts\python.exe news_watch.py --label manual           # headlines for held positions + candidates (Yahoo feed, read-only; output/news_watch_latest.md; nightly + pre-open)
.\.venv-next\Scripts\python.exe results_today.py morning|preopen      # what held + proposed companies announced, read from their own release, in shadow (owner 2026-12-23; opens SEC pages; docs/JARVIS_RESULTS_DUTY.md)
.\.venv-next\Scripts\python.exe finra_confirm_test.py freeze|status|calibrate|judge  # FINRA confirmatory test (RULES_REVIEW s.15): Jarvis runs freeze, one verdict after 2028-07; 2018-2021 variant: finra_confirm_history.py
.\.venv-next\Scripts\python.exe insider_confirm_test.py freeze|status|calibrate|judge  # insider-buying confirmatory test (RULES_REVIEW s.56): months 2027-01..2028-12, one verdict after 2029-03
.\.venv-next\Scripts\python.exe market_state.py [--rebuild]                 # the state of the market: reading, Greek paragraph, evidence Koulis uses (owner 2026-11-04)
.\.venv-next\Scripts\python.exe price_history_repair.py                 # price store: stocks with mixed split bases, dry run (RULES_REVIEW s.49); `--apply` replaces files: owner's yes
.\.venv-next\Scripts\python.exe volume_basis_lab.py evaluate               # T3: Miltos's volume basis on stored bars (judged 2026-12-15, no difference; `download` reads Alpaca market data: ask first)
.\.venv-next\Scripts\python.exe jarvis.py after-nightly|after-session [--today YYYY-MM-DD]  # Jarvis pass (run by the launchers at their end): output/jarvis/report_<day>.md, Control Center -> Jarvis
.\.venv-next\Scripts\python.exe debate_shadow.py run|evaluate                # debate shadow (RULES_REVIEW s.12): run --morning is started by Jarvis after the nightly (every candidate); evaluate runs via Jarvis
```

`.venv-next` is built from the standalone python.org 3.12 in `%LOCALAPPDATA%\Programs\Python\Python312` (no dependency on any Codex runtime).

Supported runtime is **Python 3.12** (the only dependency lock is `requirements-windows-py312.lock`; SETUP.md and the preflight require 3.12; `.venv-next` is 3.12). 3.11 is not supported.

CI (`.github/workflows/ci.yml`) runs on Windows with Python 3.12: `compileall` over the tree, `py_compile` on core modules, the assimilation verify and personality exam above, then the unit tests; a separate ubuntu `lint` job runs pinned ruff; plus `pip-audit` on the lock and `zizmor` on workflows. PowerShell launcher changes must pass the PowerShell parser.

## Architecture

Flow: sources → identity/evidence registry → **Babis** (discovery, classification, routing) → sector context (`sector_agents/`, 12 sector sub-agents) → **Giannis** (deterministic fundamental scoring) → **Petros** (synthesis, deterministic valuation) → frozen, hashed Fundamental Research Packet → traders **Yankos** (short-horizon) and **Periklis** (swing) → **Sokratis** (teaches traders only; since 2026-11-30 also writes daily proposals per candidate, proposal only: nothing reads them, `sokratis_suggestions.py`) → control team **Miltos** (15Min entry confirmation), **Koulis** (portfolio risk gate), **Thymios** (intent contract validation) → separate Alpaca paper service. **Jarvis** (operator, owner 2026-11-15) runs at the end of the nightly and of the afternoon session: health, due re-checks, loss rules as shadow lessons, proposals for the owner's yes/no/later, daily report and a Control Center page with a local-Ollama chat; it decides nothing (design: `docs/superpowers/specs/2026-11-15-jarvis-design.md`).

Details: `README.md`, `PIPELINE_OVERVIEW.md`, `ADVANCED_USAGE.md`, `docs/` (learning control plane, personality system, playbook framework, technical research lab, unknown-data architecture, security).

## Invariants — do not break

- Unknown stays unknown: a missing value is never silently treated as zero or a default. Preserve explicit unknown fields and evidence-gap reporting.
- Research packets and run manifests are immutable and hashed; don't mutate them after freezing.
- Agents keep their documented responsibilities (see role table in `PIPELINE_OVERVIEW.md`). Personality never changes evidence, scoring, risk limits, authority or execution eligibility.
- Learning is candidate → shadow → champion with **manual** promotion. New lessons go straight to shadow (owner 2026-12-07, RULES_REVIEW section 24, replacing the 2026-11-18 "new lessons wait"); one waits as a candidate only when the owner moves it back (still taught, marked as waiting). A measurement period's experiments stay the pre-registered ones in `period_experiments.json` (section 14), chosen by the owner. In shadow a lesson is followed out of sample and taught by Sokratis, never changing active scores, policies, limits or orders; accepting one stays the owner's call. Exception (owner 2026-11-30, "the final decision is the trader's; this way they acquire character"): each trader reads Sokratis's daily proposals and follows one by himself once it has proved right on his own ideas under the pre-registered test in `trader_advice.py` (out of sample, 5-session shadow hold, >= 10 sessions, effect >= 0.5 points, Holm); following can only skip an entry, rank it higher, keep one idea per strategy a day or plan the hold within the playbook (never a same-day close for a swing long) - never open a position, loosen a limit or bypass Koulis or Miltos. Rehearsal until 2026-12-18 (written and measured, nothing reads it); live from 2026-12-21, wired into the traders' code with Claude after period P1 (Jarvis check `trader_advice_live`).
- Risk tiers for Jarvis's own changes (owner 2026-11-17, after OpenJarvis's risk tiers): a fixed table in `jarvis_tiers.py`, never a model, gives each change a tier. AUTO: only Jarvis's own chat settings, within fixed bounds, logged in the report and undone by a regression check. REVIEW: everything else - every lesson, check, debate verdict and run resume stays the owner's decision. The owner's approvals go through Jarvis (owner 2026-11-18): a "yes" on the Control Center page to a proposal that moves a lesson's status (e.g. a failed period experiment -> rejected) is carried out by Jarvis's next pass along the allowed transitions and listed in the report (`jarvis_decisions.py`); anything that changes code (making a lesson live, a period's pre-registration) is done with Claude, with tests. Nothing that touches scores, limits, strategies, orders or positions can ever be AUTO.
- Do not change agent thresholds, risk settings or promotion gates without a documented rationale and focused tests.
- Release freeze during a measurement period (owner 2026-11-18, ADR-002; P1 2026-11-23..2026-12-18): what reaches orders is listed in `release_manifest.json` and fingerprinted by `release_guard.py` (Jarvis snapshots it every pass, every ledger record carries its `release_id`, a change inside the period is a problem line in Jarvis's report). Inside the period change those files only for a bug fix or a stricter risk limit, say which in the commit message (the invariants check warns), and ask the owner for anything else. Research, reports, Jarvis and the Control Center change freely.
- Default/full-universe workflows must stay unable to submit orders.
- General note (owner 2026-11-07): the opposite position after a direction flip (a short closed by `thesis_direction_flip` becoming a long) is measured in shadow by `flip_shadow.py` and is meant to move into the main code at some point, once its cases pass the test in `docs/RULES_REVIEW.md` section 8. Until then it sends no order. When the verdict passes, raise it with the owner; moving it stays the owner's call.
- LLMs run only locally through Ollama (never Claude, Anthropic, OpenAI or any hosted model), never start the Ollama app (one exception, owner 2026-11-16: the Jarvis page in the Control Center starts the server, `ollama serve`, hidden on 127.0.0.1, when the owner asks Jarvis a question and Ollama is not running, and the debate shadow (RULES_REVIEW section 12) when Jarvis runs it in the morning after the nightly run; nothing else starts it), and never make decisions. Exception (owner 2026-11-16, docs/RULES_REVIEW.md section 12): a local LLM debate in the style of TradingAgents (bull/bear/risk) may write an *opinion* on every trade the traders propose for the day, in shadow, run by Jarvis in the morning after the nightly run (owner 2026-11-18: never during the session; safety stop 14:30 Athens): measured like every shadow lesson, it changes no order; only if it passes the section 8 test may it become a veto through Koulis, and turning the veto on stays the owner's call. An LLM never opens, sizes or closes a position. `filing_llm_extractor.py` produces quote-verified *candidate* evidence for human review; it writes no Sector Context Packets and nothing downstream reads it until promotion is explicitly decided. Coder pilot (owner 2026-12-03, `docs/superpowers/specs/2026-12-03-jarvis-coder-pilot-design.md`): Jarvis may write small pre-written tasks (`jarvis_coder_tasks.json`) with the local model, only in its own worktree/branch, only after the morning debate when Ollama already runs (it never starts Ollama), never to a forbidden file (`jarvis_coder.FORBIDDEN_PATTERNS` + the release manifest); nothing is merged until Claude reviewed it (`jarvis_coder.py review`) and the owner said yes on the Jarvis page (`jarvis_coder.py merge`, by Claude); `coder` is always REVIEW.

## Repo layout

- Root: agent modules (`<agent>_*.py`), pipeline/orchestration, provider adapters, JSON contracts/registries, PowerShell launchers.
- `tests/` deterministic unit & contract tests (fixtures in `tests/fixtures`).
- `strategy_library/`, `research_registry/`, `education/`, `intel/`, `dashboard_assets/`.
- Generated, git-ignored runtime state: `data/`, `cache/`, `logs/`, `models/`, `output/`. Read them for diagnosis; don't commit them.
