# Rules review: technical analysis first, then the fundamental side

Owner's note, 2026-10-24 (after the AMSF short of 10/23): **the ecosystem's rules have to be fixed - first the
technical analysis, then the fundamental analysis.** This file keeps the list; each item is closed with evidence
(labs, the paper ledger, shadow records) and a focused test, and threshold changes only with the owner's approval.

## 1. Technical analysis (first)

| # | Finding | State |
|---|---|---|
| T1 | Miltos confirmed entries on the IEX feed alone (2-3% of the volume): AMSF's "break" of 2 cents on 413 shares did not exist on the consolidated tape. | **Done 2026-10-24**: completed SIP 15-minute bars (`entry_confirmation_rules.py`). |
| T2 | The confirmation was only "close beyond the previous bar in the trade's colour": no volume, no momentum, no look at the candle being entered (AMSF filled inside a green candle with the hour's largest volume, RSI(14) 15m at 51). | **Done 2026-10-24** with starting values: volume >= 1.0x the 20-bar average, RSI(14) 15m below/above 50, real-time price not reclaimed and no surge against the trade (IEX minutes). To measure on the ledger. |
| T3 | The volume average of the last 20 bars mixes the opening and closing spikes with midday: a midday break rarely reaches 1.0x. | **Measured 2026-10-24, basis unchanged**: replay of 361 records of the 7 paper sessions - last 20 bars >= 1.0x: 87 entered, +0.30%, 60% won; same 15-minute slot of 20 sessions >= 1.0x: 114, +0.08%, 50%; no volume check: 192, +0.06%, 48%; all 95% day-bootstrap intervals span zero and each other. The live basis stays "last 20 bars" (now regular-session bars only); both ratios are recorded on every confirmation. **Judged 2026-12-15 (`volume_basis_lab.py`, method approved by the owner before the result): no clear difference, the basis stays "last 20 bars".** 35 new sessions, 5,416 of 5,579 records known, only what Miltos still judges after 12-21: same slot minus last bars +0.0003 points a record, 95% [-0.0155, +0.0168]; 1,516 decisions change, -0.005 points each (0.25 was asked); approvals -0.007. Described only: the mean excess over SPY of an entry is about zero with either basis (-0.04) and with no volume check (-0.02, 74% more entries than live). "Still holding" and the IEX candle are not replayed. |
| T4 | The daily strategies of the lab (rsi2, gap_fade, gap_continuation, momentum_12_1, high_52w_breakout, volatility_compression_breakout) were not in the playbook catalog: no trade plan, no agent horizon, and their shorts skipped the global SHORT contract that blocked every catalog short (shortability, borrow carry and squeeze risk were never known). | **Done 2026-10-24 (owner's choice B)**: in the catalog and both portfolios; the gates are resolved before each session from the broker (shortable, easy to borrow) and short interest/float (Giannis, yfinance cache, yfinance for the day's short candidates): `alpaca_short_gate_data.py`, resolution checked by Koulis (correction 2026-12-13, code review of the agent reviews: Thymios checks the SHORT gates only on the `agent_suggestion` sizing path, which is not live; on the live `default` path Koulis alone checks them). On the 10/23 candidates 70 of 99 shorts pass, 29 stay blocked (25 squeeze risk or unknown, 9 not shortable or hard to borrow). Thresholds to measure: short interest < 20% of float, float >= 20M shares. |
| T5 | Strategies with no stable edge at any horizon (rsi2 short and others) kept trading. | **Done 2026-10-26 (owner's choice 3)**: three tiers (`strategy_tiers.py`, docs/T5_STRATEGY_EVIDENCE_2026-10-24.md). Horizon: stable edge, held for the agent's horizon. Same-day measured: no edge, judged after 30 trades in 20 sessions against the same strategy's candidates without an order (proposal only). Shadow only: gap_continuation long, mean_reversion_overextension long, gap_fade long (worse than a random entry within days) - recorded, never placed. |
| T6 | Confirmation sees bars 16-31 minutes late (free SIP is 15 minutes delayed). Measured on the 48 Miltos entries of 10/26: median 22 minutes after the trigger candle closed, fill on average 0.45% worse than that close (worse in 43). | **Done 2026-11-03** (owner, after the month-end review below): the trigger passes when either feed shows the break (`entry_confirmation_rules.TRIGGER_SOURCE = "iex_or_sip"`; "still holding" then runs from the IEX candle; a thin IEX candle leaves SIP alone deciding). Shadow from 2026-10-27 (owner's option 2): every confirmation also judges the trigger on 15-minute candles built from the free plan's real-time IEX minutes (`entry_confirmation_rules.iex_trigger`, candles with fewer than 5 traded minutes stay unknown) and writes it beside the SIP decision to `output/paper_session/iex_trigger_shadow_<date>.jsonl`; participation and RSI stay on SIP; nothing decides on it. A replay of 12 entries of 10/26: on liquid names IEX fired 27-50 minutes earlier at 0.4-2.3% better prices; on thin names it could not judge. A paid real-time SIP feed stays the alternative. |
| T7 | The session report showed only Miltos's last cycle ("entered 0" on 10/23 and 10/26, when Miltos had entered AMSF and all 48 entries of 10/26), no strategy per position, no held positions, and one line per Koulis approval. | **Done 2026-10-26**: the whole day - every entry with strategy, tier, New York time and who placed it; what kept the waiting entries out; results per strategy and tier; the held positions with result, sessions held, stop and expiry; Koulis as a summary (`paper_session_report.py`, schema v2). |
| T8 | Intraday evidence for horizons shorter than a session: the horizon curve is built on daily bars. | **Done 2026-10-27** (`intraday_lab.py`, 4333 signals of the last year, 1311 tests, FDR q 0.10, paired with a random day of the same stock): (A) no strategy has an edge under one session, so no sub-session horizon (owner's choice A); support_bounce_swing long's edge is strongest from the open (+0.62% to the close from 09:30, +0.51% from 10:00). Three shorts (early_accumulation, controlled_breakout, pre_run_breakout) are worse than random when entered 10:00-11:00 for hours, but all three have a 60-session edge on the horizon curve (+3.7 to +3.9%), so they were **not** made shadow-only (owner chose B1 on 2026-10-27: they stay as they are, C1 measures their wait). (C1) the session report measures Miltos's wait: price at 09:35 New York against every Miltos fill, and the 09:35-to-close move of the entries that never entered (`paper_session_report.py`, report only). The hour of entry for all strategies together differs from random by -0.02 to +0.07%: no time-of-day rule. |

## 2. Fundamental analysis (after)

| # | Finding | State |
|---|---|---|
| F1 | Negative forward P/E rule (LAES report, 2026-10-22). | **Done 2026-11-03**: the lab (section 4) confirms negative fails (-4.86% against P/E 0-35, 0/6 years) and supports the 35 line; no change. |
| F2 | Foreign issuers: 6-K reading and coverage beyond the shortlist. | **Done** (`press_release_reader.py` reads 8-K 2.02 and 6-K of every listed company); unanchored reads stay `pr_verified=no` by design. |
| F3 | Giannis's sensitivity to filing recency; bank revenue definition; empty sector layer (analysis 2026-09-29). | **Done**: periodic-report freshness (2026-10-01, supported by the lab: 101-200 days -0.73%), bank revenue proxy (docs/BANK_REVENUE_PROXY.md), sector evidence tiers from SEC text (2026-10-06). Owner 2026-11-03 after the lab: Babis judges the rules SEC-first (`pipeline.babis_sec_first`, prefetch coverage 100%; Giannis already did) and debt/equity <= 150 keeps being measured with weight 0 (no edge). |
| F5 | Held positions are not protected from results gaps: the pre-open check judges new entries only, so GOOGL (10/29) gapped 10.5% through its stop on earnings. | **Done 2026-11-03** (owner agreed to all three after the results lab, section 5): `results_calendar.py` every night; the three legacy shorts that lose through results close 3 sessions before the expected report (multi-day monitor, `results_ahead`) and Koulis does not open them inside that window; the expected results date resolves `catalyst_timing` for the shorts that gain through results (`RESULTS_CATALYST`: momentum_12_1, gap_fade, mean_reversion_overextension - of these only mean_reversion_overextension declares the gate). Every other position sits through results. |
| F4 | Fundamental thesis checks for held positions (risk High, Giannis down 1.0) are starting values from `thesis_exit.py`. | Open, **measured since 2026-11-15**: `stop_shadow.py` sets every `thesis_fundamentals_weaker` (and `thesis_setup_gone`, `thesis_direction_flip`, `market_shock`, `results_ahead`) exit against the same position held on under the live stop, on whole windows only (≥30 positions from ≥10 entry days); `output/paper_learning/stop_shadow_latest.md`. First read: 6 `thesis_fundamentals_weaker` exits, none with a whole window yet. Decide once the verdict is judged. |

## 3. Month-end review, 2026-11-03 (sessions 10/27-11/02)

Five sessions, the first with positions held for days, in a falling market (SPY -1.77% on 10/30, -0.48% on 11/02
close to close). Evidence, not proof.

* **Miltos's wait (C1).** 106 Miltos entries paid on average 1.52% against the 09:35 price; from 09:35 to the
  close they moved +1.34% in their direction, so entry to close -0.19%. The 275 that never entered moved -0.71%.
  Entering all 381 at 09:35 would have given -0.14%: the wait gives the same result with 3.5 times fewer positions.
  The selection is real; the late entry eats it - hence T6.
* **T6 IEX shadow.** See T6 above: decided 2026-11-03.
* **Held positions.** 26 closed on the widening stop (-5.8%; after the exit they moved a further -0.45% by 11/02, so
  the stops did not cost), 24 on the market shock (-1.17%; by 11/02 they rose +2.28%, 19 of 24 better held), 7 on a
  broken thesis (+3.3%). The shock of 10/30 was a borderline one: SPY was -1.96% at 15:45 New York against a 1.85%
  limit (2 x ATR(14)) and closed -1.77% - the lab, judging the close, would not have counted it; Yankos bought six of
  the names again on 11/02. **Owner's decision: no change** - one event against five years (+0.39 points per quarter
  hold); keep measuring. Stops exit close to their level except results gaps (GOOGL 10.5% beyond) - F5.
* **Same-day strategies.** 67 closed, -0.30%, 30 won: in line with T8 (no edge under one session).
* **"possibly delisted" in the pre-open log.** Yahoo's request limit on 1-minute pre-market bars (the code asks
  Alpaca IEX first, then Yahoo, and retries); 154 of 238 symbols had a pre-market price on 11/02, the rest stay
  unknown. No change.

## 4. Fundamental rules lab, 2026-11-03 (F1, F3)

`fundamental_lab.py` (research only): the eight rules of `scanner_config.json` replayed point in time on the
stored SEC companyfacts (only facts filed by each month's first session) and five years of daily prices; 5,259
companies, 280,595 observations, 2021-11 to 2026-10; excess = forward return minus that day's median of all
companies, clipped to the day's 1st-99th percentile; spreads averaged over dates, 95% month-block bootstrap.
Report: `output/strategy_lab/fundamental_rules_latest.md`. Forward P/E has no history: trailing P/E stands in.
Survivorship: today's companies only.

Pass against fail, 60 sessions (spread %, 95% interval, years better):

| rule | spread | 95% | years |
|---|---|---|---|
| forward P/E <= 35 (trailing) | +4.27 | 1.60 / 6.18 | 6/6 |
| roe >= 12% | +2.42 | 0.68 / 3.71 | 6/6 |
| current ratio >= 1 | +2.22 | 0.52 / 4.11 | 4/6 |
| earnings growth >= 5% | +2.15 | 1.27 / 2.82 | 6/6 |
| profit margin >= 10% | +1.84 | -0.01 / 3.22 | 6/6 |
| revenue growth >= 5% | +1.22 | 0.53 / 1.98 | 4/6 |
| gross margin >= 30% | +0.84 | -0.42 / 2.32 | 4/6 (64% unknown on SEC) |
| debt/equity <= 150 | **-0.91** | -1.75 / 0.04 | 2/6 |

* The score works: weights passed >= 70% against < 40% gives +3.88% over 60 sessions (2.15 / 5.34, 6/6 years),
  rising through the five score buckets.
* **F1:** a negative P/E (losses) does worse than a P/E of 0-35 (-4.86%, 0/6 years): the owner's rule of
  2026-10-22 (negative fails) is confirmed. Above 35 the excess falls gradually (35-50 +2.9%, 50-100 +2.0%) and
  turns negative above 100 (-2.0%): 35 is a reasonable line.
* **Debt/equity <= 150 has no edge** (SEC gives long-term debt only, 47% unknown).
* Revenue growth above ~60% and current ratio above ~8.6 do worse than the middle (deciles).
* **F3:** a company whose last 10-Q/10-K is 101-200 days old does worse (-0.73% at 60 sessions against +1.4 to
  +1.6% for 0-100 days): the stale-report penalty of 2026-10-01 (135 days) has support.

## 5. Results lab, 2026-11-03 (F5)

`results_lab.py` (research only), on the results journal (`data/earnings_journal.db`: 77,098 periodic reports of
5,095 companies, five years) and the strategy lab's signals. Report: `output/strategy_lab/results_lab_latest.md`.

* **Calendar:** "the same report a year earlier + 52 weeks" lands within 7 days of the real filing in 89% of
  60,788 cases (95% within 14, 10%-90% error -5 to +7 days; "last report + 13 weeks" only 38% within 7). The
  next results date can be estimated from SEC data alone.
* **Risk of a report:** the results window (close two sessions before the filing day -> close of the session
  after it) moves a stock 7.1% on average against SPY; 25% of reports cost a long more than 5%, 12% more than 10%.
* **Sitting through results, 60-session hold, in the trade's direction minus SPY** (what stepping aside saves or
  gives up):

| strategy, side | mean % | 95% | below -10% |
|---|---|---|---|
| support_bounce_swing long (Yankos, held 60) | **+0.96** | 0.51 / 1.39 | 5.5% |
| momentum_12_1 short (Periklis, held 10) | **+1.09** | 0.47 / 1.67 | 12.6% |
| gap_continuation short (held 20) | +0.48 | -0.08 / 1.12 | 11.5% |
| controlled_breakout_swing short (held 60) | **-1.30** | -2.25 / -0.48 | 18.5% |
| early_accumulation_swing short | **-1.25** | -2.16 / -0.42 | 18.1% |
| pre_run_breakout_confirmation short | **-1.25** | -2.16 / -0.42 | 18.1% |
| momentum_12_1 long, rsi2, failed breakdown, 52w high | about 0 | spans 0 | 7-12% |

  The legacy shorts share the same signal days (identical rows), so the last three are one finding, not three.
  No blanket "out before results": the main held long (support_bounce) and the momentum short gain through
  results on average - GOOGL's -13% was the 5.5% tail. The legacy shorts lose through results.
* **Owner's decisions 2026-11-03 (all three):** the calendar runs every night after the results journal
  (`results_calendar.py` -> `output/results_calendar_latest.json`, archived with the run); `STEP_ASIDE`
  (controlled_breakout_swing, early_accumulation_swing, pre_run_breakout_confirmation shorts) closes 3 sessions
  before the expected report or while it is up to 14 days overdue, and Koulis blocks a new one inside that window
  (`results_ahead`) so it is not opened only to be closed; `RESULTS_CATALYST` dates the catalyst gate. An unknown,
  stale (> 4 days) or long-overdue estimate decides nothing.
* **Correction the same day:** results are announced before the periodic report is filed - for 10-Qs about a day
  (93% of 216 checked against the 8-K 2.02 of October 2026), for 10-Ks up to weeks (PTC: announced in early
  November, 10-K on 2025-11-21). The local 8-K index starts in May 2026, too late to date last year's announcements,
  so the calendar gives a results window: it opens 5 days before the expected filing for a quarterly report and
  28 days before it for an annual one, and the step-aside works from the window's opening. Share classes share
  their company's calendar (GOOGL had none: the journal files Alphabet under GOOG). The lab's results window
  (2 sessions before the filing) misses part of the annual-report reactions; its quarterly findings stand.
* **SEC results releases (owner 2026-11-03, "do the dates from the SEC too"):** `sec_results_releases.py` reads
  every company's SEC submissions file (8-K items) through the shared SEC rate limiter - 800 companies a night,
  each asked again after 30 days - and stores every 8-K with item 2.02 (`data/sec_results_releases.sqlite3`).
  The calendar dates each periodic report by the release filed in the 45 days before it; an estimate resting on
  an exact release a year earlier opens its window 5 days before (not 28 for a 10-K). PTC: expected 2026-11-04
  from its 8-K of 2025-11-05, instead of the 10-K filing date 2025-11-21. Foreign 6-K filers keep the
  filing-date estimate.

## 6. Owner's decisions, 2026-11-05

**Swing longs hold for time.** "A swing long needs time; it cannot open and close the same day." The longs of the
playbooks in `paper_session.swing_long_playbooks` (scanner_config.json: support_bounce_swing,
controlled_breakout_swing, early_accumulation_swing, pre_run_breakout_confirmation, failed_breakdown_reclaim) are
never same-day. A real edge in the horizon curve keeps its horizon (support_bounce_swing: 60 sessions). Without one,
the horizon is the one inside the playbook's own catalog range with the best positive edge per sqrt(session) in the
curve's point estimates, or the range's lower bound when none is positive; the plan marks it `stable_edge: false`.
With the curve of 2026-10-22: controlled_breakout_swing 5, early_accumulation_swing 5, pre_run_breakout_confirmation
5, failed_breakdown_reclaim 3 sessions. The monitors still close earlier on the stop, a broken thesis or a change of
the market's mood. Shorts and momentum_12_1 / high_52w_breakout / volatility_compression_breakout longs are
unchanged (their curve is negative at every longer horizon; the owner decides separately). Tests:
`tests/test_swing_long_hold.py`.

**Every lesson goes to shadow** (replaced on 2026-11-18, section 14: new lessons wait as candidates until the owner
puts them in shadow). New lessons moved candidate -> shadow on creation, and the
ones still waiting moved with `agent_learning_control_plane.py shadow-candidates` (removed 2026-11-18). Each paper-trading lesson is
followed only on the sessions after it entered shadow (`paper_learning.shadow_follow`: confirmed / not confirmed /
collecting, from 10 sessions), and Sokratis teaches the traders the lessons about them and their strategies.
Shadow changes nothing; acceptance stays manual. Tests: `tests/test_shadow_lessons.py`,
`tests/test_agent_learning_control_plane.py`.


**The ecosystem says whether a swing hold should change.** `paper_learning.swing_hold_review`, every evaluation:
each swing long's planned hold is compared, on the same records (trades and every candidate, from the shadow
holds), with closing the same day and with the next longer class. Verdict: collecting (fewer than 30 paired records
from 10 sessions), close_same_day or hold_longer (difference of 0.5%+ per record, most records on that side, sign
test p < 0.05; it also becomes a lesson, straight to shadow), keep_confirmed (the hold clearly better) or keep (no
clear difference). Shown in the learning report ("Χρειάζεται αλλαγή η διάρκεια των swing long;") and taught by
Sokratis. First reading (2026-11-05, 10 sessions): early_accumulation_swing +0.8% vs the same day (p 0.013),
pre_run_breakout_confirmation +2.2% (p 0.019), controlled_breakout_swing +1.2% (p 0.17): keep;
failed_breakdown_reclaim −1.6% (p 0.001) on 9 sessions: collecting, a change verdict likely after one more session.

## 7. Owner's decisions, 2026-11-06 (after SPY -4.4% on 2026-11-05)

Research behind them: five years of lab signals around the 14 SPY down shocks. Shocks up to -3% out of a calm market were followed by a rise after 5 sessions in all 8 cases; of the 4 of -3.4% or more, 3 were still falling after 5 sessions. The -4.4% came out of a calm market with the size of the second group, so the history does not settle the direction.

- **Three shorts closed for one session.** EFX, TW, ARQT (support_bounce_swing short: -6.0% over 5 sessions after a shock, 0 of 10 positive, and losing on ordinary days too). The owner chose these three over the 10 and the 13 offered; the momentum and gap shorts stay. Mechanism: `output/owner_close_requests.json`, valid only for the session it names, read by `alpaca_multi_day_monitor.py` (exit rule `owner_close`).
- **Support bounce long leaves before results.** MNTN lost 45.59% through its results on 2026-11-05. It was no fault: the calendar knew the date, and the position stayed by the F5 decision of 2026-11-03. No measure known beforehand flags it (its past reactions were 3-5%; below -25% happens in 0.6%). `results_calendar.STEP_ASIDE` now holds `support_bounce_swing long`: closed 3 sessions before the results window, not opened near it (Koulis reads the calendar for longs). Cost, accepted on purpose: the average +0.83% through results, and holds of 60 sessions now usually end at the next report.
- **Entries weigh the market at that moment.** Koulis uses the night's reading, which cannot see the day: on 2026-11-05 SPY was -2.5% (2 x ATR) at 10:30 New York and 8 longs still opened until 12:07. Miltos now waits while SPY stands 1.5 x ATR or more against the position (`MOOD_ATR`), and may still enter if the market recovers. Unknown market data blocks nothing. The 1.5 rests on the owner's decision more than on proof: last year's long entries beyond it lost most to the close (-0.60%), but on 3 days only, with a wide interval. Those left out stay measured as approved, not entered.

Still open: `failed_breakdown_reclaim` (the review says close the same day) and the other three swing longs that now sit through results with no proven gain.

(2026-12-12, section 37: the `failed_breakdown_reclaim` hold has since been judged - `swing_hold_review` "keep: the hold is clearly better", +1.35 against the same day, p 0.0003, 35 sessions. The five-year curve shows no edge at any horizon, so the hold stays without a stable edge.)


## 8. Owner's decision, 2026-11-07: the opposite position after a direction flip, in shadow

The direction-flip exit closed 9 of 9 shorts at a gain in the week of 2026-11-02 (+7.08% on average). The owner asks whether the short should become a long. A flip is one stock's reading (a candidate in the opposite direction on tonight's board), not the market's direction. First look at 12 flips, long from that day's open: -1.94% the same day (3 of 12 positive); to 2026-11-06 -0.14% against SPY -2.16%; too small a sample and one market.

Decision: the short still closes as it does; the long is not opened automatically. It would be an ordinary entry through Koulis and Miltos, and `flip_shadow.py` measures it first at 1, 3, 5, 10 and 20 sessions, with no order and no change to Koulis, Miltos or the monitor. Report: `output/paper_learning/flip_shadow_latest.md`, a section in the session report, run with the nightly learning evaluation of each session. The holding time is decided later from this evidence.

To pass (30 flips on 10 sessions, as every learning judgement; judged on the entries that pass Koulis and Miltos, with the stop): mean excess over SPY at least 0.5% and the Wilson lower bound of "beat SPY" above 50% at some horizon, because five horizons are looked at. Then a lesson candidate is proposed and going into the main code stays the owner's decision. That step needs Koulis to let the candidate through its own `existing_account_exposure` block (on 2026-11-06 it blocked AMSC, NFLX, VICR for it) and the monitor to wait for the close to fill.

**Real exit prices (owner 2026-11-07).** A position held over several sessions kept only its % at the close decision and the order's answer at sending (`pending_new`, no price). `paper_trade_ledger.py` now reads each exit order by its id once it is final, read-only (`paper_exit_fills`, `output/paper_learning/exit_fills_latest.json`, a section in the session report), and compares the result at the decision with the result at the fill. The ledger's results are not rewritten: whether the reports should move to the fill is decided from that difference.

## 9. Owner's decision, 2026-11-09: a gap already in the trade's direction, and one trader on both sides, in shadow

On 2026-11-09 Yankos had a support-bounce long and a gap-fade short on NVDA from the same night. The pre-open check took the long down (pre-market gap -5.85% against it, ATR 4.28%) and kept the short, since it only looks at gaps against a trade; the short entered at 11:28 New York near the day's low and was -2.15% at the close while the sector rallied (SOXX +7.5%). `gap_conflict_shadow.py` measures, with the nightly learning evaluation and without orders: candidates whose pre-market gap is in their own direction by at least one ATR against the rest, and stocks on which one trader proposed both directions the same night against the rest. A clear gap (control margin, minimum trades and days) only proposes a lesson; changing the pre-open check or Koulis stays the owner's decision.

First reading on 18 sessions (2026-11-09): favourable gap >= 1 ATR 201 records, mean +0.43% against -0.14% for the rest (beat SPY 55.7% against 49.3%); its shorts beat SPY only 44.7%. Both directions: 362 stocks, 705 records, mean +0.06% against -0.08%, no clear difference; inside them the long side beat SPY 57.1%, the short side 44.3%.

## 10. Fundamental factors lab, 2026-11-15 (owner: research, plan and phases 1-3)

Plan and reasons: `docs/FUNDAMENTAL_FACTORS_PLAN.md`; literature: `docs/research/Θεμελιώδεις παράγοντες απόδοσης μετοχών.md`.
`fundamental_factors.py` computes six factors from the stored companyfacts point in time (cash profitability, equity
and external financing, ROA change, asset growth) and two composites (`long_quality`, `avoid`, equal-weight
percentiles). `fundamental_lab.py` replays them: 5,278 companies, 285,119 month-start observations, 2021-11 to 2026-11.
Rank IC at 60 sessions in the literature's direction (t from month blocks), best minus worst quintile:

| factor | IC (t) | best − worst | large caps | within rules score ≥ 60 | verdict |
|---|---|---|---|---|---|
| cfo_to_assets | +0.153 (9.1) | +7.5% | +10.5% | +11.2% | shadow |
| cash_op_profit | +0.155 (8.8) | +6.9% | +10.2% | +7.3% | shadow |
| net_equity_finance | +0.132 (7.6) | +6.0% | +6.6% | +3.5% | shadow |
| net_external_finance | +0.115 (6.7) | +4.9% | +5.3% | +1.3% | shadow |
| d_roa | +0.025 (2.9) | +1.4% | +2.7% | +1.8% | shadow (weak) |
| asset_growth | −0.013 (−0.8) | +0.9% | −2.4% | −1.3% | no edge (short side / micro only) |
| long_quality | +0.133 (8.1) | +6.4% | +9.0% | +7.0% | shadow |
| avoid | +0.106 (6.3) | +5.8% | +6.3% | +3.7% | shadow |

* All years positive (6/6) for the cash and financing factors. They add to today's rules: the spread holds among the
  companies the rules already score ≥ 60.
* Caution: the spreads are far larger than the literature's ~0.5%/month. The period holds the 2022 fall of the
  unprofitable growth stocks, the baseline is the day's median (no beta), and survivorship removes the delisted losers
  (that makes the short side *smaller*, not larger). Read them as direction and rank, not as expected returns.
* The system's own 181 closed paper positions (10/26-11/12, `fundamental_lab.py --paper-positions`): shorts in the
  top 20% of `long_quality` lost −2.10% (36% winners, n 14) against +2.27% (55%, n 22) in the middle. Longs lost in
  every bucket (≈ −2.5%): their problem is not fundamental. A few weeks: description, not a test.
* Phase 2 is live in shadow: Giannis writes `fundamental_factors` (values + run composites) next to his score and
  `outcome_evaluator.py` judges `giannis_long_quality` / `giannis_avoid` like the Piotroski buckets. No score, tier,
  threshold or order changes. Candidate filter for the owner to decide after shadow: no short in the top 20% of
  `long_quality`, no long in the top 20% of `avoid`.

**Shadow filter replay, 2026-11-15** (`shadow_replay.py --variant shadow_variants/fundamental_filter_<trader>_v1.json`;
the composites on the day before each run, ranked across that run's Giannis rows; 59 archived runs, 2026-09..11).
Filter: no short in the top 20% of `long_quality`, no long in the top 20% of `avoid`. Net expectancy of the decisions
the filter *drops* against those it keeps:

| trader / side | 1d | 3d | 5d | 10d | 20d |
|---|---|---|---|---|---|
| Yankos short: dropped (n 278-74) | −0.45% | −0.51% | −0.15% | +0.08% | +3.02% |
| Yankos short: kept | 0.00% | +0.29% | +0.60% | +1.70% | +5.02% |
| Periklis short: dropped (n 295-88) | −0.44% | −0.49% | −0.17% | +0.05% | +2.62% |
| Periklis short: kept | −0.02% | +0.25% | +0.56% | +1.69% | +4.82% |
| Yankos long: dropped (n 570-278) | −0.22% | −0.20% | −0.40% | −0.64% | +0.18% |
| Yankos long: kept | +0.15% | +0.35% | +0.11% | +0.02% | +0.56% |
| Periklis long: dropped (n 327-141) | 0.00% | +0.38% | +0.33% | −0.28% | +0.32% |
| Periklis long: kept | +0.12% | +0.27% | +0.07% | +0.11% | −0.19% |

* **The short filter helps both traders at every horizon** (dropped shorts are worse than kept ones each time), as
  the lab and the paper trades said. **The long filter helps Yankos** (short horizons) but **not Periklis** (mixed).
* Caution: the same companies repeat every night, so the decisions are not independent; ~2.5 months of runs. No
  decision changed. Candidate for the owner: the short filter for both traders and the long filter for Yankos, first
  as a live shadow tag, then a manual decision.

## 11. Owner's decision, 2026-11-16: the fundamental filter goes live, and the rest of the plan

The owner: "activate the filter, go ahead with everything".

**Filter, live** (`fundamental_filter.py`, config `fundamental_filter` in `yankos_playbooks.json` /
`periklis_playbooks.json`, `mode` active / shadow / off). Yankos: no short in the top 20% of `long_quality`, no long
in the top 20% of `avoid`. Periklis: the short rule only (the long rule did not help him in the replay above). The
filter runs after the readiness gate and only takes the entry away (`execution_eligible` false, reason
`fundamental_filter_short_on_quality` / `fundamental_filter_long_on_avoid`), which Koulis, Thymios and the paper
trader already honour. The trader's verdict, direction and score stay as they were, so learning, reports and the
exits of held positions (`thesis_exit.py` reads the verdicts) are unchanged. An unknown composite blocks nothing. The
replay and the live traders call the same rule. Dry run on the 2026-11-16 run (composites added in memory): Yankos
would have lost 3 eligible entries (APP short, PGNY short, PKE long), Periklis 2 (APP, PGNY short).

**Measured out of sample** (`paper_trade_ledger.py`, `paper_learning.py`): every record carries the tags
`long_quality`, `avoid` (quintile or "unknown") and `fundamental_filter` (pass / would_block / blocked / unknown); the
candidates the filter blocked are kept as `filter_blocked` records, their open-to-close filled like the shadow
candidates, and the control team compares them with the candidates the filter let through. If the blocked ones do
better by the usual margin, a lesson candidate to loosen the filter goes to the owner.

**Giannis's tiers against beta** (`tier_beta_check.py`, 202,780 outcomes, Dimson beta on 250 sessions). Return minus
beta × SPY, mean per decision date (t across dates):

| tier | median beta | 10 sessions vs SPY | 10 sessions vs beta | 20 sessions vs beta |
|---|---|---|---|---|
| Core Watchlist | 0.81 | −0.23% | −0.16% (t −0.5) | +0.03% (t 0.1) |
| Selective Watchlist | 0.75 | +0.73% | +0.60% (t 4.1) | +1.73% (t 8.9) |
| Speculative Monitor | 0.59 | +2.00% | +1.56% (t 6.8) | +2.80% (t 5.7) |
| Avoid For Now | 0.58 | +0.10% | −0.14% (t −0.8) | +0.16% (t 1.2) |

* **Beta does not explain the inversion.** The speculative tier has the *lower* beta; taking beta out shrinks its lead
  by a fifth, not more. The tiers' order is inverted on every horizon.
* What remains is the second explanation of the plan: the score measures attention and liquidity, not cash or capital
  discipline, and in these weeks attention paid. ~2.5 months, 16-33 dates, overlapping windows (t overstated at long
  horizons): a regime, not yet a rule. No score or tier changed; re-ranking the tiers stays the owner's call.

**Form 4 insiders** (`insider_transactions.py`): the SEC's quarterly Insider Transactions Data Sets (public domain;
one zip a quarter, standard library only, instead of edgartools' one request per filing). Open-market purchases (P)
and sales (S) of Forms 4 / 4/A, point in time by filing date: `insider_buyers_90d` (distinct buyers) and
`insider_net_buy_180d` ((bought − sold) / (bought + sold)). Inside the covered quarters no filing is a known zero;
outside them unknown. Both enter `fundamental_lab.py` in the literature's direction.

Lab, 2026-11-16 (19 quarters 2021q3..2026q1, 527,681 open-market trades, 6,481 issuers; the SEC has not published
2026q2-q3 yet, so the factors are unknown after 2026-03-31). The net ratio counts filings, not dollars: a few hundred
lines carry impossible prices (up to 10^15 dollars). Rank IC (t) at 20 / 60 / 120 sessions:

| factor | coverage | 20 | 60 | 120 | verdict |
|---|---|---|---|---|---|
| insider_buyers_90d | 82% | +0.011 (2.0) | +0.019 (2.8) | +0.022 (3.3) | no edge (weak) |
| insider_net_buy_180d | 47% | −0.023 (−3.4) | −0.033 (−4.5) | −0.051 (−7.3) | reversed |

* Buying points the literature's way but is weak: most companies have no buyer, so the quintiles do not form and the
  gate cannot pass; the long side (+1.6%, 5/5 years) is the only cell. Far below cash profitability (IC +0.15).
* The net ratio is reversed: companies whose insiders mostly *sold* did better. Selling follows price run-ups
  (planned 10b5-1 sales, option-funded sales in rising growth stocks), so it carries momentum, not bad news.
* Decision: neither goes live or into the composites.

**Opportunistic insiders, 2026-11-16** (owner: "make a better version"; Cohen-Malloy-Pomorski 2012). History from
2018q1 (33 quarters, 964,358 trades, 7,860 issuers). An insider who traded in each of the three years before is
*routine* if one calendar month holds a trade in all three, otherwise *opportunistic* (2025: 2,171 routine, 3,447
opportunistic). Sparse events are now tested as "has one" against "has none". 60 sessions:

| factor | rank IC (t) | has one − has none | large caps | micro | rules score ≥ 60 | verdict |
|---|---|---|---|---|---|---|
| insider_buyers_90d (all) | +0.019 (2.9) | +1.55% [0.73, 2.36] 6/6 | +0.47% [−0.25, 1.25] | +2.63% | +0.74% | passes, weak |
| **insider_opp_buyers_90d** | +0.019 (**5.4**) | **+2.71%** [1.56, 3.70] 6/6 | **+1.31%** [0.18, 2.38] 6/6 | +3.13% | +1.80% | **passes (to shadow)** |
| insider_opp_sellers_90d | −0.044 (−9.4) | −2.48% (sellers did *better*) | −3.04% | −2.05% | −0.68% | reversed |

* **Corrected 2026-12-29 (section 56): with the day's own company size the large-cap edge is not there** (+0.70, t 1.3). The next line is from before.
* **Opportunistic buying is the better version**: the edge almost doubles against all buyers and, unlike them, holds
  in large caps every year. The paper's result replicates here.
* Opportunistic *selling* is reversed, against the paper: companies whose insiders sold outside their routine did
  better by ~2.5%. In 2021-2026 such sales follow price run-ups and the run-ups continued (momentum); it is not
  usable as a warning.
* **Live in shadow, 2026-11-16** (owner: "build it"). The SEC moved the newer quarters to a second folder
  (2026q2-q3 now download). After the last quarter, `insider_transactions.py daily` reads each day's form index and
  every listed company's Form 4 (cache/sec_insider/daily/; a day is written only when complete, a gap stops the
  coverage there). The universe preparation runs it every night within a budget of 4,000 filings. Giannis writes
  `insider_factors` next to his score (as of the last covered day, unknown if older than 5 days), and
  `outcome_evaluator.py` judges `giannis_insider_opp_buy` (opportunistic buyer / none). No score, tier or order
  changes.

## 12. Owner's decision, 2026-11-16: an LLM debate on the day's trades, in shadow, then possibly a veto

After reading TradingAgents (TauricResearch, Apache-2.0: four analysts, a bull/bear debate, a trader, a three-way
risk debate and a portfolio manager per symbol, a reflector that turns outcomes into lessons) the owner chose
"shadow, then a veto" (2026-11-16). The rule "LLMs never make decisions" gets one exception:

- A local LLM debate (Ollama only, never hosted) may write an **opinion** (rating and short reasons) on the trades
  Koulis approved that day. It is recorded in shadow and measured like every shadow lesson; it changes no order,
  score, limit or position.
- To pass (Claude's proposal, to confirm in the design): the section 8 test (30 cases on 10 sessions; trades the debate opposed must do worse than the ones it
  supported by at least 0.5% of excess over SPY, with the Wilson bound of the difference clear of zero). Then a
  lesson candidate proposes a **veto**: Koulis blocks an entry the debate opposes. Turning the veto on stays the
  owner's call; it can only block, never open, size or close a position.
- Measured on the owner's machine (i7-1355U, no GPU, ~28 prompt tokens/s): a full TradingAgents run is 12-20 model
  calls per symbol (30-60 minutes); the debate is built smaller, from the ecosystem's own evidence (packet, scores,
  market reading), not from TradingAgents' data vendors. Design: docs/superpowers/specs/ (to be written with the owner).

Built 2026-11-17 (design docs/superpowers/specs/2026-11-16-debate-shadow-design.md, owner approved the launcher line,
the debate starting Ollama and the pass test): `debate_shadow.py run` starts in the background after Koulis in
`start_trader_paper_trading_today.ps1`, judges the approvals in Koulis's order with one call each (bull, bear, main
risk, support/neutral/oppose), stops at 16:00 New York or when Miltos runs late twice; `evaluate` runs through Jarvis
after the ledger (`debate_shadow_s12`, raised only on `veto_would_help`). Report:
`output/paper_learning/debate_shadow_latest.md`. No order, approval, score or position changes.

## 13. Owner's decision, 2026-11-17: Petros's model, fundamental-only, in shadow

Asked to promote Petros's trained model, Claude found that Petros does not use it (it is loaded only in the legacy
mixed mode; in fundamental_only every decision had `ml_adjustment` 0) and that it is built on trader signals and price
data (Yankos/Periklis signals, RSI, 20/60-day returns, volume), which Petros - deciding before the traders - may not
see. Not promoted. The owner chose a fundamental-only model in shadow: `petros_trainer.py train --feature-set
fundamental_only` (no price, technical, trader or market-microstructure field; unknown numbers keep a `_known` flag)
trains nightly beside the legacy one as task `fundamental_only_synthesis` (`models/petros_model_fundamental_only.json`);
Petros records `ml_shadow_probability` beside each decision and changes no score, verdict or tier. First training on
2026-11-17: 26,875 rows, 73 features, walk-forward ROC AUC 0.61 (legacy mixed 0.615). Jarvis raises it for promotion
only after 20 nights of shadow, and never the legacy model. Using it in the score is the owner's decision.

Same day (owner, "yes, stop it"): the legacy mixed model's nightly training is stopped in both runners; only the
fundamental-only model trains (report `output/petros_training_fundamental_only_latest.md`). The legacy model file and
its registry rows stay as they are (history).

**Section 7 follow-up built 2026-11-17** (`shock_exits_lab.py`, Jarvis check `shock_longs_1105`): every position closed
by `market_shock`, from its real exit price to the close 1/3/5/10 sessions later, against SPY. First read: 54 longs
(20 on 10/30, 34 on 11/05 - not 40). Five sessions after 11/05 the closed longs moved -0.006% while SPY rose, -3.30%
against SPY; after 10/30 +2.64% against SPY; one to three sessions later holding would have gained on both days.
Verdict on 54 cases from 2 shock days: no clear difference (mean -1.10% against SPY, 95% [-3.30, +2.64]). The
market_shock rule stays as it is; Jarvis raises it if a verdict appears.

**Owner's decision 2026-11-18: the debate runs after the session, not during it.** Worry that it weighs on the live
session and delays it. The line that started it in `start_trader_paper_trading_today.ps1` is removed; Jarvis's
after-session pass runs `debate_shadow.py run --after-close` on the day's approvals in Koulis's order, within 50
minutes (done before the 00:30 nightly run), with the inputs as they stood at the approval. It is now a measurement
only; a veto would need the agents to ask for an opinion when they need one, which is not built.

**Owner's decision 2026-11-18 (later the same day): the debate prepares the day, in the morning.** Jarvis's
after-nightly pass, on New York weekdays, runs `debate_shadow.py run --morning` on **every** trade the traders
proposed for that day (Yankos and Periklis, verdict `candidate`, about 370 a day), strongest signal first, with no
cap; the only stop is a safety one at 14:30 Athens, before the session's preparation at 15:00. No session runs then,
so it uses 8 threads and no session guard. The evening run is removed. The measurement now counts every kind of
outcome the ledger keeps for a judged idea, one per idea and the most real first: trade, approved_not_entered,
koulis_left_out, preopen_demoted, shadow_candidate. Because opinions now exist before Koulis decides, a veto through
Koulis is possible again if the section 8 test passes; turning it on stays the owner's call.


## 14. Owner's decision, 2026-11-18: five lessons for the first measurement period, the rest archived

ADR-002 (`docs/adr/ADR-002-operating-model.md`, proposed) found 178 paper-trading lessons in shadow with no verdict.
The owner chose five experiments and archived the rest (`docs/decisions/lesson_triage_2026-11-18.json`, applied with
`agent_learning_control_plane.py apply-lesson-decisions`; nothing is deleted, every decision keeps its reason).

**What the triage found.** Simulated and real results do not agree: on the same day trades the real result was -0.27%
against SPY and the simulation +0.67%; across 268 pairs the mean gap is 1.44% and the sign agrees in 68%. Lessons that
compared real multi-day fills with simulated candidates were measuring that gap. On one yardstick (same-day
simulation for every group, one observation per session): the candidates Koulis left out did not do better than his
picks (-0.42 points a day, t = -1.4), and the approvals Miltos did not enter did worse than those he entered (-0.82
points a day, t = -3.3, traded better on 21 of 24 days). Both lessons are rejected. The losses sit in the quarter
holds of `support_bounce_swing` long (closed early -2.7%, still open -3.0%), not in the selection.

**Kept in shadow (period P1, `period_experiments.json`):**

| | Lesson | Measured |
|---|---|---|
| E1a | One slot a day for Yankos `support_bounce_swing` long | the cell against every other candidate of the day |
| E1b | One slot a day for Periklis `momentum_12_1` long | the cell against every other candidate of the day |
| E2 | Yankos `support_bounce_swing` long: avoid `market_cap = mega` | inside the cell, the value against the other known values |
| E3 | Yankos `support_bounce_swing` long: avoid `premarket_gap = against_large` | same |
| E4 | Periklis `momentum_12_1` short: avoid `volatility = normal` | same |
| E5 | Periklis `momentum_12_1` long: avoid `results_growth_bucket = 0..10%` | same |

The three cells carry 82% of the trades of the last eight sessions. E1a and E1b are one rule on two cells.

**Pre-registration (fixed before the period starts; a change needs the owner and a new period).** Period P1 runs
2026-11-23 to 2026-12-18 and is judged on 2026-12-29, when the last week holds have matured. Yardstick: the excess
over SPY of a fixed 5-session hold (`paper_holding_shadows`, class `week`, rule `fixed`) for every candidate, traded
or not; the quarter hold cannot mature inside a period. One observation per session (each group's mean that day, then
the difference); an unknown or missing category is in neither group. One-sided t-test in the lesson's direction,
Holm correction over the six tests, alpha 0.05, at least 15 sessions with both groups. Verdicts: `passed`, `failed`,
or `insufficient_sample` (at most one extension, the owner's call). `period_experiments.py` judges them read-only;
Jarvis runs it on every pass (check `period_experiments_p1`) and raises a proposal only once the period is judged.
A passed lesson is a proposal; making it live stays the owner's decision, with tests.

**In-sample baseline (sessions before P1, the same test; it decides nothing):** E1b -0.63 points a day (13 of 19
days in the lesson's direction, Holm p 0.13), E2 -2.10 (14 of 19, Holm p 0.19), E4 -1.24 (12 of 19, Holm p 0.35),
E3 -0.25 (Holm p 1.0), E5 +0.52 (Holm p 1.0) and E1a **+0.69**: on this yardstick the `support_bounce_swing` long
candidates did better than the rest over a week, so their losses come from the quarter hold rather than the entry.
None passes in sample. Report: `python period_experiments.py --baseline`.

**Archived (172):** Koulis and Miltos rejected (above); `thesis_exit` (8) already live in
`alpaca_multi_day_monitor.py`; `holding_class` (27) superseded by `holding_horizon.py` (five years, FDR);
`holding_by_category` (122) filed once per trader, p-values counted on non-independent records, and the 'avoid'
proposal text says the opposite of its numbers; `swing_hold_review` (1) conflicts with the 2026-11-05 decision that a
swing long never closes the same day; the other 12 `category` lessons wait for a later period. An archived lesson is
not revived by new evidence (`upsert_lesson_candidate` keeps its status).

**Owner's decision 2026-11-18 (later the same day): new lessons wait.** The standing decision of 2026-11-05 (every new
lesson straight to shadow) is replaced: a new lesson is stored as a `candidate` with the reason
`WAITING_REASON` and nobody follows or teaches it. Only the owner puts a lesson in shadow, for a measurement period
with a pre-registered test, through a recorded decision (`agent_learning_control_plane.py apply-lesson-decisions`);
the bulk `shadow-candidates` command is removed. This holds for every learning task (paper trading, earnings journal,
Jarvis loss rules, fundamental learning). Lessons already in shadow keep their status. Jarvis's daily report counts
the waiting lessons per task, so the owner can choose from them when a period ends.

**Owner's decisions 2026-11-18 (evening): E1a changed, the agents learn every lesson, approvals through Jarvis.**

* **E1a, before the period starts.** "One slot a day for `support_bounce_swing` long" is replaced (its lesson archived)
  by a hold experiment: the same candidates of the cell held a week (`week`, `fixed`) against a month (`month`,
  `fixed`), lean "the week is better" (`hold_in_cell`, new lesson `hold_compare:yankos:support_bounce_swing:long:
  week_vs_month`). It is judged on its own date, 2027-01-25, once the month holds of the period's last entries have
  matured. Holm always counts all six tests: a test not judged yet, or undefined, counts as p = 1 for the others.
  In sample (four entry days, 10/15-10/20, the only ones with matured month holds): the week beat the month on all
  four, +1.18 points a day.
* **Waiting lessons are taught.** `paper_learning.py` lists the lessons waiting for a period (paper trading and
  Jarvis's loss rules) in its evaluation; Sokratis teaches each to the trader it names (a Jarvis rule naming none to
  both), marked "waiting lesson (not measured yet, changes nothing)". The 12 category lessons archived as "waiting
  list" went back to waiting (`archived -> candidate`, now an allowed transition, only by a decision; new evidence
  never revives a lesson). Decisions: `docs/decisions/lesson_decisions_2026-11-18b.json`. The other archived lessons
  (rejected, duplicated, superseded, already live) are not taught.
* **The owner's approvals go through Jarvis** (`jarvis_decisions.py`). A proposal may carry a lesson action; after
  the owner's "yes" on the Control Center page, Jarvis's next pass carries it out along the allowed transitions,
  once, and lists it in the report ("Αποφάσεις σου που εφάρμοσα"); a transition the store refuses is reported, never
  forced. Actions today: a failed period experiment -> rejected; a shadow lesson not confirmed by the older follow ->
  archived. No action (the "yes" is recorded and done with Claude, with tests): a passed experiment going live, one
  extension, the next period's lessons (Jarvis proposes the waiting ones once a period is judged). Lessons in a
  period are no longer proposed by the older follow (`shadow_follow`); the period's test judges them. Lessons stay
  REVIEW in `jarvis_tiers`: nothing moves without the owner's yes.

**Owner's decision 2026-11-18 (evening): triage of the results-journal lessons (Giannis).** The 168 in shadow (plus 8
new ones waiting) were 30 findings of `earnings_journal.py`, each filed 2-4 times (Giannis, the position monitor and,
for the drift, each trader). Out of sample (results filed after 2026-10-22, one observation per filing day, Holm) the
journal's method holds - decelerating revenue went with a worse reaction on 16 of 16 days (Holm p 0.0007),
accelerating with a better one on 13 of 16 - but the drift has no out-of-sample days yet (3 for 5 sessions, none for
20). Decisions (`docs/decisions/lesson_triage_giannis_2026-11-18.json`, 171): archived - the 56 reaction lessons
(the tags are what the results say, unknown before the release; for Giannis the reaction is mostly over when he reads
the filing), the 30 position-monitor drift copies (their text acts before the release), one side of each mirrored
pair (12: dilution False, losses narrowing at 20 sessions, pr_verified yes) and the Altman Z lesson (a distress label
judged at 3 sessions); back to waiting - 72 drift lessons for Giannis, Yankos and Periklis (78 with the 6 already
waiting). `shadow -> candidate` is now an allowed transition, by decision only. The traders learn the waiting drift
lessons from Sokratis (`paper_learning` lists the results-journal lessons too); Giannis has no teacher (Sokratis
teaches traders only), so a lesson reaches him only through a measurement period and promotion. Known flaws to fix
next: a finding whose sign flips leaves the old opposite lesson open (reaction `gross_margin=steady` had both), and
any change to a lesson's text makes `upsert_lesson_candidate` raise, archived lessons included.

**Fixed the same evening (owner: "yes, fix them").** (1) A newer wording of an existing lesson no longer stops the
recording with an error: the decided text and its hash stay, the newer wording is kept beside it as
`proposal_revision` in the lesson's evidence. (2) A finding that flips sign: `conflicting_lessons` finds open lessons
(waiting, shadow or accepted) with the same criterion for the same agent, task and rubric and the opposite lean
(better/worse, prefer/avoid); Jarvis proposes archiving the older one (`lesson_conflict`, with a lesson action), and
the owner's yes is carried out on the next pass. Nothing is archived without that yes. None is open today (the only
one, reaction `gross_margin=steady`, was archived in the triage).

**Owner's decision 2026-11-18 (evening): the owner's own shadows get one pre-registered test each.** They are the
owner's tools, not lessons, so they stay outside the five-experiment budget; but each now has one test written before
the result, one yardstick and one judge date. Nothing here sends or changes an order.

| Shadow | Test now | Judged |
|---|---|---|
| Debate (s.12) | support vs oppose on the 5-session shadow hold (`paper_holding_shadows` week / fixed) for every idea, opinions 11/18-12/18; margin 0.5 and day-bootstrap 95% interval above 0. Fixed: a short's SPY was subtracted instead of added (51 of 484 opinions), and a trade's multi-session result was set against one day of SPY | 2026-12-29 (before: "collecting") |
| Flip (s.8) | one horizon, 5 sessions, gated entries with the stop (was "any of five horizons") | at 30 flips on 10 sessions, at the latest 2027-01-29 (`deadline_insufficient`) |
| F4 stop | unchanged test (class minus live, clustered 95% interval) | once: at 60 completed windows or 2026-12-29 (was: every pass from the 30th) |
| News | flagged minus clear on the 5-session shadow hold, one observation per session, two-sided t, alpha 0.05, margin 0.5, sessions 11/19-12/18 (was: mixed real/simulated means) | 2026-12-29 |
| Gap conflict (s.9) | **closed**: both parts judged "no clear difference"; no longer run, last result kept in the reports | - |
| Petros model (s.13) | with no champion, after 20 nights: latest walk-forward ROC AUC >= 0.60 and no shadow night below 0.55, or it is reported "not good enough" (was: the latest, whatever its AUC) | at 20 nights |
| Shock exits (s.7) | **closed**: judged "no clear difference" (54 positions, 2 shock days); Jarvis no longer runs it, the lab stays runnable by hand | - |

Every final verdict now reaches the owner through Jarvis (flip and news `ready_values`, F4 waiting only while
collecting), so a "no" or a missed deadline is decided too, not left running.

**Lesson texts corrected the same evening (owner).** Holding-by-category "avoid" lessons say "less often" (they said
"more often" against their numbers). The results journal makes lessons from drift findings only: the position
monitor's act after the release ("keep it" / "reduce or close it"), and no agent gets a lesson from an announcement
reaction (the move already made when the results can be read, not a forecast); reaction findings stay in the
journal's report as description. Existing lessons keep their decided text; a newer wording is kept beside it.

**Owner's decision 2026-11-18 (evening): the release freeze for period P1.** `release_manifest.json` lists what
reaches orders (the traders and their playbooks, the trade plan and holding horizon, the fundamental filter, the
thesis exit, Miltos, Koulis, Thymios, the pre-open check and recheck, the paper trader and monitors, the trading
clock and window, and the `paper_session` / `preopen` sections of `scanner_config.json`); research is not in it.
`release_guard.py` hashes them into a `release_id` (line endings ignored, a missing file recorded as missing). Every
Jarvis pass appends a snapshot to `data/release_log.jsonl` and reports the release; a change inside the period
(2026-11-23 .. 2026-12-18) is a problem line with its date and files, and the period's measurements are then split
before / after. `paper_trade_ledger.py` stamps every record with the release its session ran under (`release_id`,
`release_basis`): the last snapshot before 09:00 New York, checked against the files after the session; a change
on the day leaves it unknown. The invariants check warns when a commit inside the period touches these files.
Allowed inside the period: a bug fix or a stricter risk limit; anything else is the owner's call. Nothing is
blocked: no session, order or commit is stopped. Starting release: `3860a191c60509bc`.

Code review 2026-11-20 (before the period, owner: "do them all"): the list missed modules the order path imports
that decide trades - the freshness and risk-level rule (`primary_data_freshness.py`), the catalyst score lens, the
instrument-type rules, the scorecards behind trader confidence, the packet's execution gate, the results-calendar
sources, the price store, the shock reading of the thesis exit - and the two trader launchers that set the score
floor, stop, take-profit and order limits. They are listed now; `tests/test_release_guard.py` fails when a listed
module imports a local module that is neither listed nor excused in `not_listed` with the reason it cannot change
which trade opens, how big or when it closes. Starting release from then (with the same review's stricter unknown-input and notional checks): `6f75593734e13ae9`.

**Owner's decision 2026-11-18 (evening): the rest of ADR-002.**

* **Documentation gates leave the nightly's critical path.** In both runners only the unknown-data contract stops the
  night; the personality, methodology and assimilation-report checks, the 45-case rehearsal and the playbook exam
  warn (they never change a decision) and are enforced in CI on every push (`.github/workflows/ci.yml` now runs all
  six).
* **One orchestrator, by switch.** `scanner_config.json` `pipeline.orchestrator`: `"python"` runs the nightly's
  research steps through `daily_pipeline.py` (state per step, `--resume`, run lock), `"powershell"` (the setting
  today) keeps `run_daily_dual_watchlist.ps1`; the test keeps both step lists equal. The fallback research already
  uses `daily_pipeline.py`. The switch is the owner's; the PowerShell runner is retired once the Python one has
  run the nightly cleanly.
* **Hand-off between steps.** `run_handoff_check.py` reads the run id of the research files the session reads
  (Babis, Giannis, Petros, deep research, the packet, Yankos, Periklis); Jarvis reports on every pass whether they come
  from one run, and a mix (e.g. a fallback that rewrote part of them) is a problem line naming each file's run.
  Moving every reader to `output/runs/<run_id>/` waits until after period P1, because it touches the traders and
  Koulis, which the release freeze keeps unchanged.
* **Disk retention, report first.** `retention.py` (default `report`) lists what each rule may remove:
  `baseline_compare` (the copies of the previous night's files kept for that run's compare step; the newest 3
  stay; about 8 GB on 2026-11-18), `test_reports` (each run's audit report, older than 60 days) and `logs` (older
  than 60 days). `apply --rule <name> --yes` deletes one rule's candidates, logged in `data/retention_log.jsonl`;
  nothing else deletes. The audit record (`output/runs`, 13 GB) and the databases are only reported; the largest,
  `data/market_intel.db` (41 GB), needs its own plan with the owner.

**Owner 2026-11-18 (later): "yes, from tomorrow".** `pipeline.orchestrator` = `"python"` with
`pipeline.orchestrator_from` = `2026-11-20`: the nightly that starts on 2026-11-19 still uses the PowerShell runner,
the one that starts on 2026-11-20 and after uses `daily_pipeline.py`. Going back is setting `"powershell"`. The same
day the retention rules were applied on the owner's yes (61 old baseline copies, 8 GB; 4 old audit reports; 35 old
logs), logged in `data/retention_log.jsonl`.

**Owner 2026-12-15: the copies are cleaned by themselves.** On 2026-12-15 the old database backup and the copies that
had gathered again (51.8 GB) were removed on the owner's yes. From then on `retention.py auto` runs after a finished
nightly (after Jarvis, before the hibernate step). It removes only dated copies in `output/` beyond the newest 7 and
files of `baseline_compare` folders beyond the newest 3, each only when a file with the same size and sha256 is in
`output/runs/<run_id>/artifacts/` at that moment; a file without such a copy stays and is counted. Every pass is
logged in `data/retention_log.jsonl`. Audit reports, logs and the databases still need the owner's yes.

**Owner 2026-12-15: the run archive is stored compressed.** `run_archive_compression.py` uses Windows file compression
(`compact /exe:lzx`): every program reads the same bytes, so no reader, manifest or hash changes. An original is never
worked on: a copy is compressed, its sha256 compared, and only then it takes the original's place. It runs after the
cleanup of a finished nightly.

**Owner 2026-12-15: the long texts of the main database are compressed, swapped in on Saturday 2026-12-19** (after
period P1). Five text columns held ~29 of the 57 GB of `data/market_intel.db` (`packed_text.COLUMNS`). Readers accept
both forms now; writers compress only in a converted database, so nothing changes before the swap and the old file can
be put back as it is. On the day, with no nightly running and the Control Center closed:

1. `python pack_market_intel.py` - works on a snapshot, reads every text back and compares it, prints `"ready": true`.
2. `python compact_market_intel.py swap` - refused if the live file changed meanwhile or is open in a program.
3. The old file stays in `data/backups/` until the owner says it can go.

Trader signals (`strategy_signals`, ~4 GB) are written by release files and wait for a separate change after P1.

**Owner 2026-11-18 (later): "delete the duplicate".** The full-text search of the information registry kept its own
copy of every object's text (~14 GB of the 41 GB `data/market_intel.db`). It now keeps only the index (FTS5
contentless with delete, each row under its object's rowid; results join the object table). A new database is
created that way; an older one is rebuilt by `information_registry.compact_search`, applied to the live file by
`compact_market_intel.py`: `prepare` works on a snapshot (row counts of every table, `quick_check`, the same
results for sample searches), `swap` replaces the live file only if it has not changed since the snapshot and keeps
the old one in `data/backups/` until the owner says it can go.

**Owner's decision 2026-11-30: Sokratis proposes, without approval - proposals only.** Until now Sokratis's lessons
reached reports but no trader read them. `sokratis_suggestions.py`: every morning (Jarvis's after-nightly pass), for
each candidate of the day, the open lessons (in shadow or waiting) that apply become proposals - avoid, prefer, one
slot a day, hold about a week, or close the same day (never for a swing long, owner 2026-11-05) - using the categories
the morning board already tells (the ledger's own definitions); the rest wait for the pre-open data and are counted.
`output/sokratis/suggestions_<day>.json` / `suggestions_latest.md`, a line in Jarvis's report. No trader, gate or
order reads them, so nothing in the release changes and no approval is needed. Every pass measures them out of
sample (a lesson counts on sessions after it was created) on the 5-session shadow hold, one observation per session:
the ideas Sokratis would have avoided (preferred) against the rest; a hold proposal as week minus same day. Making
traders act on them was offered too and declined for now; if wanted after period P1, only proposals that passed a
period's test, or that tighten risk, could act by themselves.

First measurement (2026-11-30, 21 sessions, out of sample): the ideas he would have avoided did **better** than the
rest (+0.71 points a day) and the preferred ones about the same (+0.02) - the proposals have not been right so far.

**Owner's decision 2026-11-30 (later): the traders read the proposals and decide - character.** "This proposal the
agents will take and read to learn; the final decision on every opening and closing is the trader's; this way they
acquire character." Rehearsal until 2026-12-18, real afterwards. `trader_advice.py`: each trader keeps his own record
of every proposal on his own ideas (out of sample, the 5-session shadow hold, one observation per session; avoid and
prefer against the in-scope rest, one slot against his other ideas, a hold as week minus same day) and follows a
proposal only when it is proven for him - pre-registered: at least 10 sessions, a mean daily effect of at least 0.5
points in its own direction, and a one-sided t-test passing Holm over all his proposals tested (alpha 0.05). The rest
he ignores and says why. Following can only skip an entry, rank it higher, keep one idea per strategy a day or plan
the hold within the playbook (never a same-day close for a swing long); it never opens a position, loosens a limit or
bypasses Koulis or Miltos. Every morning Jarvis writes each trader's decisions (`output/trader_advice/`); every pass
measures them by applying what each had accepted before the session to that day's ideas with everything known at the
entry. Until 2026-12-18 nothing reads them (the release freeze of P1). From 2026-12-21 they become real: that changes
the traders' code, built with Claude after the period; Jarvis raises it on 2026-12-19 (check `trader_advice_live`).
First reading (2026-11-30): Periklis has accepted one proposal ("after results with 10-25% growth, prefer long
entries": +2.44 points a day over 21 sessions on his ideas, Holm p 0.001); Yankos none yet.

Code review 2026-12-01: the market-side lessons (`market_rewards`, 13) were always "unknown" - the ledger does not
store the market's sides, learning attaches them per session (`paper_learning.attach_market_reading`) - and now
Sokratis reads them the same way; the runway lessons now read the ledger's `results_runway`. A lesson on a field no
ledger record carries (`pr_verified`, 2) is reported as never applicable; the owner chose not to add that field.

**Owner's decision 2026-12-01: Sokratis also looks at the watch ideas.** About 1,700 a day against about 250
candidates, so he learns from about seven times more examples. The ledger does not keep them, and adding them there
would change learning inside period P1 (several readers take every ledger record), so `sokratis_watch.py` keeps them
in their own database (`data/sokratis_watch.db`, trading days only) and measures them on the candidates' yardstick
with the same code (`holding_shadow.hold`: entry at the open, 5 sessions / the same day, excess over SPY). The
morning proposals list them apart (`watch_rows`); the measurement reports them apart (`watch` in
`output/sokratis/evaluation_latest.json`, a line in Jarvis's report), never mixed with the candidates'. The traders'
own test stays on the candidates only - the watch ideas are not what they open; using them there is the owner's call.

**Owner's decision 2026-12-01: OpenBB 5 goes live inside P1 (takes effect 2026-12-01, before the afternoon
session).** OpenBB the company wound down and the code moved to the OpenBQ foundation; the ecosystem now uses
`openbb-core` 2.0.1 with `openbb-equity` and `openbb-finra` 2.0.0 only (no `openbb-sec`: diskcache CVE-2025-69872 with
no fix; no `openbb-yfinance`: ~60 packages, MCP/GUI stack, AGPL). No release-manifest file changed; the data that
reaches Giannis, Petros and the short squeeze gate through Babis's shortlist enrichment (`openbb_adapter`) changes:
- share statistics (float, short interest, `short_percent_of_float`, days to cover, ownership) are read straight
  from yfinance with the fields OpenBB 4.7.2's provider read: a parity check of 30 shortlist names right after the
  2026-12-01 nightly found them identical (0 missing, 0 changed, 0 unit changes);
- Form 4 open-market buys/sells now come from our SEC insider index (`insider_transactions.py`, filings counted
  once per insider and day, a restating 4/A within 7 days counted once), and the FINRA weekly OTC ("dark pool")
  ratio from `openbb-finra`. **Both had failed for every shortlist name since at least 2026-09-02** (4.7.2's SEC
  provider raised `UnboundLocalError`; `openbb-finra` was never installed), so Giannis's and Petros's smart-money
  terms saw no insider or dark-pool signal until now. From 2026-12-01 they do: the owner accepted that these terms
  change scores inside P1. Measurements that depend on smart-money scores (and the short-float rules) are split
  before / after 2026-12-01; a missing or stale insider index stays unknown, never zero.
Library versions are now recorded by `release_guard` and a change inside a period is a Jarvis problem line (the
same day's separate work), so this upgrade also shows there.

## 15. FINRA short interest: days to cover reversed, exploratory test (owner 2026-12-01)

FINRA short interest (step A, `finra_short_interest.py`, shadow) went into the fundamental lab with the literature's
signs. With the final issuer rule, over 60 sessions on the month-starts 2021-11..2026-11:
- `days_to_cover` reversed (rank IC -0.047, t -3.15, coverage 92%);
- `short_interest_pct_shares` showed no edge (t 1.02);
- `short_interest_change_pct` showed no edge (t -1.44; reversed only at 120 sessions, t -2.69).
Nothing passed, so no lesson was proposed.

The owner asked for the reversed one to be tested ("Κάνε το τώρα το τεστ").

**Why this cannot confirm anything.** The local price history starts 2021-10-11, so no month-start exists that the
lab had not already seen. The test below is **exploratory**: it shows where the effect lives, not that it is real.

**What was tested.** The criteria were written before running. The hypothesis: high days to cover -> higher excess
return (sign +1).
- Yardstick: the lab's own (excess over the day's median, clipped at 1-99%, rank IC per date, 3-month block
  bootstrap t).
- Data: 284,085 observations on 61 month-starts, with days to cover known for 260,470.
- "Lives in large caps": t >= 2 at 60 sessions for >= $300M, with the same sign at 20.
- "Robust in time": the same sign in both halves at 60.
- "It is short interest, not low trading": a positive IC with t >= 2 at 60 inside at least two of three per-date
  turnover terciles. Turnover is FINRA's average daily volume over shares, so days to cover = (short / shares) /
  turnover.

**Corrected on 2026-12-08** after an independent review (the owner's request). The first version read a "short squeeze"
pocket among large, heavily traded names. That reading was wrong, for two reasons:
- **Size knew the future.** `fundamental_lab` took today's share count whenever it differed from the day's by more than
  1.8x. Companies that later diluted and reverse-split counted as large (Tonix on 2023-01-03: $178.8B instead of
  $26.6M). 12,829 of the 242,411 sized observations were "large" and are micro; as a group they went on to lose 13.8%
  against the market, with few days to cover. They made the large-cap effect.
- **Nobody had looked at the groups inside the pocket.** Names with very few days to cover lost; names with many did
  not win.

Size is now the day's own (how: below). Results, rank IC at 60 sessions with the sign +1 (t in brackets):

| group | days to cover, first version | days to cover, corrected | low turnover (sign -1), corrected |
|---|---|---|---|
| all | +0.047 (3.15) | +0.047 (3.14) | +0.059 (3.74) |
| large >= $300M | +0.023 (1.77) | **-0.033 (-2.23)** | +0.029 (1.58) |
| micro < $300M | +0.043 (3.01) | +0.068 (4.59) | +0.149 (7.61) |
| >= $2B | +0.025 (2.22) | **-0.032 (-2.60)** | +0.023 (1.14) |
| first half (2021-11..2024-04) | +0.007 (0.46) | +0.007 (0.45) | +0.053 (2.57) |
| second half (2024-05..2026-11) | +0.088 (4.51) | +0.088 (4.51) | +0.065 (2.69) |

Days to cover inside the turnover terciles, at 60 sessions:

| turnover tercile | all sizes | large caps, first version | large caps, corrected |
|---|---|---|---|
| low | +0.008 (0.58) | +0.017 (1.05) | -0.011 (-0.58) |
| middle | -0.005 (-0.34) | -0.029 (-1.80) | -0.052 (-3.01) |
| high | +0.100 (5.43) | +0.067 (4.41) | **-0.038 (-2.37)** |

Large caps by half, corrected: first -0.068 (-3.33), second +0.003 (0.16).

**Reading, against the criteria written before:**
- It does not live in large caps. There the sign is the literature's (many days to cover, lower returns), weakly and
  only in the first half. With the companies whose size is now unknown counted as large again it is -0.019 (t -1.37),
  so the positive effect is gone either way and the negative one is not established.
- The time criterion as written (the same sign in both halves) was met. Calling it "not robust in time" is a stricter
  judgement made afterwards: the first half is nothing and the whole effect comes from 2024-05..2026-11.
- It fails "short interest, not low trading": only one of the three turnover terciles is positive with t >= 2. Low
  turnover is stronger, but it too lives mostly in micro caps once size is right.
- The high-turnover pocket is a micro-cap effect at the bottom of the scale. It sits in the top tenth by turnover (IC
  +0.182, t 9.54); without the names at FINRA's floor of 1.00 day nothing is left (-0.009, t -0.58). Very heavily traded
  small names lose afterwards; it is not a short squeeze. It is stronger recently, not only recent (halves: t 2.91 and
  6.20).

**Limits.**
- Survivorship: the price store holds today's companies only. Heavily shorted names that were delisted are missing,
  which pushes the result towards "many days to cover did well".
- Three-month blocks are short for 120 sessions: t 2.85 falls to 2.19 with six-month blocks (60 sessions: 3.14 to 2.69).
- Days to cover and turnover are known for different companies (92% and 80%); on the common sample days to cover has
  t 2.80.
- The corrected numbers use the same 61 month-starts: exploratory too. The panel was rebuilt by the reviewer from the
  code of 2026-12-01 (283,865 observations) and re-sized with the code below.

**What follows.** Nothing changes: no lesson, no score, no gate. These 61 month-starts (2021-11-01..2026-11-02) are
spent for these questions. A confirmatory test may use only months the lab has not seen (from 2026-12-01 on, or
2018-2021 if prices for them are found: FINRA's history starts 2017-12), pre-registered before it reads them. The first
version's hypothesis 1 (days to cover with sign +1 among large, high-turnover names) is **withdrawn**. What is left to
test, if the owner wants it after P1:
1. Very high turnover (the top tenth) with sign -1, micro caps.
2. Days to cover with the literature's sign (-1), large caps.
Step B (FINRA as a second source for the short squeeze gate) gets no support from this test for a squeeze effect.

**Rules of the confirmatory test, 2026-12-22** (owner: «ξεκίνα και τους κανόνες του τεστ για το FINRA»), in
`docs/superpowers/specs/2026-12-22-finra-confirmatory-test-design.md`, written before any outcome from 2026-12-01 on
was read:
- Question 1 (top tenth by turnover, micro caps, sign -1) is registered: 18 month-starts 2026-12..2028-05, judged once
  after the last one matures (about the end of July 2028).
- Question 2 (days to cover, large caps, sign -1) is **not** tested: it would need about 70 months even at the full
  effect seen. It stays "not established".
- The same question 1 can be judged earlier on 2018-2021, if the owner approves getting those prices.

**The lab run of 2026-12-10 is not the rerun asked for below.** The live folder was still on the code of 2026-12-07,
before the size fix, so its large/micro columns carry the old error (days to cover, large caps, best minus worst fifth:
-7.49 points there, +0.9 with the day's own size).

**The day's size in `fundamental_lab` (2026-12-08).** Market cap = the share count filed by the day x the close put back
on that count's split basis. The basis is measured: FINRA's average volume is as traded, the store's is split-adjusted,
and their ratio is the split (`volume_splits`). Share counts alone cannot tell a split from issued shares. A split that
cannot be measured, or a count more than ten times today's on the same basis (filed in thousands: Beam Global 2022),
leaves the size unknown. Over 289,173 observations (42,215 have no share count):
- 235,350 have a size, 11,608 that had one are now unknown;
- 12,861 move from large to micro and 215 from micro to large;
- the sub-$1 flag changes on 9,233, because the day's traded price comes from the same measure.

The trailing P/E and Petros's DCF upside use the same size. **Every large/micro split, low-price and P/E reading of the
lab in this document (the factor and insider tables, sections 18, 20, 21 and 22) is from before this fix** and must be
read again after the lab's next run.

## 16. Owner's decision, 2026-12-02: buying back after a held position's stop, in shadow

On the F4 proposal (class stop +1.08% against +0.26% per position on 75 whole windows, 95% interval [0.25, 1.48]) the owner said yes with a note: a re-entry should follow when the position can bear it and the numbers support it, and Sokratis could help; he asked for the shadow only. The live stop in `alpaca_multi_day_monitor.py` is unchanged; changing it is a separate, explicit approval. `reentry_shadow.py` (rules written before its first run on 2026-12-03): after a stop, the first of the stop session and the next four closes back beyond the stop level, with the thesis standing on that night's board (`thesis_exit.thesis_break`) and no market shock against it, re-enters at the next open for 5 sessions with their stop. It is judged once, on the first 30 mature re-entries of the class-stop replay (>= 10 entry sessions), with the section 8 test plus a 95% interval of the excess resampling whole sessions above 0, deadline 2027-02-26. Jarvis check `reentry_after_stop` raises every final verdict - a pass, no clear gain, or the deadline without the sample (owner 2026-12-04: every shadow's verdict reaches him) - never the collecting ones; Sokratis teaches each trader his own re-entries as a measurement that changes nothing. First read 2026-12-03: 80 class stops, 41 mature re-entries on 7 sessions, excess +2.81% against SPY, interval [-1.75, 5.58], collecting.

## 17. Owner's question, 2026-12-04: the direction change as a second guard of a held position's profit

The owner, after seven Yankos `support_bounce_swing` longs closed in profit on a direction flip on 2026-12-03 (ATRO +8.8%, FIX +8.7%, EME +6.1%, TWLO +3.5%, ZVRA +3.3%, NSSC +3.3%, ZWS +3.0%) and with MU +22% on a month hold: the stop only cuts losses and a held position has no take-profit; could the change of direction be the second mechanism? Two live exits fit his words and are different things: `thesis_direction_flip` is the stock's own direction (an opposite candidate on the trader's board tonight; week and month holds only, not quarter) and `market_shock` is the market's mood (SPY beyond 2 x ATR against the position, or calm turning volatile; every hold). MU is a month hold: both already guard it.

**Question.** When a held position is already in profit, does a flip or shock exit keep more than holding on to the end of the window under the live stop? Profit is measured at the decision, in daily ATR(14) units (MU: 22.2 / 11.8 = 1.9 ATR); everything in excess over SPY; whole windows only; intervals resample whole sessions.

**1. Real paper positions** (`paper_positions_closed.jsonl`, fill when read; the counterpart is `stop_shadow`'s held-on replay). Flip: 65 exits, 22 mature (20 of them shorts); exit minus held-on +0.81 points over SPY (held-on minus exit -0.81), 95% [-2.52, 4.28] resampling exit sessions (11 days). In profit >= 1 ATR only 4 are mature. Shock: 148 exits on three days (10/30, 11/05, 11/20); the 16 mature ones all left on **one** day, 11/20 (15 shorts, closed by the "volatile" reading). Their raw -6.42 points (`stop_shadow`'s "strong sign", interval [-9.20, -3.22] resampled by entry day) is -1.29 over SPY and is one market event: it cannot carry an interval. In profit >= 1 ATR, 7 are mature.

**2. Archived nightly boards** (46 nights, 2026-09-22..12-02; every candidate of Yankos and Periklis replayed for 5 and 20 sessions with the class stop; on every night it is still open: profit at the last close, opposite candidate or not, and the forward excess from the next open to the end = held-on minus exit). At >= 2 ATR, held-on minus a flip exit: week -0.15 [-1.12, 0.75] (225 flips, 26 nights), month +0.20 [-1.42, 1.51] (938, 29); at 1-2 ATR -0.14 and +0.34, intervals of the same width; `support_bounce_swing` long the same picture. Against the nights without a flip at the same profit, the flip adds nothing (month >= 2 ATR -0.96 per night [-2.87, 0.74]). Positions >= 2 ATR in profit gave a little back whatever the board said (no flip: week -0.40 [-0.69, -0.14], month -0.59 [-1.13, -0.06]; overlapping windows, so the intervals are too narrow) - a take-profit effect of one autumn, not a flip effect.

**3. Four years of lab signals** (`strategy_lab_legacy_signals_latest.csv.gz`, 2022-10..2026-10, entry at the signal close, 20 and 60 sessions with the class stop; 21 shock days against a position). `support_bounce_swing` long, held-on minus a shock exit: >= 2 ATR +0.40 [-0.63, 1.49] (month), +0.61 [-1.41, 2.18] (quarter); 1-2 ATR +1.89 [0.31, 3.50] and +1.84 [-0.48, 4.07]. Over four years the shock exit did not protect profit; if anything holding did better. Positions in profit without a shock kept earning (+0.46 to +1.02 over SPY to the end).

**Looks.** About 70 cells (8 + 2 real, 24 board, 32 four-year, 3 first read below); at 95% three or four intervals clear of zero are expected by chance. Six did, in no consistent direction.

**Verdict.** No evidence that either exit locks in more than holding when the position is in profit: the flip is a neutral exit on average (it neither helps nor costs), the shock exit has a four-year record against it in profit and a real record of one day. The seven exits of 12/03 were in profit when they closed; whether they were right is unknown until their windows end (they are in the report below). Nothing changes in the monitor.

**Shadow measurement (pre-registered 2026-12-04, before the quarter arm was ever run): `profit_lock_shadow.py`.** Three arms, each event against the same position held on under the live stop to the end of its window, in excess over SPY (exit minus held-on; positive = the exit kept more): `flip_in_profit` and `shock_in_profit` - the live exits taken >= 1 ATR in profit at the decision (information: they are already live) - and **`quarter_flip`**, the candidate new mechanism: a quarter hold >= 1 ATR in profit at the last close, with an opposite candidate on its trader's board that night, would leave at the next open (no board, or the stock not on it: unknown, no exit). Each arm is judged once, on its first 30 mature events from >= 10 exit sessions, counting only exits from 2026-12-04 (earlier ones are described, never judged), and only when no earlier event is still running: mean >= 0.5 points, Wilson lower bound of "exit better" > 50%, and the interval of the mean (resampling exit sessions, 98.3% for three arms) above 0; deadline 2027-04-30. Jarvis check `profit_lock_flip` reads the `quarter_flip` verdict and raises every final one (pass, no clear gain, deadline) to the owner, never the collecting ones; turning it on stays the owner's decision, with tests. Sokratis teaches each trader the record as a measurement that changes nothing. Report: `output/paper_learning/profit_lock_shadow_latest.md`, run with the nightly learning evaluation.

**First read 2026-12-04** (all before the registration date, so none of it is judged): 33 quarter holds would have met the rule (32 Yankos longs, 13 exit days, 11/03-12/02, median profit 1.5 ATR); exit +7.06% against held-on to the last close -2.51%, +7.13 points over SPY, 95% [0.80, 11.30]. It is the one favourable sign in this analysis, and it is in sample, not mature (held-on runs to the last close of quarter windows) and mostly from the days before the November falls. The live arms: flip in profit 4 mature (-3.25), shock in profit 8 mature from one day (+0.84). Collecting.

**Code review 2026-12-04 (code-review session).** The quarter arm compared the flip with the position held on under the stop alone, but quarter holds also leave by the live market-shock and thesis exits: 24 of the 33 first-read events were positions a shock exit had already closed (and one an owner close) before the flip could come. A flip now counts only before the position's real close by another live rule (at the same open only for a shock, which leaves in the last 15 minutes; closed with no known time = unknown). First read again: 8 events, exit minus held-on +2.38 over SPY, all still running - the +7.1 sign above was mostly that overlap. Two judgement fixes, before anything was judged: the judged sample takes whole exit sessions (the cut at 30 could split a day by input order), and an event with no held-on replay (no bars, entry or ATR) stays unknown instead of holding the judgement until the deadline. The test and its thresholds are unchanged.

**Verdicts locked (owner 2026-12-04).** The re-entry measurement (section 16) and the three profit-lock arms keep their first final verdict (a pass, no clear gain, or the deadline without the sample) with its judged sample in `data/shadow_verdict_locks.json` (`shadow_verdict_lock.py`); later data never change it, and what today's data would say is shown beside it for information. A deadline verdict reopens only if the owner extends the deadline in the code; re-judging a pass or a no is his call (the entry is removed by hand, with the reason in the commit). The re-entry judgement also takes whole entry sessions now, as the profit-lock arms do (owner 2026-12-04): the cut at the 30th re-entry no longer splits a day by input order; nothing judged yet.

**Closes that filled a later session (bug fix of the measurement, owner's yes 2026-12-14).** On 2026-11-26 and 2026-12-03 the closing orders of 23 held positions were canceled or rejected and the next session's preflight closed them. The ledger records are repaired by `late_close_repair.py`, and `flip_shadow`, `stop_shadow`, `reentry_shadow` and `profit_lock_shadow` read the order that really closed the position: its price, and SPY and the stop date from the session it really left in. No rule, limit or criterion changed: a flip and an arm's registered day stay on the day of the decision.

**Four same-day trades no one closed (owner 2026-12-15: "write them").** On 2026-10-22 the launcher found no submitted orders and started no monitors, Miltos entered later, and INCY, ROKU, MIAX and AMD were closed the next morning; their records had no result. `late_close_repair.py` writes it for record ids given by hand, after checking the closing order against the order that opened the position. The record keeps `holding_class` day (the plan it was opened with), and says what happened: the real fill, `exit_session` 2026-10-23 and `exit_reason` `late_close`, never `end_of_day`. They say nothing about a strategy or a same-day hold, so a `late_close` trade is judged nowhere - strategies, holding classes, control team, categories, lessons, replay, Jarvis's loss rules - and has its own line in the learning report (owner's decision 2026-12-15: "yes, apart", "yes, out"; one test, `late_closes.closed_late`). The same goes for any same-day trade left open by mistake again: the ledger writes `late_close` when nothing had decided to close it in its session. Still judged: the 23 held trades repaired at their fills and BB, BMI, ETON of 2026-12-11, whose close was decided and only filled later. Without this, MIAX alone would have been the 30th `rsi2_mean_reversion` short and would have opened a lesson. The shadow holds are measured from the entry, so they are unchanged.

**Every shadow reaches the owner (owner 2026-12-04).** Asked that the shadow measurements notify Jarvis so he looks at them: every shadow with a verdict is a Jarvis check, listed in the daily report's «Έλεγχοι» on every pass. A final verdict - pass, no clear gain or the deadline without the sample - becomes a proposal for his yes / no / later (`reentry_after_stop` and `profit_lock_flip` now raise all three, as `flip_shadow_s8` and `news_shadow` already did; `F4_held_positions` raises every non-collecting verdict); collecting stays a report line. The FINRA short interest follow-up (section 15: the confirmatory test and step B) has a check due on 2026-12-19, after P1.

## 18. Owner's decision, 2026-12-04: Giannis piece by piece, v2 in shadow, and his weekly self-review

The owner turned to the fundamental agents, starting with Giannis ("ναι, από τον Giannis"; then "ναι, και τα δύο": a five-year test of every piece and a v2 score in shadow).

**Live record (read-only first look, 48 entry sessions 2026-09-18..12-02, 53,360 archived rows, excess over SPY).** The live score barely ordered the stocks: rank IC ~0.02. The tiers made a hump: at 20 sessions the median Core did -0.9% against Speculative +2.6%. Core was still the worst tier within sectors (Core minus Avoid -1.0 points [-1.6, -0.4], overlapping windows). Core is 37% technology, with the highest revenue growth and margins.
- Less penalty and larger size went with better results.
- The rule base was slightly positive.
- Liquidity points were negative and the catalyst gave nothing.
- Revenue growth and margin were strongly negative this autumn, against the five-year lab: a regime, not acted on.
- About 100 looks; one market.

**Five years, point in time (`fundamental_lab.py`, `output/strategy_lab/giannis_components_latest.md`; 5,282 companies, 289,448 month-start observations, 2021-11..2026-12, excess against the day's median).** The lab rebuilds each live piece from the SEC facts filed by that day: the rule base, the liquidity points (cash, debt, operating and free cash flow), the low-price and stale-report penalties, and the partial score they add up to. The catalyst (no local 8-K item history), smart money, the risk level and the flag/unknown penalties cannot be rebuilt.
- Rule base: rank IC +0.105 (t 8.9) at 60 sessions.
- Liquidity points: +0.142 (t 9.1). Driven by operating cash flow > 0 (+6.0% [2.5, 8.5], 6/6 years) and free cash flow > 0 (+4.2%). Net cash > 0, worth 1.5 points, has no edge (-1.6% [-3.2, 0.6], 2/6).
- Low-price penalty: no edge. Stocks under $2 even did better (+6.1%), but survivorship (today's companies only) makes that unreliable.
  - Code review 2026-12-04: this reading used a day price that compared the day's share count with today's in one step, so years of dilution (the penny stocks that dilute, then reverse-split) read as a split and priced those stocks too high - too few of them counted as under $2. Fixed in 08b1ae1 (`split_factor`: only filing-to-filing jumps beyond the split ratio). Re-run 2026-12-04 with the fix: 23,994 observations under $2 instead of 20,258; the penalty's rank IC 20/60/120 sessions +0.028 (t 2.73) / +0.017 (t 1.32) / +0.007 (t 0.48), was +0.018 / +0.004 / -0.010 - still **no edge** at the lab's 60-session test; a 20-session hint in the penalty's direction, one look among many, not evidence. Stocks under $2 still did better than those above on the mean (+4.82% [1.87, 8.84], was +6.11%), survivorship as above. The other pieces are unchanged (partial score IC +0.139). The reading stands: the low-price penalty has no five-year evidence either way.
- Stale report: small (IC +0.017).
- Partial score: +0.138 (t 9.1). In the live tier limits Avoid < Speculative < Selective, but Core (>= 7.5, ~1,100 observations) sits below Selective (+3.6% against +4.2% at 60 sessions): a small hump at the top even over five years.
- Piotroski share: +0.144 (t 7.6).
- **Giannis v2: +0.159 (t 8.0), best minus worst fifth +7.5% [3.7, 10.4], 6/6 years, quintiles in order (-3.3% to +4.0%).** The best of the pieces. Its components were found on the same data, so this is the in-sample ceiling, not proof.

Reading: what Giannis can be checked on works over five years. The autumn's disorder sits in the pieces with no history (catalyst, smart money, risk level), in the top of the tiers and in the market of these months. Candidates to fix after P1, each the owner's call with tests: the 1.5 points for net cash (no edge), the low-price penalty (no evidence), and Core's top limit.

**Giannis v2 in shadow (`giannis_v2.py`, pre-registered 2026-12-04 before any live v2 value existed).**
- Definition: the mean of the run's percentiles of the rule score, long_quality, avoid (reversed) and the Piotroski share. At least 3 of the 4 must be known, otherwise v2 is unknown.
- Recording: Giannis writes `giannis_v2` (score, top 20% / middle 60% / bottom 20% label) next to his score every night and never in it. `outcome_evaluator` judges the label like every shadow factor. The lab uses the same function.
- Test: from the first night with v2 (2026-12-05), per entry session, the 10-session excess of v2's top fifth minus its bottom fifth, against the same spread of the live `score_final`. Judged once at 40 sessions with whole windows: mean difference >= 0.5 points with a 95% block-bootstrap interval above 0, and v2's own spread above 0. Deadline 2027-04-30.
- Jarvis check `giannis_v2_shadow` raises every final verdict. Replacing the live score stays the owner's decision, with tests, after P1.

**Giannis's weekend self-review (`giannis_review.py`, Jarvis check `giannis_weekly_review`, Saturday's nightly).** The owner's words: «να τα κοιτάει κάθε τέλος της εβδομάδας και να μαθαίνει από αυτά, ώστε να ξεκινήσουμε την κριτική του ικανότητα». Every weekend Giannis writes `output/giannis/weekly_review_<date>.md` with:
- his own tiers' record per horizon (best minus worst, and whether Core was worst and for how many weekends in a row);
- every shadow next to his score, with its live ordering (description) and its five-year verdict;
- plain-sentence self-critique (no model);
- what he would take.

A shadow counts as proven only when its own one-time pre-registered test passes (today: v2's test). A weekly ordering is never proof. "Would take" is a rehearsal, as with the traders' advice (owner 2026-11-30): written, nothing reads it. Wiring a proven shadow into the live score is done with Claude after P1, with the owner's yes on its bounds; Jarvis raises it.

## 19. Owner's request, 2026-12-04: Petros, the same way

("ωραία, ξεκίνα με τον Πέτρο".) Petros's fundamental-only verdict is Giannis's `score_final` minus his own penalties: stale fundamentals -1, High risk -1.5, Medium -0.35, not common stock -1.5, unknown fields up to -1, negative owner feedback -0.4. The verdicts: candidate >= 8, manual_review >= 6.25 (both need not High risk and common stock), watch >= 4.5, otherwise reject. The DCF valuation and the "priced in" reading are written beside the score, not in it. **His verdict is the gate to the traders.** Only candidate and manual_review are `execution_ready` (`research_readiness`, then `fundamental_research_packet.enforce_execution_gate`): 371 of 1,233 on 2026-12-02.

**Live record (the same 48 entry sessions as section 18, median excess over SPY).**
- Verdicts at 20 sessions: watch +2.8%, reject +1.4%, candidate +0.9%, manual_review +0.6%.
- The gate: what it passed did worse than what it blocked, -0.57 points at 10 sessions [-0.91, -0.26] and -1.41 at 20 [-2.33, -0.06] (overlapping windows). Within sectors the difference shrinks to -0.1 [-0.5, 0.7] and -0.7 [-1.2, 0.1]. The gate passes only Giannis's Core and Selective names, so it inherits Core's autumn (section 18).
- `petros_score` rank IC ~0.01. His penalties add nothing (IC ~0).
- DCF upside: IC +0.05 at 20 sessions (t 1.2).
- The expectations burden (how much is priced in) is reversed: a heavier burden did better, IC -0.10 (t -2.8). Momentum this autumn.

**Five years (`fundamental_lab.py`, `giannis_components_latest.md`, section "Petros").**
- The gate rebuilt on the partial score (>= 6.25): pass against blocked +2.7% [1.4, 3.9] at 60 sessions, 6/6 years. The gate works over five years, not this autumn.
- His base-scenario DCF as upside over the market cap: rank IC +0.040 (t 2.5), best minus worst fifth +2.4% [0.8, 3.8], 6/6 years. Coverage is 20%, because cash and debt must be known.
- Positive free cash flow (a valuation at all) against none: +4.2%.
- Giannis v2 orders far more strongly (+7.5% best minus worst fifth).

**Bug fixed (`petros_agent.load_shadow_model`).** Both nightly runners pass `--no-model` to keep the legacy model out of the score, and that switch also dropped the fundamental-only shadow model. So from 2026-11-17 to 2026-12-04 no shadow probability was recorded (0 of 76,591 rows). The switch now leaves the shadow alone; no score or verdict changes. `jarvis_models` judges the model by its walk-forward AUC, which was unaffected: 0.584 on 2026-12-03, below the pre-registered 0.60.

**Found, not changed (the valuation feeds the gate, which reaches orders: after P1, the owner's call).** `deterministic_valuation.assess` reads an unknown cash or debt as 0 (`or 0.0`), against "unknown stays unknown".

**Petros's gate from Giannis v2, in shadow (owner 2026-12-04: «ναι, φτιάξε την πύλη του Petros από το v2 σε shadow»; `petros_gate_v2.py`, pre-registered before any value was recorded).**
- The gate: a name passes when its Giannis v2 score is in the top 40% of the run's names with a known v2, it is not High risk and it is common stock (today's two conditions). Without a known v2 the name is unknown and in neither group.
- Recording: Petros writes `petros_gate_v2` (passes, v2 score and rank, today's gate) on every decision. `research_readiness` and every verdict are untouched.
- Test: from 2026-12-05, per entry session (the first session that opens after the run started; the same mapping as `giannis_v2`, now shared as `giannis_v2.archived_entries`), the mean 10-session excess over SPY of three groups: what the v2 gate passes, what today's gate passes, and what the v2 gate blocks. A session counts with at least 30 names in each group. Judged once at 40 sessions: v2 gate minus today's gate >= 0.5 points with its 95% circular-block interval above 0, and the v2 gate's passes above its blocked names. Deadline 2027-04-30.
- The verdict is locked. Jarvis check `petros_gate_v2_shadow` raises every final verdict. Making it the real gate is the owner's decision, with tests and after P1 (the packet is a release-manifest file).

**Petros's weekend self-review (owner 2026-12-04: «ναι, φτιάξε και την εβδομαδιαία αυτοκριτική του Petros»; `petros_review.py`, Jarvis check `petros_weekly_review`, Saturday's nightly, `output/petros/weekly_review_<date>.md`).** As Giannis's, it covers:
- his four verdicts per horizon, manual_review included (the outcome check's order leaves it out: `outcome_evaluator.LABEL_ORDER["petros"]` is candidate, watch, reject - noted, not changed);
- his gate: the count-weighted median of what passes (candidate, manual_review) against what is blocked (watch, reject), whether it passed worse names, and for how many weekends in a row (unknown when either side is unknown);
- his shadows: the v2 gate's test, the fundamental-only model's walk-forward AUC against the pre-registered 0.60, and the five-year gate and DCF;
- plain-sentence self-critique, and "would take" only on a passed pre-registered test (the v2 gate) - a rehearsal that nothing reads.

First read (dry run, 2026-12-04): at 20 sessions the gate passed +0.48% against +2.54% for the blocked names; manual_review is his worst verdict; the model's AUC is 0.586, below 0.60; the v2 gate is collecting.

**Review of 2026-12-12 and the owner's "κανε οτι δουλειες χρειαζονται" (2026-12-13): bug fixes, stricter only (report `docs/agent_reviews/2026-12-12/petros.md`).**
- Unknown cash or debt is no longer 0. `deterministic_valuation.assess` returns `not_assessed` (cash/debt in `missing`) when either is unknown; a known 0 is still a value. The peer EV/Sales value needs both too, while the P/E value needs neither. Exposure over the autumn: 310 of 45,177 valuations (0.7%), none of them passed the gate.
- An unknown risk level is no longer a default "Medium". Petros reads it as `primary_data_freshness.risk_level` does for the traders and Koulis (`Unknown`). It is scored like Medium (-0.35), is never candidate or manual_review, and has Low confidence. `research_readiness` blocks it with `risk_unknown`. There were 0 such names in the latest run, so no verdict of P1 changes. Not changed: the v2 gate shadow still reads "not High", as it was pre-registered.
- The weekly checks now run on the weekend's nightly pass, Saturday's or Sunday's (`jarvis.is_saturday_nightly`), once a weekend (`jarvis_checks.weekly_done`: output written within 4 days). Before this, the Saturday run of 12-05 ended on Sunday evening and no weekly self-review (Petros, Giannis, Babis, the other agents) was ever written. Jarvis is not in the release manifest.
- The live evidence, 45 entry sessions at 10 sessions:
  - The gate passes as it blocks: +0.01 [-1.1, +1.3].
  - manual_review did worse than watch: -0.8.
  - watch did better than reject: +1.0 [+0.6, +1.4], Holm 0.001.
  - Medium risk did worse than Low: -0.6 [-1.0, -0.25], Holm 0.02.
  - The expectations burden is reversed: IC +0.09.
  - The DCF level: IC 0.00.
  - A valuation at all (positive FCF): +2.1 [+1.5, +2.6], Holm < 0.001.
  - Proposals for after P1, all the owner's call: three gate variants in shadow (positive FCF required, manual_review only without Medium risk, candidate only) and a DCF v2 with the discount from WACC. Nothing else changed.

## 20. Owner's request, 2026-12-04: Babis, the same way

("μετά ξεκίνα με τον Babis".) Babis classifies and routes every listed symbol and keeps the shortlist as an index-style membership: a company enters at a stage-1 rule score of 70 and stays until below 55 (`docs/SHORTLIST_MEMBERSHIP.md`). He also sets the risk level that bars Core and Petros's gate (`monitor_core.evaluate_risk_level`). The level counts five flags: debt/equity > 150, current ratio < 1, operating cash flow < 0, free cash flow < 0, price < $1. Three or more flags is High, one or two is Medium. An unknown input raises no flag.

**Live (the same 48 entry sessions, median excess over SPY).**
- The shortlist against the eligible companies left out (`universe_eligibility`, ~3,400 a night): members +0.9% against -1.3% at 10 sessions, a difference of +2.2 [1.8, 2.6]; at 20 sessions +4.4 [3.9, 4.9] (overlapping windows). The membership works.
- Risk level on the shortlist: High (about 380 rows) -3.5% at 10 sessions, Low minus High +4.3 [2.9, 5.7]. Medium did the same as Low (+0.0 [-0.2, 0.3]), yet Giannis takes 1 point off Medium and Petros 0.35.

**Five years (`fundamental_lab.py`, `output/strategy_lab/babis_components_latest.md`).**
- Membership at 60 sessions: members (>= 70) against 40-70 +1.2% [0.5, 1.8], 6/6 years; against < 40 +4.2% [2.5, 5.6]; the stay band (55-70) against < 55 +2.8% [1.1, 4.1], 6/6. The entry and exit structure is supported.
- Risk level at 60 sessions: Low +2.6%, Medium -0.7%, High +1.0%. Low against Medium +3.4% [1.5, 4.9], 6/6, so over five years Medium is worse; this autumn it was not. Low against High +2.4% [-1.8, 5.6], not settled; High recovers at 120 sessions (+4.3%).
- Each flag, without against with, at 60 sessions:
  - negative operating cash flow +6.0% [2.5, 8.5], 6/6 - the strongest;
  - weak current ratio +2.2% [0.5, 4.1], 4/6;
  - negative free cash flow +4.2% [1.1, 6.5], 5/6;
  - **high debt/equity reversed: -1.0% [-1.8, -0.0], 2/6** - companies over 150 did slightly better, as in the rule lab (F-items: its rule weight is already 0);
  - code review 2026-12-04: the first reading counted a flag whose own input was unknown as "without the flag" (D/E unknown for about half the rows: no SEC debt fact; FCF unknown without capex). Re-run with unknown = left out (`babis_checks`): the figures above. Debt/equity is still reversed but weaker (was -2.2% [-3.1, -1.0], 1/6) and only just clear of zero; negative FCF is now clear (was +2.3% [-0.4, 4.3]). The risk-level rows are unchanged (as live, an unknown input raises no flag);
  - price < $1 reversed (-6.3%), but only survivors are in the price store, so unreliable.

Reading: Babis's membership is sound, live and over five years. His risk level is carried by cash flow and liquidity. The debt/equity flag points the wrong way (weakly, after the review's re-run) and should not raise risk. Candidates after P1, the owner's call with tests: drop the debt/equity flag, and re-weigh Medium in Giannis/Petros, since over five years it is worse than Low (keep the penalty) but this autumn it was not (watch it). Classification quality is not judged by returns; the review desk had 61 open items on 2026-11-19.

**Babis's weekend self-review (owner 2026-12-04: «φτιάξε και την εβδομαδιαία αυτοκριτική του Babis»; `babis_review.py`, Jarvis check `babis_weekly_review`, Saturday's nightly, `output/babis/weekly_review_<date>.md`).** As Giannis's and Petros's, it covers:
- the membership bookkeeping (active members, shortlist names outside the membership, the week's additions and removals, weekends without an addition);
- the membership record: members against the eligible companies left out, over the last 20 entry sessions with whole 10-session windows;
- the risk-level record on the shortlist;
- the classification desk's open items and their change;
- the five-year band and flags, with plain-sentence self-critique and "to propose" for flags the lab finds reversed.

Babis has no pre-registered shadow yet, so he adopts nothing. The run-to-session mapping is shared as `giannis_v2.session_runs`.

**Found while building it (not changed, needs its own look): the membership file records no additions.** Every nightly since the seed of 2026-10-01 logs "0 added". 285 names entered the shortlist since then, and 309 of the 1,229 on 2026-12-04 are not active members. For them the entry threshold (70) applies every night instead of the 55-70 stay band - the flipping the membership was built to stop. Removals are recorded. **Root cause and fix (owner 2026-12-04: «ναι, ψάξ' το»).** Stage-1 rows carry the symbol under `symbol` (`build_scan_row`), but the membership update read `row.get("ticker")`. So it received an empty list every night: no addition could be recorded, members dropped only when scanned and excluded, and every other member was marked "not scanned". `us_equity_monitor.membership_tickers` now passes the stage-1 symbols, with tests (a research file, not in the release manifest).

Expected on the first nightly after the fix: the shortlist names that are not members (about 300) are recorded as added once. From the next night they keep the 55-70 stay band, so names in the band stop dropping out. This is the behaviour the owner decided on 2026-10-01. The shortlist may grow a little as names in the band stay; Babis's weekend review shows it.

First read (dry run, 2026-12-04):
- members +1.6 points over the left-out companies (20 sessions to 2026-11-19);
- risk medians Low +1.16%, Medium +1.08%, High -1.71%;
- debt/equity flag reversed over five years;
- desk 62 open.

**Review of 2026-12-12 and the owner's «κανε οτι αλλαγες χρειαζεται» (2026-12-13): the membership's data-gap bug fixed, the risk level's unknown inputs made explicit and its proposal put in shadow (report `docs/agent_reviews/2026-12-12/babis.md`).**

The fix a213ea4 works: 308 additions on 2026-12-05, then 7 by 12-12, and no shortlist name outside the membership.

*Bug fixes (research files `us_equity_monitor.py`, `shortlist_membership.py`; not in the release manifest).*
- **A data gap removed members.** A missing value fails its rule against the full weight. So one night of missing data scored a member 0 or 10 and removed it, and the next night it needed the entry threshold. This broke the documented "a data failure never removes a name". Out of 126 member exits in 79 nights, 5 were one-night drops (BAP 78.9 -> 0 -> 78.9, BKNG 63.2 -> 10.5 -> 63.2, INTR, WING, BWMX); 3 never came back. Now:
  - a member below its threshold only because rules had no data (`shortlist_membership.undetermined`: the missing rules passing could still reach it), or below the minimum coverage, is *held*;
  - a held member stays a member, is not listed that night, is marked `data_gap_at`, and appears in `membership.held_data_gap` / `membership_data_gaps`;
  - a real fall below 55 with known data still removes.
- **Coverage is checked before the score.** The score can never exceed the coverage, so the 50% coverage filter never fired. About 110 companies a night with no data were logged as "composite 0 < 70", and are now logged as `below_min_fundamental_coverage`. A newcomer's outcome is the same either way: it is left out.
- **Stale members leave.** Six seed members were never scanned again after 2026-10-01 and stayed active forever. A member without a result (not scanned or held) for 14 days in a row now leaves with the reason `no_result_14_days`.
- **Stale marks are cleared.** `not_scanned_at` is cleared when the member is seen again (930 active members still carried one).
- **More events kept.** Events kept: 1,000 -> 5,000.

Expected effect: members are kept through one-night gaps, so a few more names keep the 55-70 band. None of these files is in the release manifest; the effect reaches the shortlist, not any order rule.

*The risk level: unknown made explicit, proposal in shadow (live level unchanged inside P1).*

The five-year lab, 289,007 month starts, 60 sessions, Holm in each family:
- **"Low because the inputs are unknown".** At most 2 of the 5 inputs known did -3.72% [-4.85, -2.64] against a Low with at least 4 known, 6/6 years, Holm p < 0.01. It holds at 20 sessions (-1.57) and at 120 sessions (-6.30). It is strong in small caps (-6.44) and borderline in large ones (-1.29 [-2.40, +0.05]). Against Medium it is +0.42 [-1.29, +1.87], i.e. it behaves like a Medium.
- **Without the debt/equity flag.** Low against Medium is +3.78 [1.63, 5.32], 6/6, Holm 0.004 (+3.42 with the flag). A Medium made only by debt/equity did -0.62 [-1.36, +0.33] against Low.
- **Membership.** In the 55-70 band, members kept by the band against same-score non-members: -0.12 [-1.12, +1.02]. The band costs no return and cuts monthly membership flips by about 25%.
- **Live, 45 sessions.** Low with few inputs known: -1.13 [-3.63, +0.93] against Low with them known. Same direction, not settled.

What changed: every shortlist row now carries `risk_inputs_known` (the known inputs of the live level) and `risk_level_shadow` (`monitor_core.evaluate_risk_level_shadow`). The shadow level is "Unknown" when at most 1 of the 4 balance-sheet/cash-flow inputs is known; otherwise the live counting without the debt/equity flag. Nothing reads it.

**Pre-registered test (2026-12-13, before any data).**
- Babis's weekend review (`babis_review.shadow_risk_record`) measures shadow Low minus shadow Unknown: the mean over entry sessions of the median 10-session excess over SPY.
- It is judged once 20 sessions have both levels, and it passes at >= 0.5 points.
- Adoption is the owner's call after P1. Adopting means changing the live level in `evaluate_risk_level` together with how Giannis, Petros and Core read "Unknown"; that is a change with Claude and with tests.

Not changed (owner's call after P1): the live risk level, the Medium penalty, the entry and exit thresholds. On thresholds, the five-year curve is flat above a score of ~58; 70 is a size choice, not a return line.

Open: the classification desk has 69 open items, 32 of them since September (seen 77 times). The 46 symbols on the `classification_review` route get no fundamental research meanwhile.

## 21. Owner's request, 2026-12-04: the sector agents, the same way

("ωραία, ξεκίνα με τους agents των κλάδων"; then "ναι, δοκίμασέ τα".)

**What they do and who reads it.** For each shortlist company the sector agents publish a Sector Context Packet with the business model, risks and catalysts (verbatim 10-K sentences), sector KPIs from SEC XBRL and a same-SIC peer group. On the 2026-12-04 nightly 1,170 packets were published and 49 companies were unroutable. Evidence tiers: 7 complete, 891 adequate, 181 partial, 91 insufficient. 945 companies had sector KPIs (corrected 2026-12-29: that count includes sentences of the 10-K; about 263 had a figure) and 1,005 had a peer group. In September every field was empty.

Nothing downstream reads them for a decision: not Giannis's score, Petros's verdict, the readiness gate or the traders. Giannis keeps only the packet id, and its KPI reconciliation is "pending"; Petros takes his DCF peers from Giannis's own sector rows. Their work had no job and no measurement.

**Five years (`fundamental_lab.py`, `output/strategy_lab/sector_kpis_latest.md`).** Five numeric KPIs, point in time, each in the literature's direction, fixed before the first run. Each is measured overall and within today's Babis subcategory (ranked among like companies).

| KPI | coverage | rank IC (t), 60 sessions | best - worst fifth | within subcategory | verdict |
|---|---|---|---|---|---|
| Stock-based pay / revenue (less is better) | 55% | +0.112 (5.0) | +4.8% [0.9, 7.6] 6/6; large caps +3.5% [-0.6, 6.7] 5/6 (*) | +0.088 (5.6) | passes |
| Cash runway of companies burning cash (more is better) | 32% | +0.114 (15.2) | +8.7% [7.3, 10.3] 6/6; large caps +3.2% [1.3, 5.5] 4/6 (*) | +0.103 (13.3) | passes |
| Inventory growth minus sales growth (less is better) | 35% | -0.002 | +0.8% [-0.3, 1.9] 3/6 | -0.004 | no edge |
| Growth of remaining performance obligations | 12% | +0.037 (2.2) | +2.2% [0.2, 4.5] 3/6 | +0.039 (3.0) | does not pass (**) |
| Premium growth (insurers) | 2% | +0.011 | +2.0% [-0.6, 4.8] | -0.004 | no edge |

(*) Corrected 2026-12-29 from the review of 2026-12-12: the first figures (+6.5%, +13.4%) sorted companies by today's size; these use the size of the day.
For stock-based pay the large-company interval contains zero.
(**) Corrected 2026-12-29: written as "passes, weakly" with t >= 2 alone. With Holm over the ten looks p is 0.14 (0.10 within subcategory).

Notes:
- Stock-based pay holds in most subcategories (for example capital goods +0.156, consumer staples products +0.195, healthcare care +0.157).
- The runway holds in every subcategory measured except resources: software +0.192, banking/credit +0.194, therapeutics +0.085 (t 9.5).
- Both overlap with the cash-profitability factors already in Giannis v2 (a burning company is low on cfo_to_assets). Whether they add to v2 is not tested yet.
- Survivorship applies (today's companies, today's classification).
- Looks: 5 KPIs x 2 (overall and within subcategory) judged; the per-subcategory ICs are description.

Reading: two sector KPIs carry real five-year information - how much of revenue goes to stock pay, and how long the cash lasts for a company burning it. Inventory and premium growth do not. The qualitative fields cannot be judged by returns.

Proposed next, the owner's call: the two KPIs in shadow next to Giannis (tags like the v2 parts, ranked within subcategory), and a test of whether they add to v2. If they do, a v2 variant with a pre-registered test. Nothing changes in the score.

**Code review 2026-12-04 (712a2b7).** Three fixes after the figures above were run: the cash runway now uses the cash at the end of the same period as the burn (an older, larger balance overstated it), inventory growth is compared with the sales growth of the same year, and a subcategory with fewer than 20 known values that day gets no within-subcategory rank (two or three companies ranked 0 and 1). Re-run 2026-12-05 with the fixes: nothing moved - stock-based pay IC +0.112 (t 5.0), cash runway +0.115 (t 15.1, coverage 31%), RPO +0.037 (t 2.2) pass as before; inventory and premiums still no edge; within subcategories runway +0.108, stock-based pay +0.089, RPO +0.033 (t 2.4). Every verdict is unchanged.

## 22. Owner's request, 2026-12-04: the traders' candidates against Giannis v2

("ωραία, ξεκίνα με τους traders"; he chose "Υποψήφια × v2".)

**First read of the traders from the existing measures (paper learning, 2026-10-15..12-03).**
- 448 mature trades: mean +0.19%, -0.36 over SPY, 38.6% beat SPY.
- All candidates as shadow trades beat SPY 51.5% of the time; the real trades do worse.
- The losses sit mostly in the quarter holds of `support_bounce_swing` long: closed early -4.8%, mostly stops (section 14).
- Miltos helps (the approvals he did not confirm did worse). Koulis, the fundamental filter and the pre-open check show no clear difference.

**Five years (`trader_v2_lab.py`, `output/strategy_lab/trader_v2_latest.md`).** Every strategy-lab signal (1.93 million; 1.64 million with a known v2) takes its company's Giannis v2 rank at the last month start on or before the signal. `fundamental_lab.py` now writes `giannis_v2_monthly.csv.gz`, point in time; older than 45 days is unknown. Hypotheses, fixed before the first join: a long does better on the top 40% of v2, a short on the bottom 40%. Primary horizon 20 sessions, month-by-month differences, 3-month block bootstrap, Holm over 21 strategy x side tests.
- **Shorts: pooled +2.25 points [1.1, 3.4], 5/5 years.** Passes Holm: `momentum_12_1` short +2.2, `rsi2_mean_reversion` short +2.1, `mean_reversion_overextension` short +7.9, `gap_fade` short +5.7.
- Longs: pooled +0.54 [-0.06, 1.16], not settled. Passes: `gap_continuation` long +5.2 and `gap_fade` long +6.0 (the gap playbooks, where fundamentals seem to separate real moves from noise).
- `support_bounce_swing` long, Yankos's main live strategy: -0.7 [-1.7, 0.3], 0/5 years positive - a high v2 does not help that entry.
- Survivorship (today's companies only) understates the short side.
- Two pairs of legacy short playbooks share the same signals (identical rows), so 21 tests overstate the independent ones.

**Live, in shadow (`trader_v2_shadow.py`, pre-registered 2026-12-04; Jarvis check `trader_v2_shadow`).**
- Method: every Yankos/Periklis candidate on the board decided before an entry session (`reentry_shadow.board_reader`) takes its company's v2 rank, computed from that night's archived Giannis row as `giannis_v2` does. The 10-session excess over SPY is taken in the candidate's direction.
- Per session: shorts are the bottom 40% minus the rest; longs are the top 40% minus the rest; at least 10 candidates in each group.
- Test: the short side is the registered one and the long side is information. Each is judged once at 40 sessions from 2026-12-05: mean >= 0.5 points with its 95% circular-block interval above 0. Deadline 2027-04-30.
- The verdict is locked, and Jarvis raises every final verdict. Any filter in the traders (release-manifest files) is the owner's decision after P1.

First read, 2026-12-04, before the registration date and description only: the archived runs carry the v2 parts from 2026-11-16, so only 3 sessions (11-17..11-19) have whole windows. Shorts on low v2 did -4.1 points against the other shorts, the opposite of five years, in the same autumn where Giannis's top tier was worst (section 18).

**Code review 2026-12-04 (1832e31).** The pooled cells counted the legacy playbooks' identical signals more than once, and the live shadow counted a stock picked by several playbooks or both traders once per pick; both now count one trade once. Re-run of the five years: pooled shorts +2.09 [0.99, 3.14] 5/5 years on 593,596 signals (was +2.25 on 678,117), pooled longs +0.57 [-0.01, 1.17] (was +0.54); every per-strategy cell and every verdict is unchanged (six pass, as above). The live test is unchanged.

## 23. Owner's decision, 2026-12-04: a weekend self-review for every agent

(«κάνε το για όλους».) Giannis, Petros and Babis already write theirs (sections 18-20). `agent_reviews.py` (Jarvis check `agents_weekly_review`, Saturday's nightly) adds the rest. Each writes `output/<agent>/weekly_review_<date>.md` from records the ecosystem already keeps, with no new measurement, no model and no change:
- **Yankos and Periklis:**
  - their live strategies (mean excess over SPY, beat-SPY share, status) against their own candidates as shadow trades;
  - their strategy-tier verdicts and the count of Sokratis's lessons for each;
  - the v2 split of their candidates (`trader_v2_shadow`).
  - They would take the split only after its one-time pre-registered test passes: a rehearsal, because their playbooks are release-manifest files.
- **Koulis and Miltos:** their control check (what they left out against what they let through) and for how many weekends in a row it has said the same.
- **Sokratis:** whether his daily proposals were right (avoid, prefer, hold a week, close the same day).
- **The sector agents:** packets published by evidence tier and against last weekend, and the five-year verdicts of their KPIs. They also say plainly that nobody downstream reads the packets yet.

First read (dry run, 2026-12-05, the evaluation after that night's run):
- Periklis: "my `momentum_12_1` long beats SPY in only 37.2% of trades while its candidates do in 52.1% - my trades do worse than my signals".
- Koulis and Miltos: "it does not show yet that my judgement changes the result".
- Sokratis: "what I said to avoid did +1.06 points a day better than the rest - not right; prefer +0.40 - right".

## 24. Owner's decision, 2026-12-07: new lessons go straight to shadow

(«θέλω αυτά τα διδάγματα να περνούν απευθείας σε shadow», on the 353 waiting lessons of Jarvis's report.) This replaces "new lessons wait" of 2026-11-18 (section 14).

- **New lessons.** Every learning task stores a new lesson in `shadow` (`agent_learning_control_plane.SHADOW_REASON`). An existing lesson keeps its status: new evidence never revives an archived or rejected one.
- **The waiting ones.** All 353 go to shadow by a recorded decision (`docs/decisions/lesson_decisions_2026-12-07.json`: earnings_journal 110, jarvis_learning 3, paper_trading 240). Each is followed from the session after the move.
- **What does not change.** Shadow changes no score, limit, order or position. Accepting a lesson stays the owner's decision. Period P1 keeps its six pre-registered tests (`period_experiments.json`): they read their own lesson ids, so more lessons in shadow change neither their sample nor their Holm correction. No release-manifest file is touched.

**Fixed with it, because hundreds of lessons are now followed.**
- A lesson was "not confirmed" after 10 sessions even when it had no data of its own: a month hold cannot mature in 10 sessions. Each is now judged only on its own group (`paper_learning.lesson_sample`: at least 30 records from 10 sessions with a result; the smaller side where two are compared) and says "collecting" before that.
- A lesson that only its own test can judge (the held positions' stop, re-entry, P1's hold comparison) says `own_test`. P1's E1a was shown as "not confirmed" by the older follow; its real verdict comes on 2027-01-25.
- Results-journal lessons on press-release and runway tags looked for a ledger category no record carries; they now read the right one. Sokratis teaches the results lessons in shadow to the trader they name, with "agrees / disagrees / collecting".
- More than 5 lessons with the same verdict are one question on the Jarvis page, with the full list inside; a lesson the owner already answered is not asked again.
- After a period is judged, Jarvis proposes the next period's lessons from those in shadow: confirmed ones first, then the oldest.

**Caution.** The follow is a filter, not proof: with hundreds of lessons some are confirmed by luck, and many overlap (the same finding once per trader). A confirmed lesson goes live only after a pre-registered test or the owner's explicit decision, with tests.

**Code review 2026-12-07 (code-review session).** The decision is untouched; fixed around it:
- A yes is bound to the verdict it was given for. Before, a yes to "confirmed, make it live" stayed on the card when the verdict later turned to "not confirmed", took that card's archive action, and Jarvis archived the lesson (reproduced). A changed verdict is now a new question. A lesson whose verdict changed between the page and the pass is left in shadow and reported.
- A withdrawn proposal returns when its verdict does (before, the same evidence stayed hidden for good). A postponed group keeps waiting when one lesson leaves it. The "next period" places that changed leave the page.
- A category lesson needs two weeks with at least five records on each side before it can be "not confirmed": the finding itself requires them, so with fewer it could never come out.
- The category tests count in one pass: identical results on the 20,069 real records, 19.8 s -> 1.5 s; the follow repeats them for every day lessons entered shadow.
- A "not confirmed" card says how many lessons still point the same way. On a replay of the last 14 sessions (not out of sample for these lessons) 20 of 29 did: with 30 records and a false-discovery control over some 300 tests, "not confirmed" often means "not clear yet". Archiving is final, so the owner was asked.

**Owner's decision, 2026-12-07 («Ναι, να συνεχίζουν»).** A paper-trading lesson with enough new results that does not come out again, but still leans its own way, is `same_direction`: it stays in shadow, goes on collecting and is never proposed for archiving. `not_confirmed` (the question to archive) is only for a lesson that leans the other way, or not at all; an unknown lean keeps collecting (`paper_learning.points_same_way`, every lesson family). "Confirmed" is as strict as before, so this only delays archiving, never eases acceptance. Jarvis's own loss rules keep their own standard (the loss rate after they entered shadow).

**With a limit in time (owner 2026-12-07: «Ναι, 30 συνεδρίες»).** A `same_direction` lesson goes on collecting up to 30 sessions with a result of its own (`paper_learning.SAME_DIRECTION_MAX_DAYS`, three times the minimum; about six weeks for a lesson with results every day, later for a month hold, which counts from when it matures, or for a rare category). Then it is `not_confirmed` and the owner is asked; nothing is archived by itself, and the card says which lessons turned and which ran out of time. Looking again at every pass until the limit gives luck more chances, so more lessons are "confirmed" by chance than one look would give: as in the caution above, confirmed is a filter, not proof, and a lesson goes live only after a pre-registered test or the owner's explicit decision.

**An unknown lean counts for the limit too (owner 2026-12-10: «ναι, να μετρά και το άγνωστο beta για το όριο»).**
A lesson whose lean cannot be read kept "collecting" forever. For example, a hold lesson leans its way only if it
also does beta-adjusted, and a hold without beta has no such figure. Such a lesson now reaches the same 30 sessions
and is then `not_confirmed` (`time_limit`, `lean_unknown`). The owner is asked, and the Jarvis card says the lean
stayed unknown. Before the limit it still says "collecting": unknown is never read as a lean either way. Nothing is
archived by itself. Tests: `tests/test_shadow_lessons.py`, `tests/test_jarvis_decisions.py`.

## 25. Owner's decisions, 2026-12-10: momentum_12_1, period P2, the long paused, four lessons

(«φτιαξε τωρα E1b, E4 και E5 το P2 που θελεις γραψε το στο p1. 3 ναι. και αυτο που λες», on
`docs/MOMENTUM_12_1_REVIEW_2026-12.md`. Clarified the same day: P2 goes in the same file, from 2026-12-21; the pause
starts on 2026-12-21.) Design: `docs/superpowers/specs/2026-12-10-momentum-p2-design.md`.

**What the review found.**
- The momentum long (265 trades, all closed the same day) lost 0.28 points a trade against SPY. Its entries came
  after a median +1.36% rise from the open; from the entry to the close it made nothing. The same candidates, bought
  at the open, did +0.36 a day over a week with the plan's stop/take.
- The momentum short (58 trades) lost 1.22 points a trade, most of it on very-high-volatility names (−49.5 of −70.5).
- Over five years neither side of the rule as written has a proven edge.

**P1 is unchanged.** E1b, E4 and E5 are judged on 2026-12-29 as pre-registered. A test pins P1's fields.

**Period P2 (pre-registered in `period_experiments.json`, `next_periods`).**
- Window 2026-12-21 to 2027-01-22, judged on 2027-02-02.
- Same yardstick as P1 (a fixed week), 15 sessions minimum, Holm over P2's three tests.
- `period_experiments.py` judges every period on its own window. P1 keeps its output files; P2 writes
  `period_experiments_P2_latest.*` and reads `not_started` before 2026-12-21.
- The three tests:
  - **P2-A1**: momentum long, the same-day hold against a week with the plan's stop/take (lean: the same day is
    worse).
  - **P2-A2**: the momentum long cell against every other candidate of the day (E1b's lesson; it backs the pause).
  - **P2-B**: momentum short, `volatility = very_high` against the other known values (lean: worse).
- The Giannis v2 half of the short filter is already pre-registered in `trader_v2_shadow.py` and is not repeated.
- A filter on the market's volatility cannot be a period test: every candidate of a day shares the day's market,
  so no day has both groups. It is taught as a lesson instead.

**The long paused from 2026-12-21.**
- `paper_session.shadow_only_strategies` gains `momentum_12_1:long`. Koulis leaves these candidates out with
  `shadow_only_strategy`, and the ledger keeps measuring them in shadow.
- The config key is in the release manifest, so the change waits on branch `claude/momentum-long-pause-p2` (tested)
  and reaches `main` on 2026-12-19/20, after P1 ends. The manifest's period moves to P2 in the same change.
- Jarvis check `momentum_long_pause` reminds from 2026-12-19.

**Four lessons for Periklis, straight to shadow (§24), taught by Sokratis:**
- `holding_class:periklis:momentum_12_1:long:week:atr_bracket`
- `category:avoid:periklis:momentum_12_1:short:volatility=very_high`
- `momentum_review:periklis:momentum_12_1:short:market_volatility` (weak; its own test)
- `momentum_review:periklis:momentum_12_1:short:no_reentry_after_loss_10` (its own test)

The lessons change no score, limit or order. Accepting one stays the owner's decision.

## 26. Owner's decisions, 2026-12-10: high_52w_breakout, and holds and proposals judged beta-adjusted too

("ναι και στα δύο"; review: `docs/HIGH_52W_BREAKOUT_REVIEW_2026-12.md`.)

**The problem.** The shadow holds, the hold lessons and `trader_advice.py` measured only the excess over SPY. A stock
with beta 0.45 "beats" a falling SPY with no edge. Live sample 2026-10-15..12-09: the month windows of the
high_52w_breakout candidates had SPY at -3.8% on average. The candidates made +3.0 a month over SPY, but only +0.99
[-0.77, +2.75] beta-adjusted. Two month-hold lessons were close to passing on that alone. In a rising market the
bias turns the other way: it favours high-beta names, and shorts of low-beta names look worse.

**The measure (no order changes; none of these files is in the release manifest).**
- `holding_shadow.py` stores each record's beta to SPY (252 sessions before the entry, at least 120 daily returns,
  else unknown) and `beta_excess_pct` = result − beta × SPY's move (a short: + beta × SPY's move). Rows stored before
  this are completed on the next run; their excess is never rewritten. Unknown beta stays unknown, never 1 or 0.
- `paper_learning.holding_proposals`: a longer hold or thesis exit is proposed only if it also wins by
  `MARGIN_PCT` beta-adjusted, with `MIN_TRADES` records of known beta on each side. Shadow follow uses the same
  rule. A hold lesson "leans its way" only if it also does so beta-adjusted.
- `holding_shadow.category_findings` (holding by category): a finding also needs its difference to point the same
  way beta-adjusted.
- `sokratis_suggestions.load_ideas` carries the beta-adjusted 5-session and same-day figures. `trader_advice.py`
  proves a proposal only if the pre-registered test (≥ 10 sessions, ≥ 0.5, Holm) passes on the excess over SPY
  *and* again on the beta-adjusted yardstick, with its own Holm. Without beta a proposal cannot be proven.
- The learning report shows the beta-adjusted mean next to the excess in the hold tables.

**The two month-hold lessons of high_52w_breakout long are rejected**
(`docs/decisions/lesson_decisions_2026-12-10.json`):
`holding_class:periklis:high_52w_breakout:long:month:fixed` and `...:month:thesis`. Five years: +0.07 against the
universe and −0.87 against a random entry of the same stock at 20 sessions. The strategy itself stays as it is (same
day). No filter passed Holm out of sample.

**Checked on a copy of the paper-learning database (2026-12-10).**
- The first run completes beta on 151,474 stored holds in about 6.5 minutes, once. 302 stay unknown (too little
  history). Later nights add only the new holds.
- Of the 38 hold proposals the old rule would make, 3 drop out: high_52w_breakout long month fixed and month thesis
  (+1.87 over SPY, −0.07 beta-adjusted, against −0.13 the same day), and yankos gap_fade short month fixed.
- The correction also cuts the other way. support_bounce_swing long month fixed: −0.47 over SPY, +0.47
  beta-adjusted. High-beta names looked worse in the November fall.

Tests: `tests/test_holding_shadow.py`, `tests/test_owner_notes_shadow.py`, `tests/test_trader_advice.py`,
`tests/test_sokratis_suggestions.py`, `tests/test_shadow_lessons.py`.

**Beta check (the same day, after the high_52w analysis found the excess over SPY is not beta-adjusted).**
- Momentum betas are close to 1, so little moves.
- A fixed week beats the same day by only +0.12 beta-adjusted [−0.34, +0.58] (P2-A1 is a weak lean).
- Inside the day, the very-high-volatility short candidates do not do worse than the rest: −0.20 [−1.77, +1.37]
  beta-adjusted (P2-B is a weak lean).
- About half of the healthcare shorts' loss is their low beta (0.51).
- The pause rests on the real trades' loss and on the five-year lab, not on a better week.
- Details: `docs/MOMENTUM_12_1_REVIEW_2026-12.md` §8.

**Owner's decision 2026-12-12 ("ναι, βάλε τη διόρθωση beta στο P2"):** P2-A1, P2-A2 and P2-B are also judged beta-adjusted (`"beta_adjusted": true`, the mechanism of section 28). Each runs a second time on the holds' `beta_excess_pct` (beta of the 252 sessions before the entry) and passes only if both tests pass. A hold with an unknown beta stays out of the second test. Holm for the beta-adjusted tests counts every flagged P2 experiment (now six: P2-A1, P2-A2, P2-B, P2-CB1, P2-CB2, P2-GF1). P2 has not started, so its pre-registration is still open.

Branch with the pause: `claude/momentum-long-pause-p2` (1b879e4). The four lessons were recorded on 2026-12-10 in
`data/market_intel.db`, in shadow: `lesson_630e77a651a544ef05821ac7`, `lesson_1e84312a1484981eba3a9df0`,
`lesson_cdc667283768621a3a4f70e2`, `lesson_9871187fddc6dbd518b95a9d`.

**Code review 2026-12-10 (debug session): the way from P1 to P2 in Jarvis.** The decisions above are untouched.
Fixed around them:
- **One lesson in two periods.** E1b (P1) and P2-A2 hold the same lesson. Before the fix, Jarvis's card on E1b's
  verdict (2026-12-29) carried "reject" (failed), "make it live" (passed) or "one extension" (too few sessions), all
  while P2 measures that lesson. Now a P1 verdict on a lesson a later pre-registered period measures again carries no
  status change. The card says "measured again in P2". The registry refuses a lesson in two periods unless the later
  experiment names the one it repeats (`"repeats": "E1b"` on P2-A2, `period_experiments._check_repeats`).
- **P2's verdicts reach Jarvis.** Before the fix, Jarvis read only `period_experiments_latest.json` (P1), so on
  2027-02-02 P2's verdicts would have given no card. It now reads every period's file
  (`jarvis_decisions.period_results`).
- **Next-period cards go past P2.** Before the fix, after P1 is judged Jarvis offered ten lessons "for the next
  period". The next period is P2, pre-registered and running since 2026-12-21, so a yes would have changed it inside
  its window. The cards now say "for the period after P2" (`for_period_after`).
- **The pause reminder ends.** `momentum_long_pause` stops coming due once `scanner_config.json` lists
  `momentum_12_1:long` as shadow only (`done_when` in `jarvis_checks.json`).

Tests: `tests/test_jarvis_decisions.py`, `tests/test_period_experiments.py`, `tests/test_jarvis.py`.

## 27. Owner's decision, 2026-12-10: the legacy short score goes to shadow

("ναι στο 2, το short σε shadow μαζί με τα άλλα τρία"; review: `docs/CONTROLLED_BREAKOUT_SWING_REVIEW_2026-12.md` §5Β.)

**Why.** The four original swing playbooks of Yankos (`controlled_breakout_swing`, `support_bounce_swing`,
`early_accumulation_swing`, `pre_run_breakout_confirmation`) share one short score, `build_short_case`
(a short reversal from near the highs). It is one finding, not four (section 5).
- Five years, every liquid stock, beta-adjusted, week hold: +0.26 against the same-date universe, with no proof.
- The 60-session hold rests on beating a *random* short. Against SPY the same short loses −1.63.
- Paper, controlled_breakout short: 3 trades at −3.43. Candidates −1.43 a week and −3.92 a month.
- Dropping the most volatile third made it worse (Holm 0.03). No filter rescues it.

**The change (from period P2, 2026-12-21).** `scanner_config.json` → `paper_session.shadow_only_strategies` gains
`controlled_breakout_swing:short`, `support_bounce_swing:short`, `early_accumulation_swing:short` and
`pre_run_breakout_confirmation:short`.
- Koulis blocks these intents with `shadow_only_strategy`. The candidates are still written and measured, so the
  ledger keeps following them, and they can return by the section 8 test.
- The longs of the four playbooks trade as before. No threshold, score or playbook changes.
- `scanner_config.json` is in the release manifest. The change waits on branch `claude/momentum-long-pause-p2`
  (eaf78e4), together with the momentum long pause, and reaches `main` with it after P1 ends (Jarvis check
  `momentum_long_pause`, 2026-12-19). P1 has no experiment on these shorts.

Test: `tests/test_strategy_tiers.py` (`test_koulis_sends_no_legacy_short_but_keeps_the_legacy_longs`).

## 28. Owner's decision, 2026-12-10: controlled_breakout long, two tags pre-registered for P2, beta-adjusted too

("ναι στο 3, προεγγραφή για το P2"; review: `docs/CONTROLLED_BREAKOUT_SWING_REVIEW_2026-12.md` §5Γ.)

**What.** Two `tag_in_cell` experiments are added to P2 in `period_experiments.json` before it starts. P1 does not
change. Cell: Yankos `controlled_breakout_swing` long. Both use P2's yardstick (fixed week over SPY, one observation
per session, at least 15 sessions).
- **P2-CB1**: `vol_126d` = `50pct_plus` (annualised volatility of the 126 daily returns before the session ≥ 50%)
  against `below_50pct`, lean "worse". Five-year lab, beta-adjusted, kept minus dropped: +0.34 [+0.04, +0.65],
  in sample +0.35, out of sample +0.34. The cutoff is fixed because the ledger cannot rank the whole universe every
  night; the lab's daily top third of liquid stocks lies at 0.44-0.52.
- **P2-CB2**: `giannis_v2` = `60_plus` against `below_60`, lean "better". Five years: +0.21 [+0.01, +0.41].
- Both are **also judged beta-adjusted** (`"beta_adjusted": true`). The same test runs a second time on the holds'
  `beta_excess_pct`, with its own Holm over the flagged experiments, and an experiment passes only if both tests pass.
  Unknown beta stays out of that test.
- The P2 Holm family grows from three to five (plus whatever else is pre-registered before 2026-12-21). Both effects
  are below section 8's 0.5 margin in the lab. They may never pass. The ask is only the cheapest honest check.

**New tags (research code, not in the release manifest; nothing that orders reads them).**
- `feature_registry.price_volatility`: `vol_126d` from `data/price_history`, closes before the session only. Fewer
  than 126 returns means unknown.
- `paper_trade_ledger.categories`: `giannis_v2` from the night's Giannis row (`giannis_v2.annotate`). No score means
  unknown.
- The category findings test every new tag every night (shadow), as for any registry tag.
- `period_experiments.py`: the optional `beta_adjusted` flag, and `beta_holds` read from `paper_holding_shadows`
  (an older table without the column gives none).

The lessons were attached the same day (section 31): P2-CB1 `lesson_5eac4febed13923aae4f5797`, P2-CB2
`lesson_bf876c2323ba618a3c092898`. Tests: `tests/test_period_experiments.py`, `tests/test_p2_controlled_breakout_tags.py`.

## 29. Owner's decision, 2026-12-10: three controlled_breakout lessons rejected

("ναι στο 4, απόρριψη των μαθημάτων"; review: `docs/CONTROLLED_BREAKOUT_SWING_REVIEW_2026-12.md` §5Δ;
`docs/decisions/lesson_decisions_2026-12-10b.json`, applied with `agent_learning_control_plane.py
apply-lesson-decisions` the same day, shadow -> rejected.)
- `holding_class:yankos:controlled_breakout_swing:long:month:fixed` (`lesson_8cece354c8648b8e75e5f187`) and
  `...:month:thesis` (`lesson_85058dea00690d3c62de0e92`). On paper the month beat SPY by +1.37. Beta-adjusted that
  becomes +0.62, with an interval that crosses zero. Five years, every liquid stock, beta-adjusted: −0.73 against SPY
  at 20 sessions.
- `category:prefer:yankos:controlled_breakout_swing:long:market_cap=mid` (`lesson_a4a58dde02ab1facaa6c8495`, Koulis).
  Live mid beat SPY by +2.91 in one autumn. Five years, the mid-size split: +0.04.
- A rejected lesson keeps its id. The nightly adds evidence to it but cannot reopen it (`upsert_lesson_candidate`).
- Not part of this decision, so still in shadow: `thesis_exit:yankos:controlled_breakout_swing:long:month`
  (position monitor), and the short lessons of the cell. The short sends no order from P2 (section 27).

## 30. Owner's decisions, 2026-12-10: rsi2_mean_reversion, the short holds to the 5-day average after P1

The review `docs/RSI2_MEAN_REVERSION_REVIEW_2026-12.md` found that the signal is the book's (Connors & Alvarez 2009)
but the hold is not. Closed the same day, it has no edge on either side over five years. Held to the first close
beyond the 5-day average (about 4 sessions, at most 10), it passes Holm out of sample: long +0.16, short +0.24 per
trade against a random entry. Paper 2026-10-15..12-09: long 29 trades −0.24, short 27 trades −1.02 against SPY,
every one closed the same day.

The owner: "ναι στο 1 και 2, short με έξοδο SMA5 μετά το P1"; the monitor checks it "λίγο πριν το κλείσιμο";
"Ναι, με P2-R1/R2". Not approved: entry at the open without the 15-minute confirmation, and the review's lessons for
Sokratis beyond the two below. Design: `docs/superpowers/specs/2026-12-10-rsi2-sma5-exit-design.md`.

- **Every record measured with the SMA5 exit, in shadow.** `holding_shadow.py` rule `sma5` in class `week`:
  - entry at the open;
  - out at the first close beyond the 5-day average in the position's favour, at most `SMA5_MAX_SESSIONS` (10);
  - no stop;
  - pending until the exit or the cap is stored;
  - a day with fewer than 5 closes has no known average and is no exit.
- **P2-R1 and P2-R2** (`period_experiments.json`, added before P2 starts): Yankos `rsi2_mean_reversion` long and
  short, `hold_in_cell` day/fixed against week/sma5, lean "the same day worse". Their lessons go straight to shadow
  (section 24): `holding_class:yankos:rsi2_mean_reversion:{long,short}:week:sma5`
  (`docs/decisions/rsi2_lessons_2026-12-10.json`). Holm in P2 counts every P2 test.
- **The short in orders from 2026-12-21.** Branch `claude/rsi2-short-sma5-exit`, merged after P1 with Claude, only
  if the five-year recheck with Yankos's protections passes. The criterion is fixed in the design: out of sample, the
  edge against a random entry keeps a 95% lower bound above 0, and it stays above today's way. The branch holds:
  - `paper_session.mean_reversion_exit` lists `rsi2_mean_reversion:short`;
  - `holding_horizon` gives it 10 sessions with `exit_signal`;
  - in its last 15 minutes `alpaca_multi_day_monitor` closes the position when the price crosses the 5-day average
    of the 4 earlier closes and the current price;
  - unknown bars or price hold the position;
  - the stop, market shock, results step-aside and the owner's close stay as they are.

  Jarvis reminds from 2026-12-19 (`rsi2_short_sma5_exit` in `jarvis_checks.json`) until the config holds it.
- **The long sends no new kind of order.** It changes only if the shadow shows it (P2-R1), with a new yes.

- **Koulis reads the 5-session market evidence for this cell** (owner 2026-12-11, "Να μείνει το 5"). The final code
  review found the side effect: Koulis's market-state fit takes the plan's sessions, so the 10-session SMA5 plan
  reads the evidence cells of the nearest horizon, 5, instead of 1. On the reading of 2026-12-09 that moves the
  rsi2 short from "supported" to "neutral". This is the horizon that matches a ~4-session hold. The owner keeps it,
  and a branch test pins it.
- **Final code review fixes on the branch** (2026-12-11):
  - a failed bar read is unknown, never an exception that stops every exit of the cycle;
  - a session missing from the IEX bars is unknown, never an older close standing in;
  - the ledger and the registry both label the position "week".

  Deferred, for later:
  - the live cap ends mid-session of the 11th session, while the shadow caps at the 10th close;
  - IEX closes differ slightly from the official closes the shadow uses.
- **Five-year recheck with the stop and market shock** (before merging): passes. Out of sample, edge against a
  random entry +0.165 [+0.066, +0.263], +0.096 over today's way. The stop takes about a third of the edge
  (`docs/RSI2_MEAN_REVERSION_REVIEW_2026-12.md` §5A).

Open: when `trader_advice.py` is wired into the traders after P1, a "close the same day" proposal must not shorten a
hold the owner decided. One exists today for shorts ("market_rewards = shorts").

Tests: `tests/test_holding_shadow.py`, `tests/test_period_experiments.py`.

## 31. Owner's decision, 2026-12-10: the controlled_breakout findings as shadow lessons for Sokratis

("ναι στο 6, μαθήματα στον Σωκράτη"; `docs/decisions/controlled_breakout_lessons_2026-12-10.json`, recorded the same
day with `paper_learning.record_lessons`, straight to shadow per section 24. They change no score, limit or order.)
- `cbs_review:yankos:controlled_breakout_swing:long:entry_at_open` (`lesson_498cb76e8ccbd944c255ddd8`): the 15-minute
  confirmation chased +1.46% from the open. The same plan from the open would have made 2.04 more per trade.
- `cbs_review:...:long:setup_gone_not_on_extension` (`lesson_09f19115dba4bfd170eace79`): the one-night `setup_gone`
  exit closed 6 of the 7 week-hold winners because the breakout looked extended.
- `cbs_review:...:short:no_edge` (`lesson_39be4c75c15db94b844303e2`): the shared legacy short score. It sends no order
  from P2 (section 27).
- `category:avoid:...:long:vol_126d=50pct_plus` (`lesson_5eac4febed13923aae4f5797`, P2-CB1) and
  `category:prefer:...:long:giannis_v2=60_plus` (`lesson_bf876c2323ba618a3c092898`, P2-CB2). Both are judged by
  period P2.
- The rejected month-hold and mid-cap lessons are not taught again (section 29).
- Under `trader_advice.py` a trader may follow a lesson by himself only after it proves itself (live from
  2026-12-21). The entry and exit lessons need code in Miltos and `thesis_exit` (decision 1 of the review, open).

## 32. Owner's decisions, 2026-12-10/11: gap_fade, stale prices and the direction-flip exit

The review `docs/GAP_FADE_REVIEW_2026-12.md` found the short side of `gap_fade` (Yankos) works only when held. Over
five years (14,529 shorts, entry at the next open), the edge is nothing on day 1 and +1.50 [+0.59, +2.40]
beta-adjusted at 15 sessions. In paper, 11 of the 14 shorts were closed by `thesis_direction_flip` within 1-2 days.
The long has no edge at any horizon and stays shadow-only.

**1. Stale prices (bug fix, release freeze P1).** The owner: "ναι στο 2, φτιαξε τον ελεγχο για τις παλιες τιμες".
- `strategy_signals.score` judges a daily strategy only if the stored history reaches the latest NYSE session
  already closed at scoring time (`trading_clock`).
- Otherwise both scores are 0 with the reason stated, and the signal carries `strategy_stale_prices` and
  `strategy_expected_session`.
- Before this, a history up to five calendar days old was accepted. On 2026-11-03, 11-17, 11-25 and 12-02 (11-20 in
  part), Yahoo answered without the last session's close, and nearly every daily strategy scored the previous bar as
  the new one.
- Committed in c0c2ce3. Tests: `tests/test_daily_strategies.py`.
- **A session missing in the middle (bug fix, 2026-12-24, period P2; the owner: «Ναι, γράψ' την»).** Yahoo can leave a
  close empty for more than a day: 2026-12-22 was still empty after 2026-12-23 had closed. The last stored date is then
  right, and the bar of two sessions ago was read as the previous one. Now a history without one of the scored session
  or the 21 before it (what the previous close, the 20-day readings and the skipped month of `momentum_12_1` use) is unknown: both scores are 0, the reason
  names the days, and the signal carries `strategy_missing_sessions`. Nothing is filled in. It can only take a score
  away. On the prices of the 2026-12-17 run, without 2026-12-15, 63 of 1,568 `gap_fade` and `gap_continuation` scores
  would have changed, nearly all from no signal to a false one. That night and on 2026-12-19 the scores checked had been
  made on the complete history: Yahoo had filled the day in time. 2 of the 1,233 shortlisted symbols miss a session in this window on an ordinary night.
- **The store asks for the missing session until it comes (bug fix, code review 2026-12-24).** The store read the last
  seven days again and nothing older, and skipped a symbol that had reached the last session. A day Yahoo filled after
  a week would never have been stored, and with the rule above all the daily strategies would have been silent for 22
  sessions; a second run the same night would not have asked either. Now a symbol with a session missing among its last
  22 is read again from that session, every run, until the answer has it. `_status.json` counts these symbols
  (`with_missing_session`) and Jarvis adds them to the ones left behind, under the same one-fifth limit.
- **Known limit:** the exchange's calendar is the installed `exchange_calendars`. A closure announced after its release
  (a day of mourning) looks like a session missing everywhere: no daily strategy scores for 22 sessions, and Jarvis's
  price line says which day. The remedy is an update of the package. It fails towards no signal, never a false one.

**2. The flip exit, pre-registered as P2-GF1.** The owner: "ναι στο 1, βάλε το no flip exit στην P2".
- `period_experiments.json`, added before P2 starts. It compares Yankos `gap_fade` short in a `hold_in_cell` test,
  week/thesis against week/fixed:
  - week/thesis is today's exit: out at the next open once the nightly board shows the opposite candidate, with the
    widening stop;
  - week/fixed holds to the fifth close.
- Lean: "today's exit worse". Judged against SPY and beta-adjusted, and it must pass both.
- Five years: holding instead of the flip gives +0.79 [+0.16, +1.42] beta-adjusted. In sample +0.81 (p 0.007), out
  of sample +0.77 (p 0.09), 3 of 5 years positive; not significant after Holm among the review's 11 tests.
- Candidates 2026-10..12-10: thesis minus fixed -1.22 [-3.29, +0.86] over SPY (24 sessions).
- The thesis rule also carries the widening stop and the fixed rule has none. The test measures today's exit as a
  whole against holding, not the flip alone: `holding_shadow.py` has no flip-only rule, and none was added.
- No lesson goes to shadow for it: it is measured only here. Holm in P2 now counts eight tests.
- Section 17 found the flip neutral on average as a profit guard: here a pass would favour holding for this one
  strategy only.
- If it passes, Jarvis raises it. Changing the monitors' exit for `gap_fade` short is code, in a file that reaches
  orders, so it stays the owner's call, with tests, after P1.

Not decided: Miltos's entry (measure only, once there are 30+ trades). No volatility, beta or other filter: none
passed Holm, and paper and the five years disagree on the sign.

Tests: `tests/test_period_experiments.py`.

**Code review 2026-12-11 (debug session): five fixes to the 2026-12-10 work.** No decision above changes.

- **The SMA5 lessons get a lean.** `holding_shadow.summarize` now keeps the `week · sma5` cell per strategy. Before,
  only the fixed and thesis rules were kept, so the lean of the two rsi2 SMA5 lessons (section 30) stayed unknown and
  they would reach the 30-session limit unmeasured. They are still never "confirmed" by the generic follow, because
  `paper_learning.holding_proposals` proposes only the fixed and thesis rules. Their real judge is P2-R1/R2.
  Proposing SMA5 holds for every strategy would make new lessons, so that stays the owner's call.
- **A hold lesson is measured on its own exit rule.** Sokratis (`sokratis_suggestions.hold_gain`) and the traders'
  test (`trader_advice`) measured every `holding_class:...:week:<rule>` lesson on the fixed 5-session week. The thesis,
  atr_bracket and sma5 lessons were therefore judged on a rule nobody proposed. Each is now measured on its own week
  hold, minus the same day; a hold still pending stays unknown. The text names the rule, e.g. "κράτα ως το πρώτο
  κλείσιμο πέρα από τον μέσο 5 ημερών".
- **A half bar is never stored or scored (bug fix, release manifest).** A run inside the session (the fallback, until
  14:00 New York) got the running session's half bar from yfinance. The fix:
  - `price_history_store` stores only closed sessions, and reads a symbol again until it reaches the last closed one
    (`trading_clock.last_closed_session`, moved there from `strategy_signals`);
  - `strategy_signals.score` drops any bar after that session.
- **Stale prices are reported.** The store reads the symbols still short of the last closed session once more. It
  writes how many stay behind (`behind_last_closed` in `data/price_history/_status.json`). Jarvis reports it as a
  problem when more than 20% are behind (`jarvis_health.price_store_health`).
- **A fallback night's Giannis v2 band is unknown.** v2 is a percentile inside the run. The fallback is another
  cross-section (last good shortlist plus held positions), so its `60_plus` must not join the nightly's in P2-CB2.
  A Giannis output whose run cannot be told is also unknown.

Tests:
- `tests/test_holding_shadow.py`
- `tests/test_sokratis_suggestions.py`
- `tests/test_trader_advice.py`
- `tests/test_daily_strategies.py`
- `tests/test_jarvis_health.py`
- `tests/test_jarvis.py`
- `tests/test_p2_controlled_breakout_tags.py`

## 33. Owner's decision, 2026-12-11: swing longs enter at the open from P2, and `setup_gone` without the "extended" rejects in shadow

The controlled_breakout review (`docs/CONTROLLED_BREAKOUT_SWING_REVIEW_2026-12.md` §2, §7.1) found that Miltos's 15-minute confirmation costs the swing longs the move from the open. Controlled_breakout entered +1.46% above the open, a cost of 2.04 points a trade. Early_accumulation entered +1.84% above it, and its trades against the same plan from the open give −1.30 [−2.18, −0.43]. The owner said "ναι στο 1, είσοδος στο άνοιγμα". Asked about period P2's experiment P2-C (Miltos against the open, every live strategy), he chose "Από 21/12" over waiting for P2-C's verdict.

**Entry at the open (branch `claude/momentum-long-pause-p2`, commits a0e9cfa and 58e53d7; to main with the momentum pause after P1, Jarvis check `momentum_long_pause`).**
- `paper_session.swing_long_entry = "open"`: the approved swing longs (`paper_session.swing_long_playbooks`) are submitted at the session's first cycle (09:35 New York) instead of waiting for Miltos.
- Every opening records `entry_mode` (`open` | `miltos`).
- Shorts, the daily strategies, an unknown direction, and any other value or an unreadable config keep Miltos.
- No new position, size, limit, Koulis, Thymios or exit change.
- The first cycle is a few minutes after the open. That gap shows in the fills.
- **The market rule stays (owner 2026-12-11, after the code review: "Κράτα τον έλεγχο της αγοράς και στην είσοδο
  στο άνοιγμα").** The rule of 2026-11-06 is reused as it is (`miltos_entry_stalker.mood_against`, 1.5 ATR from
  yesterday's close):
  - while SPY stands that far against the long, the opening waits (`waited_on_market_mood` true);
  - Miltos sends it once the market recovers, at the open's terms, without the 15-minute candle;
  - an unknown market blocks nothing.
  The ledger keeps `judged_by_miltos` false and records `waited_on_market_mood`, so the rule's cost or gain is
  measured. Branch commits aad4841 and 3bbee5e.

**P2-C** (`docs/superpowers/plans/2026-12-10-p2-entry-timing.md`, not built yet) leaves out the openings with `entry_mode == "open"`. They are no longer Miltos's decision, so it judges Miltos on the other strategies only.

**`setup_gone` without the "extended" rejects, in shadow (`setup_gone_shadow.py`, Jarvis producer, check `setup_gone_no_extension`).**
- Sample: the long candidates of the four state playbooks, week class.
- `thesis_exit.replay` is run twice:
  - as live;
  - with each reject of the stock's own playbook turned neutral when that night's row is extended: `already_extended`, 20-day range position above 92, or RSI > 72 (controlled_breakout's penalty marks, applied to all four playbooks). Three unknown marks are not "extended".
- Cases are the candidates the two rules exit differently.
- Yardsticks: excess over SPY, and beta-adjusted (beta of 252 sessions; an unknown beta stays out of that yardstick).
- Pre-registered on 2026-12-11. Judged entries start 2026-12-14; deadline 2027-03-31.
- Test of section 8 on both yardsticks: ≥ 30 cases on ≥ 10 sessions, mean difference ≥ 0.5, Wilson lower bound of "better" > 50%. The first final verdict is locked.
- Runs once a week since 2026-12-14 (code review Π1), in Jarvis's twenty-minute pass on Saturday morning, or Sunday's
  if that one was missed: about six minutes do not fit a weekday pass. Sample and test are unchanged; a verdict may
  come up to a week later.
- Read-only: `thesis_exit.py` and `holding_shadow.py` do not change. Moving the rule into the exit is the owner's call, with Claude.

**In-sample reading (archive to 2026-12-10, not judged).** 724 cases on 48 sessions.
- Without the extension rejects: −0.23 points excess, −0.18 beta-adjusted. It was better in 48% of cases (Wilson lower bound 44%).
- So far, the extended rejects that `thesis` acts on have been followed on average by a worse week, not a better one. The review's finding (thesis −0.39 against fixed; first-day winners +4.11 against +6.58 held) does not carry over to this narrower rule.
- The shadow measures it out of sample before anything is proposed.

## 34. Owner's decision, 2026-12-11: the support_bounce_swing findings as shadow lessons for Sokratis

("γράψε τα ευρήματα ως μαθήματα σε shadow"; `docs/decisions/support_bounce_lessons_2026-12-11.json`, recorded the same
day with `paper_learning.record_lessons`, straight to shadow per section 24. They change no score, limit or order.
Source: `docs/SUPPORT_BOUNCE_SWING_REVIEW_2026-12.md`.)
- `sbs_review:yankos:support_bounce_swing:long:wide_stop_from_start` (`lesson_4c3b89b60a0701814d9b11a3`): the widening
  `scaled_stop` closed 106 positions at −7.16 each (−759 points). Over five years, a stop as wide as the hold from the
  first session earned +0.33 a signal beta-adjusted [+0.07, +0.58] (not past Holm over 8). `stop_shadow.py` measures
  it (F4).
- `sbs_review:...:long:no_chase_entry` (`lesson_2d0a78d3f0de37ee2235ac6b`): the fill was a mean +1.48% above the open.
  A gap of 1 ATR or more in the trade's direction is negative over five years. This is the same direction as the
  swing-long entry at the open (section 33).
- `sbs_review:...:long:near_support_6pct` (`lesson_a27a1e91b25f1075b55b69b8`): in the replay of 84 nights, decisions
  6-12% above the 20-day low lost −2.14 at 10 days, against −0.46 for all. Descriptive only.
- `sbs_review:...:long:hold_60_sessions` (`lesson_a78c4d918cc025493111c2aa`): keep the 60-session hold. The week is
  −0.97 against it over five years. P1's E1a is judged on its own.
- `sbs_review:...:long:no_volatility_or_quality_filter` (`lesson_d1a8aa550a2363405e97f2a7`): the very volatile names'
  paper loss was mostly beta (−5.20 → −0.21). Over five years the volatile, less liquid and weaker companies bounced
  most, and none of 12 fundamental splits passed Holm. The ATR cap of 8% stays.
- These are `sbs_review` lessons: only their own tests judge them (`paper_learning.lesson_sample` returns None).
  Sokratis teaches them to Yankos. Under `trader_advice.py` a trader may follow one by himself only after it proves
  itself (live from 2026-12-21). The stop and entry lessons need code in the monitor and Miltos, after P1 and with
  the owner's yes.

## 35. Owner's decision, 2026-12-11: early_accumulation_swing, at most two new orders a session from P2

(«Ναι, 2 τη μέρα από P2», to «όριο θέσεων ανά στρατηγική στον Koulis;», then «Α, μόνο για το early_accumulation».
Review: `docs/EARLY_ACCUMULATION_SWING_REVIEW_2026-12.md`; design:
`docs/superpowers/specs/2026-12-11-early-accumulation-daily-cap-design.md`.)

**Why.** The strategy shows no edge, live or over five years.
- 28 closed long trades: median −0.28 against SPY; 2 in 3 lost to SPY.
- 1,552 candidates: +0.55 a week beta-adjusted, with an interval through zero.
- Five years, every liquid stock: +0.25 against the same-date universe [−0.20, +0.70].
- On 2026-12-09 Koulis approved five of its longs in one session, four of them technology names with high or very
  high volatility. The order limits are "none", so nothing capped them.
- The playbook's `weight` (1.3) cannot help: it only ranks the catalog's perspectives (`playbook_framework`), not
  Koulis's selection. The review's suggestion to lower it was withdrawn.

**The change (from period P2, 2026-12-21).** `scanner_config.json` → `paper_session.strategy_order_caps =
{"early_accumulation_swing": 2}`, read by `koulis_risk_gate.strategy_order_caps()`. It is a **stricter risk limit
for one strategy**.
- Koulis approves at most 2 new intents of the strategy a session, the best by standing inside the strategy (the
  current `strategy_rank` selection).
- It holds even when `new_orders_limit` is "none". With a global `max_per_strategy` the stricter of the two wins.
- The rest are blocked with `portfolio_strategy_limit`. The ledger already keeps these as `koulis_left_out`, so
  they stay measured in shadow.
- Only positive integers count. Any other value, a missing key or an unreadable config caps nothing.
- No other strategy, limit, size, entry or exit changes.
- Held positions do not count: with the week hold, up to about ten positions of the strategy can still be open.
- `portfolio_limits.strategy_order_caps` records the caps used in every gate file.
- The early_accumulation short is already shadow-only from P2 (section 27). Its longs enter at the open from P2
  (section 33).

`scanner_config.json` (`paper_session`) and `koulis_risk_gate.py` are in the release manifest, so the change waits on
branch `claude/momentum-long-pause-p2` with the other P2 changes and reaches `main` after P1 ends (Jarvis check
`momentum_long_pause`, 2026-12-19).

Tests: `tests/test_risk_gate.py`, `StrategyOrderCapTests`:
- the two best kept, with no global limit;
- no caps, no change;
- the stricter limit wins;
- the reader ignores invalid values;
- the repo config caps early_accumulation at 2.

**Code review 2026-12-11, round 3 (debug session): two fixes on main.**
- **Miltos's check reads only the entries he judged.** From 2026-12-21 a swing long enters at the open (section 33)
  and the ledger records it with `judged_by_miltos` False. The learning comparison of Miltos
  (`paper_learning.evaluate`, control team "miltos") now leaves those records out on both sides. Before, it would
  have judged him, and written lessons about him, on entries he never confirmed. A record from before that field
  counts as his, as it did. The session report already counts an entry at the open as the trader's.
- **setup_gone_shadow uses the same beta yardstick as the other shadows**: 120 of 252 returns
  (`holding_shadow.BETA_SESSIONS` / `BETA_MIN`), not 60.

Tests: `tests/test_paper_learning.py`, `tests/test_setup_gone_shadow.py`.

**Code review 2026-12-11, round 3: three fixes on the branch `claude/momentum-long-pause-p2` (aad4841), with the
owner's yes.** They reach orders from 2026-12-21, once the branch is merged after P1.
- **Section 33: the entry at the open keeps the market rule of 2026-11-06.** A swing long still waits while SPY is
  >= 1.5 ATR against it since yesterday's close (`miltos_entry_stalker.mood_against`). The trader writes it
  waiting, with `entry_mode` "open". Miltos sends it once the market is no longer against it, at the open's terms,
  without the 15-minute candle. The ledger still records it as not judged by Miltos. An unknown market blocks
  nothing, as in Miltos.
- **Section 35: the cap counts both traders together.** At most 2 new `early_accumulation_swing` orders a session
  in total (Yankos and Periklis both have the strategy); before, it was 2 per trader.
- **Section 35: an invalid cap blocks its strategy.** A cap present but not a positive whole number ("2" as text,
  2.0, 0, -1) gives the strategy no new order. It is listed in the gate (`strategy_order_caps_invalid`) with a
  printed line.
- **Section 35: an unreadable config or a missing key caps nothing.** The general limits stay: "limits" mode, at
  most 2 per trader and strategy. A cap on a name that is no strategy caps nothing.

## 36. Owner's decision, 2026-12-12: pre_run_breakout_confirmation, the long measured in P2, the findings as shadow lessons

("το α, γραψτο στο P2", then "κανε και το 2 ,3"; review: `docs/PRE_RUN_BREAKOUT_CONFIRMATION_REVIEW_2026-12.md`
§7, option 1.)

**Why.** The playbook does not do what its name says.
- The long is a second `early_accumulation_swing` long (100 of 166 live candidates the same). Its score reads no
  Bollinger width, so no squeeze.
- The short is exactly early_accumulation's short (125/125 live, 3,746/3,746 in the legacy lab).
- Over five years neither side has an edge: long +0.06 beta-adjusted at 5 sessions [−0.15, +0.39], short +0.04.
  None of 12 variants passed Holm.
- The 8 live trades (all long) lost −5.2 points through execution, not the signal. They entered in the afternoon
  (+3.0% above 09:35). Five of the six week positions closed the next day, mostly on `setup_gone`.

**What changes (nothing that reaches orders here).**
- **Short:** already shadow-only from 2026-12-21 (section 27). Nothing more.
- **Entry time:** the swing longs enter at the open from 2026-12-21 (section 33). `pre_run_breakout_confirmation` is
  in `paper_session.swing_long_playbooks`, so it is covered. The review's "09:35 against Miltos" shadow is not needed.
- **P2-PR1** (`period_experiments.json`, hold_in_cell, beta-adjusted too): the long candidates' week held with the
  plan's stop (week/fixed) against today's week with the `setup_gone` exit (week/thesis), lean "worse" for thesis.
  - In sample (32 sessions): fixed minus thesis +0.74 [−0.22, +1.71] beta-adjusted.
  - Wider than `setup_gone_shadow.py` (section 33), which only turns the "extended" rejects neutral on four
    playbooks; that shadow keeps running on its own.
  - A pass is a proposal to change `thesis_exit.py` (`STATE_PLAYBOOKS`) for this playbook: code, the owner's call.
- **P2-PR2** (tag_in_cell, beta-adjusted too): the long candidates with their own squeeze against the rest, lean
  "better".
  - Tag `own_squeeze` from `feature_registry.bollinger_squeeze`: the 20-day Bollinger width of the last close
    before the session, ranked against the stock's earlier widths in its last 252 sessions (the share strictly
    below it, as the five-year lab ranked it). At or below 30 is `bottom_30pct`, else `above_30pct`.
  - Unknown with fewer than 120 widths, a stored history ending more than 7 days before the session, or none. An
    unknown width is in neither group. The tag is in every ledger record, so the nightly category findings test it
    for every strategy without further code.
  - Five years: the signals with their own squeeze +0.54 [−0.37, +1.32] beta-adjusted, against +0.06 for all.
  - A pass is a proposal to add the squeeze to the score or to rename the playbook: a design decision after P2.
- **If neither P2-PR1 nor P2-PR2 passes in P2, the long goes to `research` as well**, since early_accumulation covers
  the same signals. That is a change to `periklis_playbooks.json` (release manifest), with the owner's yes.

**Shadow lessons for Sokratis** (`docs/decisions/pre_run_breakout_lessons_2026-12-12.json`, recorded with
`paper_learning.record_lessons`, straight to shadow per section 24). They change no score, limit or order.
- `prb_review:periklis:pre_run_breakout_confirmation:long:hold_the_week` (`lesson_7d6373351da761db57ebaa90`):
  P2-PR1.
- `prb_review:...:long:own_squeeze` (`lesson_0c2b791531178ab7d700f61e`): P2-PR2.
- `prb_review:...:short:same_as_early_accumulation` (`lesson_8f51c42b23da596348e4b553`): count the short once,
  as early_accumulation's.
- These are `prb_review` lessons: only their own tests judge them (`paper_learning.lesson_sample` returns None).
  Sokratis teaches them to Periklis.

**Measured before this (2026-12-10/11).** The ledger keeps Miltos's last view of every approved idea
(`miltos_confirmation`, with `judged_by_miltos` false for an entry at the open). The simulation labels its rule
`trigger_only` and replays three of Miltos's four checks on SIP bars (`miltos_checks`).

**Library page.** `strategy_library/pre_run_breakout_confirmation.md` now says what the code does.

Tests: `tests/test_p2_pre_run_breakout.py`.

## 37. Owner's decision, 2026-12-12: the Yankos review, for after P1

("ωραια καντα για μετα το p1", on `docs/agent_reviews/2026-12-12/yankos.md`: a code check of Yankos and the rules
sections 25-36 had not covered, on the paper ledger 2026-10-15..12-11, beta-adjusted, with Holm.)

**What the review found.**
- No serious bug, and Yankos never changes the frozen fundamental thesis.
- The signal score does not order results inside any strategy (6 cells; only `rsi2_mean_reversion` short +1.51 [+0.15,
  +2.87], Holm 0.14).
- The trade plan's size (score x risk) is never read: Koulis sizes every order at the default 250 USD (582/582
  trades), and every candidate so far is a Low-risk company.
- The plan's ATR take-profit does nothing in a same-day hold and is never better than the fixed week (worse in
  `failed_breakout_reversal` short, -0.80 [-1.40, -0.28], past Holm).
- `gap_continuation` short: candidates -3.21 a week beta-adjusted [-4.63, -1.92]; its review of 2026-12-10 proposed
  shadow-only and was never decided.
- Two daily strategies have strong five-year edges but almost no executions and no review of their own:
  `mean_reversion_overextension` short (+3.1 to +4.7 against a random entry at 10-20 sessions, 5/5 years; 2 trades)
  and `failed_breakout_reversal` short (+0.8 at 20, +2.0 at 60; 0 trades).

**From period P2 (branch `claude/yankos-after-p1`, merged after P1 with Claude; Jarvis check `yankos_after_p1` from
2026-12-19).** These files are in the release manifest.
- `paper_session.shadow_only_strategies` gains `gap_continuation:short`. Koulis blocks it with
  `shadow_only_strategy`; the ledger keeps measuring it. The same list changes on `claude/momentum-long-pause-p2`, so
  the merge joins the two lines.
- An unknown ATR is not 0: `trader_trade_plan` writes `atr_known`, and Koulis blocks a plan with `atr_known` false
  (`trade_plan_atr_unknown`, a stricter risk limit). The plan keeps its floor stop so the shadows still run; a plan
  from before the field is judged as before. Six ideas so far, no trade. The block also applies to Periklis: both
  traders build their plans with `trader_trade_plan.build_trade_plan` (code review 2026-12-13).
- Yankos's rationale says "filing freshness unknown" instead of "missing" when the flag is absent (the score is
  unchanged), and his report's method note names the daily strategies.
- `yankos_playbooks.json` → `paper_sizing_policy._why`: the policy is a suggestion nobody reads; keep the fixed size.

**On main now (not in the release manifest).**
- The ledger category `risk_tier` is gone: it was "High" on all 22,968 records of both traders.
- Jarvis check `yankos_unreviewed_strategies` (from 2026-12-19; done 2026-12-23, section 46): a review of `mean_reversion_overextension` short
  and `failed_breakout_reversal` short in the manner of sections 25-36. Research only; any change is the owner's
  decision.
- No new lesson. The ATR take-profit finding is evidence for any later proposal of a Yankos week hold with
  `atr_bracket`.

Tests: `tests/test_yankos_after_p1.py`, `tests/test_strategy_tiers.py` (on the branch); `tests/test_jarvis.py`.

## 38. Owner's decision, 2026-12-12: the traders' test of Sokratis's proposals corrected, live only for avoid / prefer

(«κάνε και τα 2», on `docs/agent_reviews/2026-12-12/sokratis.md`.) The two proposals that "passed" `trader_advice.py`
did not prove what they claim. Yankos's "hold support_bounce_swing about a week instead of the quarter" was measured
as a week against the same-day close: a swing long never closes the same day. It also runs against the five-year
`sbs_review…hold_60_sessions` and the E1a test of P1. Periklis's "avoid momentum_12_1 with growth 0..10%" had p 1e-8
because the same ~27 tickers were counted again every session. Counted once per ticker, p was 0.003, which does not
pass Holm over 44 tests. Both decisions follow; the pre-registration of 2026-11-30 is replaced (`trader_advice.TEST`,
version 2).

1. **The test is corrected.** All four changes are in `trader_advice.py`.
   - **Unit.** One observation is a window of 5 consecutive sessions (the hold's length). Inside a window each ticker
     counts once. The minimum is 10 independent windows, about ten weeks of matured holds, instead of 10 sessions.
   - **Fixed date.** The test is judged once a month, on the holds that ended before the 1st
     (`output/trader_advice/judgement_<YYYY-MM>.json`). Every morning of the month reads that judgement. Before, the
     test ran every morning, and a proposal was proven on any day it happened to pass. A judgement file made under
     another version of the test is made again.
   - **One test per finding.** Identical proposals are one test in the Holm family (same action, scope, condition and
     exit rule; 33 duplicate groups on 2026-12-12).
   - **No hold read after the date.** Only holds ended before the judgement date are read
     (`sokratis_suggestions.load_ideas` carries `hold_exit_date`). This also holds on a rerun for a past day. A hold
     whose exit is unknown is not read.

   The rehearsal's `evaluate` no longer counts weekend decisions as days.
2. **Only `avoid` and `prefer` can be followed** (skip / rank higher; `trader_advice.FOLLOWABLE`). Hold proposals
   (`hold_week`, `close_same_day`) and `one_slot` are still measured (`passes_test`) but never followed. Their
   comparison is not yet the one they claim: a week against the same day, when the lesson replaces a month or a
   quarter; one slot measured as the whole strategy against the rest. Whether a week or a month is the better hold
   stays with E1a (2027-01-25).

**What it means in time.** On the data of 2026-12-12 no proposal passes for either trader. At most 7 independent
windows have matured since the ledger began (2026-10-15). The first judgement that can prove one is around 2027-01 or
2027-02. The rehearsal goes on until then. The live wiring (Jarvis check `trader_advice_live`) is built with Claude
only once a proposal has been proven under this test, and only for avoid / prefer. Nothing here reaches orders, and
`trader_advice.py` is not a release-manifest file.

**Done as well (owner 2026-12-13, «να γίνουν κι αυτά»).** These three were first left for later. None makes
anything followable; they only make the measurement say what following would do.
- **A hold lesson is measured against the hold it replaces.** This is `sokratis_suggestions.versus`. A
  `hold_compare … week_vs_<class>` lesson is a week against that class: a week against a month, from the month hold
  in `paper_holding_shadows`, carried by `load_ideas` as `class_holds`. Every other week lesson is a week against
  the same day. A swing long is never measured against the same day: a week against the same day is no choice it
  ever has. That rules out the "proven" of `lesson_774513640bd9689fd1299235`. The traders' test reads a comparison
  only once both holds ended before its date (`hold_last_exit`). A pending month stays unknown.
- **`one_slot` is the ideas after the strategy's strongest that day, against the strongest.** Strongest means by
  `signal_score`; the others would be dropped, the strongest kept. Each ticker counts once a session. A session with
  an idea of unknown score, or with only one idea, is left out.
- **"Taught, not proposed" is said plainly.** Some lessons about a trader never become a daily proposal: a review's
  entry or exit finding (`sbs_review`, `cbs_review`, `prb_review`, `gap_review`, `momentum_review`,
  `swing_hold_review`), or a month or quarter hold. They are counted by family in the morning proposals
  (`lessons_taught_not_proposed`). In Sokratis's report each one says: "διδάσκεται, δεν προτείνεται καθημερινά: για να
  γίνει πράξη θέλει κώδικα και δική του μέτρηση, όχι το test των traders". The sentence of section 31 that
  `trader_advice.py` would let a trader follow such a lesson does not apply to these.

Tests: `tests/test_trader_advice.py`, `tests/test_sokratis_suggestions.py`.

## 39. Owner's request, 2026-12-14: Petros's gate variants and the second DCF, in shadow

(«καντα», on proposals 4 and 5 of `docs/agent_reviews/2026-12-12/petros.md`.) Research only: no verdict, readiness,
threshold or order changes, and no release-manifest file is touched.

**The gate: one variant of the three is measured** (`petros_gate_candidate.py`, Jarvis check
`petros_gate_candidate_shadow`). Counting the names before any test showed that two of the proposals are almost empty:
- *A positive free cash flow*: 0-7 names a night out of about 370 pass today's gate without one.
- *No `manual_review` with Medium risk*: 3 names in about 17,800 passes. Giannis's score already keeps Medium risk
  below 6.25.
- The evidence quoted for them (+2.05 for a positive free cash flow, -0.61 for Medium risk) compares all of Petros's
  names, mostly ones the gate already blocks. It says nothing about the names that pass. The report is corrected.

So only *candidates only, no `manual_review`* is tested. Pre-registered before any counted session, with the sizes
chosen on the number of names, not on returns:
- Entry sessions from 2026-12-15. Mean 10-session excess over SPY of the candidates the gate passes minus the
  manual_reviews it passes. A session needs 5 and 30 names.
- Judged once, at 60 sessions with whole windows: the difference at least 0.5 points with its 95% block interval above
  0. Deadline 2027-04-30.
- The autumn that chose it: +0.96 [-0.13, +2.07] over 44 sessions. Shown, never counted.
- Runs once a week (code review Π1), in Jarvis's twenty-minute pass on Saturday morning, or Sunday's if that one was
  missed. Sample and test are unchanged.
- If it were ever adopted, the traders would see about 10-25 names a night instead of about 370.

**The second DCF** (`dcf_v2.py`). Today's DCF discounts every company at 11%. Its WACC is never computed: no live row
carries a beta or a risk-free rate (0 of 915 valuations on 2026-12-13). The second one changes four things: a discount
from the company's WACC (Dimson beta, held within 7-15%), the mean of two to three years of free cash flow, diluted
shares, and mid-year flows. The risk-free rate is a policy constant (4.25%), not an observation. Pre-registered before
the first run, on the five-year month starts and on the companies both valuations cover: at 60 sessions its rank IC
must exceed today's with the 95% interval of the difference above 0, and it must pass the lab's own gate. Only then is
a nightly shadow built.

**Result (2026-12-14): no clear gain, so no nightly shadow and the DCF stays as it is.** 46,484 observations covered by
both, 2021-11 to 2026-12; rank IC of the new one against today's:

| sessions | new | today's | difference [95%] | only the WACC changed |
|---|---:|---:|---|---|
| 20 | +0.003 | +0.013 | -0.011 [-0.030, +0.005] | -0.011 [-0.024, -0.001] |
| 60 (the test) | +0.006 | +0.020 | -0.015 [-0.042, +0.008] | -0.018 [-0.033, -0.004] |
| 120 | +0.004 | +0.031 | -0.027 [-0.053, -0.007] | -0.024 [-0.038, -0.012] |

A discount by beta makes the order worse: it gives low-beta companies the higher values. On these companies today's
DCF has no proven edge either (IC +0.020, t 1.1 at 60). Finding 2 of the review (one discount for all) is therefore a
weakness of the valuation as a price, not a cause of its weak ordering. The proposal is closed; trying other bounds or
another risk-free rate on the same five years would be fitting them.

Tests: `tests/test_petros_gate_candidate.py`, `tests/test_dcf_v2.py`.

## 40. Owner's decision, 2026-12-14: an order never exceeds the approved amount (Thymios F5)

(«Ναι, τώρα».) Bug fix inside P1, in `alpaca_paper_trader.submit_paper_order`, which the trader and Miltos both use.
Orders in whole shares (every short, and a long Alpaca cannot split) were sized `max(1, approved // price)`, and 1
share when the price was unknown. So one share above the approved amount was sent anyway: 10 of 433 closed positions,
all shorts, at $285-$479 against $250 approved.

Now no order is sent when one share costs more than the approved amount (`order_exceeds_approved_notional`) or when the
latest price is unknown (`unknown_price`). There is no tolerance: $250.01 against $250 is not sent. The idea is recorded
as `submit_failed` with the reason and, like every failed submission, is not tried again that day. Every other order is
sized as before; fractional longs are still sent by amount. The limit holds at the latest price: a market order can
still fill a little above it.

For the measurements: from this change on, shorts in shares above the approved amount (about $250) are no longer opened.

Tests: `tests/test_order_size_limit.py`.

## 41. Owner's decisions, 2026-12-14: the list of the 2026-12-12 agent reviews («Ναι σε όλες»)

The owner accepted the orchestrator's proposals 4-11. Built the same day is only what reaches no order.

**After P1 (Jarvis reminders, due 2026-12-19).** The four ready branches, in this order with the full suite after each:
`yankos-after-p1`, `periklis-review-after-p1`, `miltos-calendar-after-p1` (before the early close of 12-24),
`momentum-long-pause-p2`. Then the fixes in Thymios and Koulis (`thymios_koulis_after_p1`): the trade plan is checked in
every flow, for one session as a log only, and a NaN or infinite score or limit is refused.

**Jarvis's loss rules are judged against their base (`jarvis_learning.against_base`).** "Confirmed" used to mean that
60% of at least 10 trades lost, while about 55% of every trade loses. Now one observation a session is taken: the share
of losing trades inside the rule minus the share among the other trades of the same session. A rule is judged once, on
its first 20 such sessions, and is confirmed at +10 points with one-sided p < 0.01 (0.05 over five rules, fixed so that
a new rule never moves an old verdict). The first verdict is locked. The open `rsi2_mean_reversion` proposal (6 of 10)
returns to collecting: 4 sessions, -28.5 points against the other trades of the same sessions.

**Sector packets: one period for the cash runway (`sector_evidence_sec`).** The latest cash was divided by the burn of
the last fiscal year, 273 days apart in 55 of 59 packets. Both are now of the same date, with the burn of the last
twelve months, as in `fundamental_lab`. Without a match the KPI stays unknown (56 of 69 therapeutics companies have one
on 2026-12-14).

**Four measurements, pre-registered before any counted session.** None is read by a score, gate, limit or order.

| What | Where | Test |
|---|---|---|
| Giannis's score without the 1.5 net-cash points, against the live score | `ordering_shadows.py`, weekly | top minus bottom 20%, 10 sessions: +0.5 points, 95% above 0, own spread above 0; once at 60 sessions from 12-15 |
| Giannis v2 with stock pay / revenue and cash runway (within the subcategory, not financials), against v2 | same | same |
| Koulis: exposure <= 80%, net side <= 85%, one sector <= 30% of the day | `koulis_limits_shadow.py`, every pass | kept minus cut, 5 sessions: +0.5 points, 98.3% above 0; once at 40 sessions a limit from 12-15 |
| P2-C: Miltos's confirmation against entering at the open | `period_experiments.py`, period P2 | P2's t-test and Holm (now 11 tests), judged 2027-02-02 |

All have the deadline 2027-04-30 except P2-C. Notes:
- A new definition of Core waits for the first test.
- The Koulis levels are starting values, not evidence. On 2026-12-11 held exposure was 26.5% and the book 98.3% net long:
  the direction limit alone would have cut 129 of 178 approvals. The test measures returns, not the risk a limit saves.
- P2-C leaves out a fill outside the stored day's range: SNDK's fills of October are before its later split, the stored
  prices after it. With them the average delay read 3.2% instead of 1.6%. In sample (36 sessions) Miltos against the open
  is -0.56 points a session. The open is a few minutes before the first possible order, which favours the open a little.
- P2-C's sample filter was corrected on 2026-12-14, before the period starts (code review): an approval without an
  opening, or refused by the broker or the amount limit, never reached Miltos and is no longer counted as his zero, as
  the registered text says. In sample that was 1,771 of 4,880 records, and the reading was -0.66 with them. The
  hypothesis and the test are unchanged.
- The two Giannis orderings run together on one read of the archived runs, and each session's KPIs are stored once:
  apart, they would outgrow the Saturday pass by the end of February. Their samples and tests are unchanged.

**The stop of held positions (F4) stays as it is.** The class stop did better on the 93 finished windows (+0.72 a
position), but worse so far on the 440 running ones (-5.5% against -4.6%).

Tests: `tests/test_jarvis_learning.py`, `tests/test_sector_evidence_sec.py`, `tests/test_ordering_shadows.py`,
`tests/test_koulis_limits_shadow.py`, `tests/test_period_experiments.py`, `tests/test_jarvis_decisions.py`.

## 42. Owner's decision, 2026-12-12: the Periklis review's fixes, for after P1

("ωραια καντα για μετα το p1", on `docs/agent_reviews/2026-12-12/periklis.md`.) Branch `claude/periklis-review-after-p1`, merged after P1 ends (2026-12-18) with Claude. `trader_trade_plan.py`, `catalyst_trade_lens.py` and `trader_confidence.py` are in the release manifest. No threshold, multiplier or filter rule changes. One order-path effect: an unknown ATR's stop (below). Numbered 39 because sections 37 and 38 reached `main` first.

- **The filter's control check (E1).** `paper_learning` compared the shorts the fundamental filter blocked with every shadow candidate, longs and the other trader included. It now compares them with the shadow candidates tagged `fundamental_filter=pass` of the same agent, playbook and direction (`filter_counterparts`).
- **The filter on shorts, pre-registered (R4): `filter_shadow.py`.**
  - Sample: blocked against passed, in the same cell, on the week hold (`week/fixed`), in excess over SPY and beta-adjusted. Per session, the cells' differences are weighted by blocked records.
  - Only sessions from 2026-12-21 are judged.
  - Test: >= 30 blocked on >= 10 sessions, mean >= 0.5 and a 95% interval resampling whole sessions above 0, on both yardsticks. Deadline 2027-06-30. The first final verdict is locked.
  - Jarvis check `fundamental_filter_shorts` raises every final verdict.
  - The long rule (Yankos's `avoid`) is shown as information only.
  - In sample (2026-10-15..12-11, not judged): +1.59 [-0.18, +3.48] over SPY, +1.73 [-0.09, +3.67] beta-adjusted, 102 blocked on 13 sessions.
  - Loosening the filter stays the owner's call.
- **Unknown stays unknown.**
  - `catalyst_trade_lens.py` (E5): a missing catalyst score or evidence gives no adjustment and is listed in `unknown_inputs`. Before, a missing score read as 0 and missing evidence as 0.5. Every current row carries the three fields, so no current score moves.
  - `trader_trade_plan.py` (E4): an unknown ATR gives no plan stop or take-profit (`limits_basis` `unknown_atr_session_default`, `atr_known` false), so the monitors use the session's own. Before, it read as 0 and gave the tightest stop. **On its own this loosens that position's stop** (the session's 3% instead of 1.25%; code review 2026-12-13). Merge order: `claude/yankos-after-p1` first. Its Koulis block (`trade_plan_atr_unknown`, reading `atr_known` false) sends no order on an unknown ATR, so the looser stop is never reached. Keep that block live in the merge.
- **Sizing (E2, E3).** A zero factor (High or Unknown risk, flat) now sizes no position, instead of being clamped up to `min_notional_usd`. Koulis already refuses a zero notional. The risk tier counting twice is noted in the code; the multipliers are unchanged. All of this is used only with `notional_source` `agent_suggestion`, which is off.
- **`risk_tier` (E6).** Documented as the trader's old label, not the company's risk: "High" on a candidate means risk Low. Not renamed.

**E7, the long's 0.35 margin (measured 2026-12-13, no change).** A long candidate needs its score at least 0.35 above the short score; a short only needs to be above the long one. Read on every Periklis signal stored in `data/market_intel.db` (`strategy_signals`, 87 nights 2026-06-13..12-13, 249,023 tradable rows): no row had a long score >= 7.2 within 0.35 of its short score, and none had both scores above their candidate lines. When either score reaches the line, the other is at least 2.21 points lower (1st percentile 3.32). The asymmetry has never decided anything, so it stays as it is.

**E3, the risk counted twice in sizing (owner 2026-12-13: "Να μείνει όπως είναι").** No change while orders use the session's fixed notional (`notional_source` default). The double count is noted in `trader_trade_plan.suggested_notional`, to be fixed before agent sizing is ever turned on.

**Code review 2026-12-13 (fixed on the branch before anything is judged).**
- `filter_shadow.py`: the interval is a circular block bootstrap of the sessions, in blocks of 5. Neighbouring sessions' week holds overlap, so resampling single sessions gave too narrow an interval: a risk of a false pass in a test that would loosen a filter (P1).
- `filter_shadow.py`: a session counts only once every record of it has its week hold stored, so no verdict locks on pending holds. After 30 days a hold that never came (no bars) is left out (P5).
- `paper_learning.filter_counterparts`: the passed candidates are taken from the same sessions as the blocked ones, not from any session of the cell (P3).
- `trader_trade_plan.py`: `atr_known` in every plan, and the text above corrected (P2).
- In-sample reading again (not judged; 2026-10-15..12-11, 102 blocked on 13 sessions): the means are unchanged, because `filter_shadow` already paired each session's cells. With blocks of 5 the intervals are +1.59 [+0.01, +3.55] over SPY and +1.73 [+0.05, +3.76] beta-adjusted. With 13 sessions there are only about three blocks, so the block interval is not wider here; it matters once the judged sessions are many.

Tests: `tests/test_paper_learning.py`, `tests/test_filter_shadow.py`, `tests/test_run_contracts.py`, `tests/test_trader_trade_plan.py`.

## 43. Owner's decision, 2026-12-22: an invalid number is refused by Koulis and Thymios

("ξεκίνα και τους άκυρους αριθμούς σε Thymios και Koulis"; findings K2 and F4 of `docs/agent_reviews/2026-12-12/`,
accepted in section 41.) A bug fix inside period P2 that can only refuse more: every comparison with NaN is False, so an
invalid number passed the check it was meant to fail.

- **Koulis, the score.** A missing, unreadable, NaN or infinite `signal_score` blocks the candidate as
  `unknown_signal_score` and is recorded as unknown (null). Before, NaN and infinity were approved; a missing score was
  blocked, but as `score_below_threshold` with a recorded 0.0.
- **Koulis, the limits.** A NaN or infinite `min_score`, `notional_per_trade` or `max_total_notional` stops the gate with
  an error, and the launcher sends nothing. An infinite value of a held position is unknown, as NaN already was.
- **Thymios, the limits.** A NaN, infinite or unreadable order or notional limit is an `IntentValidationError`, so the
  report reads `validation_failed`. A missing limit still allows no intent.
- **Thymios, the plan's amount.** A NaN `suggested_notional_usd` no longer matches every approved amount
  (`agent_suggestion` only, not the live flow).

No threshold or limit changes. "No limit" stays the finite 1,000,000 orders and 1e12 USD.

**The trade plan checked in every flow (F1)** is section 44.

Tests: `tests/test_risk_gate.py`, `tests/test_thymios_order_intent.py`.

## 44. Owner's decision, 2026-12-22: Thymios checks the trade plan in every flow, first as a log only

("ξεκίνα και τον έλεγχο του trade plan στον Thymios"; findings F1 and F2 of
`docs/agent_reviews/2026-12-12/thymios.md`, accepted in section 41.) The frozen plan drives the monitors' stops and
horizon, but Thymios checked it only when the agent sets the amount (`agent_suggestion`). The live flow sends `default`,
so its plans were never checked, and the SHORT gates were checked by Koulis alone.

- **The same checks, one function** (`trade_plan_problem`): authority, identity, hash, invalidators and exit logic,
  holding rule and horizon, SHORT gates. For `agent_suggestion` nothing changes: a problem refuses the payload.
- **Every other source: log only** (`trade_plan_log` in Thymios's report). It lists the intents it would refuse and those
  without a plan, refuses nothing and never raises. The plan's suggested amount is not compared there: the session's
  fixed amount differs from it by design.
- **Where to read it:** the session report, section Koulis and Thymios.
- **Before going live (read-only, 2026-12-22):** 98 of 98 approvals of 2026-12-18 and 4,691 of 4,691 candidates of the
  last 12 archived nights pass (for the archived candidates the SHORT gates were taken as resolved).

**Decided 2026-12-28, section 61.** The call was: after one session with the log, whether these checks refuse an order. Two points to decide
then: whether one bad plan stops that order alone or the whole session (today one bad intent stops all of them), and
what happens to an intent without a plan. Jarvis reminder: `thymios_koulis_after_p1`.

Tests: `tests/test_thymios_order_intent.py`, `tests/test_paper_session_report.py`.

## 45. Proposal, 2026-12-22: SEC records for new listings, and a second official SPAC and fund signal (nightly since 2026-12-28)

**Problem.** The SEC catalogue was read once, on 2026-09-16. On 2026-12-22, of 5,216 company listings, 116 distinct companies had no record under their ticker, and 7 tickers had a record of another company. They get no SEC vote on the classification desk.

**Refresh.** `research_registry/sec_evidence_refresh.py`: one request per company, open desk items first, at most 200 a run, no retries, stop after three network failures in a row or at the first rate limit. It writes evidence only; the nightly reassessment then applies what its rules allow. Nightly switch `universe.sec_evidence_refresh.enabled`, on since 2026-12-28 (below). Records that are only old are read when `--stale-days` is given: about 5,000 companies, so not during P2.

**Rules added to `instrument_decision`.** All use the filing list in the same SEC answer. "Open shell" means: the list was read at most 30 days ago and is complete, it has an S-1 and a 424B4, no 8-K with item 2.01 or 5.06 (merger closed), and no 6-K, 20-F or 40-F (foreign filers report no 8-K items, so a closed merger would not show). Anything else stays unknown.
- Code 6770 without a SPAC word in the name, plus open shell: SPAC (FFM, RACV, XIII).
- A SPAC word in the name with another code, plus open shell, plus a merger document (425, S-4, F-4, proxy): SPAC that carries its target's code (FVN, PLMK).
- N-CSR, N-CSRS or NPORT-P counts as the SEC fund signal, unless the list also has a 10-K (NXDT was a fund and is now a company); a second one is still needed (IVAI: the name). N-2 alone does not count, because business development companies file it too.

**Lookup.** A share class is also looked up with the SEC's spelling (BF.B is BF-B there).

**Checked 2026-12-22, nothing applied.** With the 154 records read into a temporary folder: 22 of 31 open items close (20 SPACs, 1 fund, SGRX keeps its class), 3 approved ones open for review (OIG, QUIT, TRLN), no other listing changes. "Open shell" was false for all 13 former SPACs found that have merged, and true for 24 of 25 active SPACs drawn at random; the other stays unknown. Thirteen is a small sample.

**Turned on, 2026-12-28 (owner: «Ναι, άναψέ τη»).** The one manual read he had approved ran on 2026-12-26 (148 of 148 answered) and the
nightly of 12-27 applied it as in the dry run: 20 SPACs and 1 fund. A plan on 2026-12-28 needs 2 companies (FMND, SYY). Same limits as
above; records that are only old are still not read. It can change a category, no score rule, limit or order file. To turn it off: `enabled: false`.

Tests: `tests/test_sec_evidence_refresh.py`, `tests/test_prepare_full_research_universe.py`.

## 46. Research review, 2026-12-23: Yankos's two unreviewed shorts, `mean_reversion_overextension` and `failed_breakout_reversal`

(Owner: "ξεκίνα και την ανασκόπηση για τα δύο short του Yankos"; from section 37 and `docs/agent_reviews/2026-12-12/yankos.md`
R4, R6, R7.) Research only: nothing the traders do changes here.

**Owner's decision, 2026-12-23: «Ναι, μετά την P2»** to recommendation 1: the overextension short sends no orders after P2
(2027-01-22) and stays in shadow. Jarvis check `yankos_overextension_short_pause`.
**«Όχι, όπως είναι»** to recommendation 2: failed breakout is not added to the list. It stays as it is, without orders because
its `catalyst_timing` gate cannot open; opening that gate would be a new decision. The return shadow test starts on 2026-12-28 (owner, 2026-12-23: **«Ναι, από 28/12»**);
its rules are at the end of this section.

**In short.**
- The strong five-year numbers come from stocks we could not short. On stocks that trade enough, neither short beats the
  average short of the same day after costs, at any holding time up to 20 sessions. None of the four judged tests passes.
- The two are rarely executed for different reasons. Failed breakout **cannot** reach an order: one of its gates can never
  open. Overextension fires rarely, and most of its ideas stop at Koulis's short gates.

### Method

`short_review_lab.py` (`scan`, then `report`). Its docstring holds the protocol, written before the first full run.
- **Data:** `data/price_history` to 2026-12-21, 4,997 stocks, signals 2022-01-04..2026-12-21, today's rule code.
- **Entry and exit:** in at the next session's open (as the traders do), out at the close of session h. One open trade per
  stock at a time for each h.
- **Two groups of stocks.** `lab`: price >= 3 and 20-day volume >= $2M, the filter of the older labs. `tradable`: price
  >= 5 and 60-day median volume >= $5M. The verdict is read on `tradable`.
- **Yardsticks:** over SPY, beta-adjusted, and the beta-adjusted edge over the same day's average short of the group.
- **Statistics:** one observation per session (the day's mean), circular block bootstrap, blocks of max(21, 2h) sessions.
- **Costs, round trip:** 0.2% from $20M a day, 0.5% from $5M, 1.0% below. No borrow fee.
- **Judged:** four tests, Holm over four, net edge over the same day on `tradable`. Everything else is descriptive.
- Nothing here is out of sample, and no parameter was searched.

### Question 1: where the proposals stop

48 paper sessions, 2026-10-15..12-22, unique stock x session, from the archived nights and the ledger. All of them ran code
from before merge `52fe3b6`. That merge does not matter here: it changes texts and the unknown-ATR case, and neither appears.

| Step | Overextension | Failed breakout |
|---|---|---|
| The rule fired (score >= 7.35) | 112 | 1,024 |
| Stopped at the fundamentals (not execution ready) | 65 | 577 |
| Yankos's candidates | 47 | 447 |
| Fundamental filter (short on a quality company) | 0 | 16 |
| Pre-open check | 3 | 22 |
| Koulis: `market_state_against` | 0 | 234 |
| Koulis: other blocks | 40 | 175 |
| Approved, Miltos never confirmed | 2 | 0 |
| Trades | 2 | 0 |

The ledger does not keep the reason of Koulis's other blocks and Koulis's file is overwritten daily, so those reasons are
**rebuilt** from the archived nights and the short gate data of 2026-12-22.
- **Failed breakout: not allowed at all, by accident.** Its catalog entry asks for `catalyst_timing`. That gate opens only for
  the strategies in `results_calendar.RESULTS_CATALYST`, and failed breakout is not one of them. So all 447 candidates carried a
  gate that cannot open, whatever the market state. No document records this as a decision.
- **Overextension: rare, then gated.** 47 ideas in 48 sessions, on 18 of them. Of the 40 blocked at Koulis:
  - 20 came before 2026-11-04, when the catalyst gate could not open for it either (F5, section 4).
  - 17 came after it with no results date within 92 days, a small float or high short interest. A stock often overextends right
    after its results, so the next ones are about 13 weeks away, just outside the window.
  - 3 are not explained by the gates. One had a long proposal on the same stock.
- The label `shadow` that both carry in `yankos_playbooks.json` blocks nothing. Koulis does not read it.

### Question 2: the five years

Beta-adjusted % per trade, day means, `tradable`. Overextension: 8,552 signals on 2,276 stocks. Failed breakout: 85,737 on 2,970.

| Sessions | Overextension, beta-adj. | over the same day | net of costs | Failed breakout, beta-adj. | over the same day | net of costs |
|---|---|---|---|---|---|---|
| 1 | -0.01 | -0.03 | -0.35 | +0.03 | +0.00 | -0.29 |
| 5 | +0.37 [-0.08, +0.82] | +0.22 | -0.09 [-0.51, +0.35] | +0.21 [-0.01, +0.46] | +0.10 | -0.19 [-0.37, +0.01] |
| 10 | +0.57 [-0.12, +1.28] | +0.28 | **-0.03 [-0.69, +0.66]** | +0.37 [+0.00, +0.73] | +0.14 | -0.15 [-0.40, +0.11] |
| 20 | +0.86 [-0.25, +1.89] | +0.25 | **-0.06 [-1.09, +0.97]** | +0.66 [+0.05, +1.25] | +0.22 | **-0.08 [-0.43, +0.29]** |
| 40 | +2.01 [+0.48, +3.54] | +0.82 | +0.50 [-0.75, +1.86] | +1.41 [+0.47, +2.34] | +0.45 | +0.15 [-0.48, +0.81] |
| 60 | +3.08 [+1.11, +4.90] | +1.34 | +1.02 [-0.37, +2.36] | +1.86 [+0.56, +2.95] | +0.33 | **+0.03 [-0.73, +0.77]** |

- **Judged (bold): Holm 1.00 for all four.** Blocks of 63 or 126 sessions give the same.
- **The answer does not hang on the assumed costs** (code review 2026-12-23, own calculation from the saved signals, stationary
  bootstrap). Before costs the four edges over the same day are +0.28 [-0.38, +0.95], +0.25 [-0.82, +1.27],
  +0.22 [-0.13, +0.59] and +0.33 [-0.37, +1.03]. The net column takes the costs off the signal only, not off the day's average short.
- The beta-adjusted column looks better at 40-60 sessions because the average stock lagged SPY after beta: the average short of
  the same day gains too (about +0.4 at 20 sessions). That is not the signal's edge.
- **Years**, net over the same day: overextension at 20 sessions +1.59, +0.50, -0.65, -0.64, 0.00 (2022..2026); failed breakout
  at 60 sessions +1.10, -0.07, -0.15, -0.57, +0.27.
- **Market state**, same measure: better in a falling market (overextension at 20 sessions +2.00 calm, +2.27 volatile; failed
  breakout at 60 -0.37 and +1.81) and about zero or below in a calm rising one (-0.53 and -0.22), where most signals are. The
  falling-market groups have 38-107 sessions and were not judged.
- **Tails** on `tradable`: held 20 sessions, 9% of the overextension shorts went 25% or more against us and 0.6% doubled. The worst
  lost 248%. Failed breakout: 7%, 0.2%, 294%.

**Why the older numbers looked strong.** On the `lab` group overextension still gives +4.77 [+3.55, +6.09] over the same day at 20
sessions. The table splits the signals by today's broker status ("easy to borrow", 2026-12-22):

| Edge over the same day, before costs | Overextension, 20 sessions | Failed breakout, 60 sessions |
|---|---|---|
| `tradable` and all short gates open today | -0.83 [-1.59, -0.05] | -0.97 [-1.67, -0.16] |
| Outside `tradable`, easy to borrow today | +1.22 [-0.57, +3.15] | -0.79 [-2.37, +0.78] |
| Outside `tradable`, **not** easy to borrow today | **+19.98 [+16.11, +23.90]** | **+22.74 [+19.78, +26.18]** |

The edge sits in thin or cheap stocks that are not easy to borrow. Koulis refuses exactly those, correctly.
The split was made after the results (scripts in the session's hand-over notes, not in the repository) and uses today's status, which partly follows from the later fall (a stock that collapsed is
harder to borrow now). It explains the old numbers; it is not a new test.

### Question 3: the holding time

- The plan asks for 60 sessions for both (40 for overextension in December). It comes from the horizon curve
  (`holding_horizon.decide`), measured on the `lab` group. **It rests on an edge that is not in the stocks we can short.** The
  catalog's own text says "intraday to 3 sessions".
- Held in practice: the two overextension trades left on `market_shock` in sessions 9 and 7. APP +10.7%, ATEN -9.4%.
- Today's exits replayed on a 60-session plan: half the trades are out by session 26, 46-47% on the stop (after 10-13 sessions on
  average), 21-22% on the market shock, 32% reach the end.
- Those exits cost against holding to the end, beta-adjusted: overextension +0.92 against +3.08 (difference -2.09
  [-3.49, -0.70]), failed breakout +0.84 against +1.86 (-0.93 [-1.61, -0.10]).
- For failed breakout the question falls away: at 60 sessions there is no edge left to match.

### Question 4: the live shadow

Ledger candidates 2026-10-15..12-22, fixed holds, beta-adjusted, before costs, day means.

| | Ideas / sessions | Week | Ideas / sessions | Month |
|---|---|---|---|---|
| Overextension | 47 / 18 | +1.58 | 45 / 16 | -0.89 |
| Failed breakout | 441 / 41 | +0.38 [-0.28, +1.01] | 311 / 27 | -0.54 |

- No interval where there are fewer than five blocks. No quarter hold has finished.
- **Not enough to say anything.** Overextension's week rests on 18 sessions with a spread of 6 points each, and its sign changes
  by the month. Showing an edge of +1.5 needs about 125 such sessions, well over a year at this pace.
- Failed breakout agrees with the five years: nothing visible.

### What the stored data cannot show

- **Borrowing.** There is no history of availability or fees; only today's flag. The fee that would eat the gain is unknown.
- **Delisted companies are missing.** Shorts on companies that went bankrupt are absent (the edge would look smaller than it was),
  and so are squeezes that ended in a buyout (it would look larger).
- **No past fundamentals in the lab.** Live candidates are nearly all risk Low; the lab takes every stock that passes the price
  and volume filter. Of the live ideas, 77% (overextension) and 93% (failed breakout) are in `tradable`.
- Dividends owed by a short are not counted, which flatters the shorts slightly.

### Recommendation

1. **`mean_reversion_overextension` short: pause its orders after P2, keep it in shadow.** Add
   `mean_reversion_overextension:short` to `paper_session.shadow_only_strategies`. The expected gain on stocks we can short is zero
   after costs, with a tail that can double against us. In P2 nothing changes; at the present pace that is about one trade a month
   at $250.
2. **`failed_breakout_reversal` short: leave it without orders, but by decision.** Add `failed_breakout_reversal:short` to the same
   list after P2, so the block is stated and not a side effect of a gate. Do not add it to `RESULTS_CATALYST`. No order changes.

**Way back for overextension: a shadow test, rules written before any of its data. The owner's yes, 2026-12-23: «Ναι, από 28/12».
The rules do not change after the session of 2026-12-28.**
- Sample: every Yankos `mean_reversion_overextension` short candidate in the ledger, one per stock and session, sessions from
  2026-12-28. No other filter.
- Measure: the `week/fixed` hold minus 0.5% costs, over SPY and beta-adjusted, one observation per session.
- Pass: >= 100 sessions with ideas, mean >= +0.5 and a 95% interval above 0 on **both** yardsticks (circular blocks of 5
  sessions). One final reading, at 100 sessions or on 2028-06-30. Fewer sessions by then: insufficient, it stays in shadow.
- A pass is a proposal to the owner, never an automatic return.

How these rules are read (written 2026-12-23, before the first session; sample, measure and limits are as above):
- An idea counts whatever became of it: traded, blocked, or taken down before the open. All its ledger records carry the same hold.
- The 100 sessions are the first 100 in date order with a known result on both yardsticks. Later ones are not read.
- A session counts once the week holds of all its ideas are stored, and holds back the ones after it until then. A hold still
  missing 30 days after its session never comes (the stock stopped trading) and is left out. The report counts these: a buyout
  in the middle of the week is a loss for a short that would go unseen.
- An idea with an unknown beta is left out of the beta-adjusted yardstick only.
- The interval: 95%, percentile, 4,000 resamples of the sessions' means, fixed seed.
- Sessions up to 2028-06-30 count. After that date the reading waits only for holds still on their way.
- Until the final reading the test's own report shows counts, never a return. The nightly learning report already shows the
  week holds of every strategy, this one too. Nobody is blind to them, so the rules and the date are what protect the test.

The ledger already keeps all it needs. Of the 47 ideas of 2026-10-15..12-22, all 47 have the week hold, SPY and beta. At the
present pace (18 of 48 sessions with an idea) 100 sessions take about 13 months. A session the pre-open check never ran for
leaves no record and cannot be added later.

No test is proposed for failed breakout: neither the five years nor the live shadow shows anything to test.

The test's code: `overextension_return_shadow.py` (read-only, Jarvis check `overextension_return_test` on every pass).

Tests: `tests/test_short_review_lab.py`, `tests/test_jarvis_checks.py`, `tests/test_overextension_return_shadow.py`. (Numbered 46: 43-45 are taken by branches waiting to merge.)

## 47. Research review, 2026-12-23: the other shorts that send orders, on stocks we can actually short

(Follows section 46, for the same reason: does the five-year evidence come from stocks that cannot be shorted?) Research only:
nothing the traders do changes here, and nothing that reaches orders may change before P2 ends (2027-01-22).

**Owner's decision, 2026-12-23: «Ναι, μετά την P2»** to all four recommendations: after P2 (2027-01-22) the four shorts send no
orders and stay in shadow. `scanner_config.json` does not change before then. Jarvis reminds from 2027-01-23, one check for each:
`gap_fade_short_shadow`, `momentum_12_1_short_shadow`, `rsi2_mean_reversion_short_shadow`,
`volatility_compression_breakout_short_shadow`. Still open: the SMA5 exit of the rsi2 short.

**Corrected on 2026-12-26** (owner, 2026-12-24: «Ναι, μετά το Σάββατο»). The price store held 95 stocks with certain wrong prices
(section 49), and this lab had read them. Measured again without them, **no reading and no recommendation changes**. Two explanations
were wrong and are corrected below; the numbers are under "Without the stocks with wrong prices".

**In short.**
- Four shorts can still send orders and had not been checked: `gap_fade`, `momentum_12_1`, `rsi2_mean_reversion` and
  `volatility_compression_breakout`. On stocks that trade enough, **none of them beats the average short of the same day after
  costs**, at the hold planned today or at the hold its evidence claims. Seven of the eight judged tests read "no useful edge",
  one (`gap_fade`, 15 sessions) "unproven".
- **One planned hold rests on stocks we cannot short:** on tradable stocks `gap_fade` goes from 7 sessions to the same day, in five
  samples out of five. The other three are planned for the same day on both groups.
- With all four recommendations taken, **no short strategy sends orders** after P2. That is one decision, not four small ones.

### Method

`short_universe_lab.py` (`scan`, `samples`, `curve`, `report`). Its docstring holds the protocol, committed (`0c50e53`) before the
first full run. Prices to 2026-12-21, 4,997 stocks, 764,509 signals from 2022-01-04, today's rule code.
- **Same as section 46:** entry at the next open, exit at the close of session h, one open trade per stock for each h, the groups
  `lab` and `tradable`, costs, one observation per session, block bootstrap, no borrow fee. `outside` = in `lab`, not in `tradable`.
- **Judged:** eight tests, Holm over eight, two-sided: the net edge over the same day's average short on `tradable`. Per strategy
  today's planned hold and the hold its evidence claims.
- **Reading, fixed before the run:** *holds* = above 0 with Holm p < 0.05. *No useful edge* = the 95% interval ends below +0.5%.
  *Unproven* = everything else.
- **Horizons:** the horizon curve rebuilt on each group with five sampling seeds and read by `holding_horizon.decide`. A decision
  counts as changed when at least four of the five seeds differ from today's.
- **Left out:** the shorts already in `shadow_only_strategies`, and the SMA5 exit of rsi2 (section 30), which is decided apart.
- **Control:** the two shorts of section 46, run through this code, give the same numbers in every cell compared.
- Nothing here is out of sample (the same five years chose these strategies) and no parameter was searched.

### The judged tests

Percent per trade, beta-adjusted, over the same day's average short of the group. The first three columns are before costs.

| Strategy, sessions | `lab` | `outside` | `tradable` | **`tradable`, net (judged)** | Holm | Reading |
|---|---|---|---|---|---|---|
| gap_fade, 7 (plan) | +1.28 [-2.00, +3.30] | +1.97 [-2.98, +5.51] | +0.04 | **-0.27 [-0.84, +0.26]** | 1.00 | no useful edge |
| gap_fade, 15 (section 32) | -2.42 [-14.28, +4.30] | -3.15 [-19.35, +7.10] | +0.20 | **-0.11 [-0.93, +0.65]** | 1.00 | unproven |
| momentum_12_1, 1 (plan) | +0.09 | +0.19 [+0.12, +0.26] | +0.02 | **-0.30 [-0.33, -0.26]** | 0.002 | no useful edge |
| momentum_12_1, 10 (catalog) | +0.94 [+0.43, +1.41] | +1.28 [-0.79, +2.89] | +0.29 | **-0.02 [-0.33, +0.25]** | 1.00 | no useful edge |
| rsi2_mean_reversion, 1 (plan) | +0.07 | +0.06 [-0.14, +0.24] | +0.05 | **-0.25 [-0.30, -0.21]** | 0.002 | no useful edge |
| rsi2_mean_reversion, 5 | +0.36 [+0.09, +0.65] | +0.89 [+0.14, +1.70] | +0.17 | **-0.13 [-0.31, +0.04]** | 0.47 | no useful edge |
| volatility_compression, 1 (plan) | +0.07 | +0.42 [+0.16, +0.68] | -0.10 | **-0.39 [-0.58, -0.25]** | 0.002 | no useful edge |
| volatility_compression, 10 | +0.13 [-0.52, +0.74] | +0.54 [-0.70, +1.77] | -0.09 | **-0.39 [-0.81, +0.04]** | 0.40 | no useful edge |

- The table is the run of 2026-12-23, with the 95 faulty stocks in it. The judged column holds without them; `lab` and `outside` do not
  for gap_fade, and for rsi2 at 5 sessions (next table).
- Holm 0.002 on the three same-day plans means the trade reliably **loses** its costs. Before costs those three are about zero.
- Costs average 0.3% a round trip on these signals.
- Blocks of 63 or 126 sessions change no reading.
- **Market state** does not rescue them: in falling markets the eight cells are between -1.29 and +0.25 net (57-109 sessions
  each, not judged).
- **Years:** no judged cell is positive in more than one year of the five.

### Without the stocks with wrong prices (2026-12-24)

The 95 stocks are left out of the signals and of the day's average short. Percent per trade; the first two columns before costs.

| Strategy, sessions | `lab` | `outside` | **`tradable`, net** | Reading |
|---|---|---|---|---|
| gap_fade, 7 | +2.65 [+1.90, +3.35] | +4.35 [+2.84, +5.73] | **-0.27 [-0.84, +0.26]** | no useful edge |
| gap_fade, 15 | +4.00 [+3.04, +4.98] | +6.62 [+5.08, +8.12] | **-0.12 [-0.94, +0.64]** | unproven |
| momentum_12_1, 1 | +0.08 | +0.15 [+0.10, +0.20] | **-0.30 [-0.33, -0.26]** | no useful edge |
| momentum_12_1, 10 | +0.99 [+0.66, +1.31] | +1.79 [+1.16, +2.42] | **-0.03 [-0.34, +0.25]** | no useful edge |
| rsi2_mean_reversion, 1 | +0.06 | +0.00 [-0.19, +0.17] | **-0.25 [-0.30, -0.21]** | no useful edge |
| rsi2_mean_reversion, 5 | +0.24 [-0.02, +0.50] | +0.34 [-0.31, +0.97] | **-0.14 [-0.31, +0.03]** | no useful edge |
| volatility_compression, 1 | +0.06 | +0.40 [+0.15, +0.66] | **-0.39 [-0.58, -0.25]** | no useful edge |
| volatility_compression, 10 | -0.01 [-0.63, +0.57] | +0.01 [-1.17, +1.05] | **-0.38 [-0.81, +0.04]** | no useful edge |

- **`tradable` hardly held them:** they made 24 of its 10,716 gap_fade trades at 15 sessions.
- **Leaving out whole stocks could favour this section's answer:** many of them collapsed, which is where a short earns. So the count was
  repeated leaving out only the trades that touch a wrong price (in the 252 sessions before the signal, or in the hold). The eight
  readings are the same.
- **Two symbols, one company:** 17 companies are stored under two symbols. Counted once, the readings are the same.
- **Horizons:** the ten curves were rebuilt without the 95. gap_fade on `tradable` is the same day in 5 samples of 5, as before. On
  `lab` it is 5, 5, 5, 15, 15.
- **273 more stocks have a jump that is real or cannot be judged** (section 49). They are unknown, not clean, and stay in. Without them
  too, gap_fade at 15 sessions reads "no useful edge" (-0.50 [-1.38, +0.32]) and the other seven readings stay.
- Not measured again: the splits by broker status and by market state.

### Where the older numbers came from

- **The typical trade gains outside `tradable`, not inside.** Median edge before costs at 10 sessions, `outside` against
  `tradable`, without the 95: gap_fade +4.84 and +0.78, momentum +1.49 and +0.26, rsi2 +0.46 and +0.24. Volatility
  compression is the exception (-0.14 and +0.21): it had no strong old number to explain.
- **For gap_fade the mean says the same:** +6.62 outside at 15 sessions and +0.19 inside, before costs. *Corrected:* the first
  version said the means on `lab` and `outside` "say nothing either way", because squeezes made their intervals tens of points wide.
  That width came from the faulty stocks.
- **Losses above 1,000%, corrected.** The first version named SMX, LICN and RYM as squeezes. LICN is a fault (4.7, then 580 two sessions
  later, on 2025-03-03). SMX has a false step of 5 times on 2025-11-18, the day of its gap_fade signal; its rise after that day is not
  listed as a fault. RYM is not listed at all: it rose over three weeks (-1,345% on a 15-session short). The two other
  gap_fade losses above 1,000%, DKI and SLXN, are also among the 95.
- **Today's broker status** (2026-12-22), `tradable` only, net. It partly follows from the later fall, so it explains, it does not
  test. On stocks easy to borrow today all eight cells are below zero: gap_fade 7 -0.51 [-1.04, -0.02], 15 -0.73 [-1.51, -0.00],
  momentum 10 -0.19, rsi2 5 -0.20, volatility compression 10 -0.57.
- **gap_fade: why section 32 had +1.50 at 15 sessions.** That review counted every signal, also those on a stock already held
  short. Counted that way, this lab gives +1.43 [+0.46, +2.40]; with one open trade per stock, +0.53 [-0.45, +1.48]. The
  difference is the repeated signals. Net over the same day, the 2,179 repeats give +5.05 [+3.24, +6.98]. Split by today's
  status they give +13.49 where the stock is not easy to borrow and +1.16 [-0.94, +3.22] where it is. Counting every signal, the
  judged number would be +0.79 [-0.03, +1.59]: still not a pass.

### The holding horizons

`holding_horizon.decide`, sessions, by sampling seed (seed 7 is the live one):

| Strategy | Today's filter (`lab`), seeds 7-11 | `tradable`, seeds 7-11 | Changes? |
|---|---|---|---|
| gap_fade | 7, 20, 60, 7, 60 | same day x5 | **yes, 5 of 5: 7 -> same day** |
| momentum_12_1 | same day x5 | same day x5 | no |
| rsi2_mean_reversion | same day x4, 30 | same day x5 | no |
| volatility_compression_breakout | same day x5 | same day x5 | no |
| Control: mean_reversion_overextension | 60, 40, 60, 1, 40 | 60 x5 | no |
| Control: failed_breakout_reversal | 60, 40, 60, 5, 60 | 60 x4, same day | no |

- On `tradable` the curve finds no stable edge at any hold for any of the four, in any sample. "Same day" is what `decide` falls
  back to then. It is not a sign that the same day works: judged above, it loses its costs.
- **Today's plan also depends on the draw.** The curve samples 4,000 signals per strategy and side, and on today's filter gap_fade
  comes out at 7, 20 or 60 sessions with the seed alone (5 or 15 without the 95 stocks), overextension at 1, 40 or 60. A new curve can therefore move a live hold
  without anything having changed in the market. This touches every strategy that takes its hold from the curve, longs included;
  it was not studied further here.

The curve compares a short with a random entry **of the same stock**, not with the day's other shorts. A stock that is in
`tradable` on the signal day has often just risen, so this comparison favours the short. It is a weaker test than the judged one.

### Longer holds, not judged

At 60 sessions two cells are above zero net on `tradable`: gap_fade +1.94 [+0.23, +3.50] and rsi2 +0.88 [+0.08, +1.67]. They are
two of 44 cells and were not in the protocol. On stocks easy to borrow today they fall to +0.47 [-0.96, +1.92] and +0.22
[-0.61, +1.09]. Of the gap_fade shorts held that long, 20% went 25% or more against us. They are not a reason for a longer hold.

### Limits

- **Borrowing:** no history of availability or fees. A fee would make every number worse.
- **Delisted companies are missing:** bankruptcies (the edge would look smaller than it was) and buyouts (larger).
- **No past fundamentals:** the lab takes every stock that passes price and volume; live candidates also pass Giannis, Petros and
  Koulis. This says nothing about whether those gates add something.
- **Split-adjusted prices:** a stock with later reverse splits looks dearer in the past than it was, so some cheap stocks may sit in
  `tradable`. That flatters the shorts there, and they still show nothing.
- Dividends owed by a short are not counted, which flatters the shorts slightly.
- **What the live system trades is mostly `tradable`:** 2026-10-15..12-22, 109 of the 116 trades of these four (gap_fade 14 of 14,
  momentum 65 of 69, rsi2 27 of 30, volatility compression 3 of 3). The verdict applies to them.

### Recommendation

All four for after P2 (the owner's yes is above). "Shadow" = the strategy goes into `paper_session.shadow_only_strategies`: no orders, its
ideas are still recorded and measured.

1. **`gap_fade` short: shadow.** Its hold rests on stocks we could not short. It is the least settled of the four (15 sessions is
   unproven, not refuted), so read P2-GF1 first: it compares holds on every candidate and needs no orders.
2. **`momentum_12_1` short: shadow.** The same-day plan has nothing to earn (+0.02 before costs) and pays 0.3. It is also the one
   that trades most (69 trades).
3. **`rsi2_mean_reversion` short: shadow for the same-day plan.** The SMA5 exit stays a separate decision. Before it is installed,
   its five-year check should be repeated on `tradable` and net of costs: its edge was +0.165 a trade before costs (section 30),
   about half of what a round trip costs here.
4. **`volatility_compression_breakout` short: shadow.** It has no edge on `tradable` at any hold, and outside it only a small one
   (+0.42 at 1 session, before costs). It hardly trades (3 trades).

With section 46, that leaves no short with orders. The paper account would then hold longs only and lose what
its shorts offset when the market falls. Any short offsets the market; these four add nothing to that by their choice of stock, in
falling markets either. Whether the owner wants such an offset, and with what, is a separate question.

Tests: `tests/test_short_universe_lab.py`, `tests/test_jarvis_checks.py`.

## 48. Research review, 2026-12-24: the planned hold depends on the random draw behind the horizon curve

(Follows section 47, which saw it on three shorts.) Research only: nothing the traders do changes here, and the change itself is
the owner's decision, not before P2 ends (2027-01-22). Numbered 48 because 44-47 are on branches waiting to merge.

**In short.**
- **Yes, the plan is partly a lottery.** For 10 of the 14 strategies and sides that can send orders, two curves that differ only in
  their random seeds disagree on the hold more than 10% of the time. For `gap_fade` short they disagree 87% of the time.
- **It happened live.** Over the four curve refreshes since October, 9 of the 14 live plans changed, 22 changes in all. Rebuilt
  without any draw, none would have changed.
- **More signals do not cure it.** The noise comes mostly from comparing each signal with *one* random session. Every signal against
  its stock's **mean** session gives one answer, always.
- **One answer is not a proven answer.** Five years of data do not settle most of these holds: resample the months and 11 of the 14
  move again.

### Method

`horizon_sample_lab.py`; its docstring holds the protocol, committed (`0de816e`) before the first run. Prices to 2026-12-22, 1,934,840
signals, today's filter (`lab`), today's `holding_horizon` code.
- The curve has three random choices with fixed seeds: which 4,000 signals are read, which random session of the same stock each is
  compared with, and the bootstrap. A draw changes all three. 100-200 draws per design.
- **`moves`** = the chance that two independent draws plan a different hold. **Unstable = above 10%**, fixed before the run.
- **Control:** the fast rebuild equals `exit_lab.collect` + `summarize` on a small store (tests), and the live seeds give section 47's
  plans for seed 7.
- *Correction to the protocol's text:* the curve has 23 strategy x side pairs (253 cells), not 22 (242). The 14 live ones are right.

### The plan by draw, on today's filter

Sessions; "day" = same day. Live = not in `paper_session.shadow_only_strategies`. The class decides which exit rules apply.

| Live strategy | Plan now (curve of 12-19) | Plans over 200 draws | moves | class moves |
|---|---|---|---|---|
| gap_fade short | 7 | 15: 18%, 5: 18%, 60: 14%, 30: 14%, 10: 12%, other 24% | **87%** | 65% |
| mean_reversion_overextension short | 60 | 40: 32%, 60: 28%, 10: 10%, 20: 10%, 15: 9%, other 11% | **79%** | 51% |
| support_bounce_swing long | 5 | 5: 40%, 60: 30%, 1: 13%, 20: 9%, other 8% | **73%** | 57% |
| failed_breakout_reversal short | 60 | 60: 56%, 40: 10%, day: 8%, 15: 8%, 30: 7%, other 11% | **66%** | 44% |
| failed_breakdown_reclaim long | 3 | 1: 46%, 2: 36%, 3: 8%, 5: 7%, other 3% | **65%** | 7% |
| rsi2_mean_reversion short | day | day: 66%, 60: 8%, 5: 6%, other 20% | **55%** | 52% |
| pre_run_breakout_confirmation long | 1 | 1: 50%, 5: 48%, 3: 2% | **52%** | 0% |
| controlled_breakout_swing long | 5 | 1: 57%, 5: 42%, 3: 2% | **51%** | 0% |
| early_accumulation_swing long | 5 | 3: 82%, 10: 12%, 5: 6% | **31%** | 22% |
| volatility_compression_breakout short | day | day: 86%, 1-7: 14% | **25%** | 24% |
| momentum_12_1 short | day | day: 96% | 9% | 9% |
| rsi2_mean_reversion long | day | day: 98% | 3% | 3% |
| high_52w_breakout long, volatility_compression_breakout long | day | day: 100% | 0% | 0% |

- **The longs too.** Five of the eight live longs are swing longs. Without a proven edge their hold is the best *estimate* inside the
  catalog's range, so it follows the noise. `support_bounce_swing` alternates between that and a proven edge at 60 sessions.
- The 9 shadow-only pairs: 8 are stable, `gap_continuation` short is not (89%).
- **Where it comes from** (live pairs unstable when only one thing is redrawn): the signals 7, the random entries 9, the bootstrap 0.

### It has already moved live plans

Plans as frozen in the archived nights, by curve refresh. (The first column is read from 11-05, when the swing-long rule came in.)

| Live strategy | 10-23 | 11-21 | 11-28 | 12-12 | 12-19 | No draw, same five dates |
|---|---|---|---|---|---|---|
| mean_reversion_overextension short | 60 | 40 | 40 | 20 | 60 | 40 x5 |
| gap_fade short | 5 | 15 | 15 | 5 | 7 | 60 x5 (see below) |
| failed_breakout_reversal short | 60 | day | 60 | 60 | 60 | 60 x5 |
| momentum_12_1 short | 10 | day | day | day | day | day x5 |
| support_bounce_swing long | 60 | 15 | 60 | 5 | 5 | 60 x5 |
| failed_breakdown_reclaim long | 3 | 3 | 5 | 1 | 3 | 2 x5 |
| controlled_breakout_swing long | 5 | 1 | 1 | 5 | 5 | 1 x5 |
| early_accumulation_swing long | 5 | 3 | 3 | 3 | 5 | 3 x5 |
| pre_run_breakout_confirmation long | 5 | 1 | 1 | 5 | 1 | 1 x5 |

- **Why, when the seeds are fixed:** the signal files have not changed since 2026-10-16, so every refresh reads the same signals. But
  the random session is drawn from the stock's history, which grows. Each refresh moves about nine entries in ten, by 2-10 sessions
  (median), and that is enough.
- **Checked on the rebuilt curves** (store cut at each date, all 23 pairs): 18 plan changes over the four refreshes. With the entries kept
  from the refresh before: 2. With no draw: 0.
- The rebuild gives the live plans of 12-12 and 12-19 back exactly. It does not for the three earlier curves; the store probably
  held other stocks then (not checked), and one more stock shifts every later draw.
- The plan is frozen at entry, so a refresh changes the holds of new positions only. Jarvis refreshes the curve weekly, **also
  inside P2** (next on 2026-12-26). P2's own tests use a fixed 5-session hold and are not touched.

### What makes the plan stable

| Design | Live pairs unstable, of 14 | Largest `moves` |
|---|---|---|
| Today: 4,000 signals, one random session each | 10 | 87% |
| 16,000 signals, one random session | 10 | 85% |
| Every signal, one random session | 10 | 79% |
| 4,000 signals, against the stock's mean session | 8 | 81% |
| **Every signal, against the stock's mean session** | **0** | **0%** |
| The same, 10,000 bootstrap samples | 0 | 0% |

The mean session is what the random one estimates; it asks the same question without the draw. By the rule fixed before the
run, the fifth design is the choice (the first with every live pair at 10% or below).

### What a stable plan does not say

- **The data themselves do not settle the hold.** With no draw at all, resampling the months of the five years (200 times) still moves 11
  of the 14 plans more than 10% of the time. The plan comes back in 80% of the resamples for failed_breakout short, 52% for
  gap_fade, 44% for overextension, 30% for support_bounce long and 20% for rsi2 short. Only the three always-same-day longs hold.
- **The curve on today's filter still counts stocks we cannot short** (sections 46, 47). A stable 40 or 60 for a short is stable
  evidence from the wrong stocks.
- **One broken price series decides gap_fade.** *Found after the results, not in the protocol.* PPCB goes from 0.10 to 22,000 in the
  store and "rises" 6,249,900% in one day (2025-01-29); this is surely not a return. It has two gap_fade signals, yet with it the
  drawless plan is 60 sessions and without it 15. No other plan changes. DKI, QH, LICN and COSM also have jumps of thousands of percent.
- These series do **not** explain the lottery: without the 12 most extreme stocks the live design is as unstable (11 of 14).

### Recommendation

**Read every signal against the mean session of its own stock, in place of 4,000 signals against one random session each**
(`exit_lab.py --horizon-curve`), after P2 and on the owner's yes. A refresh then moves a hold only when prices moved it.
What must come with it:
1. **Clean the price series first** (or leave out a stock with an impossible one-day move, by a rule written before looking at its
   effect). Without this one series can set a plan.
2. **After the decisions of sections 46 and 47 on the shorts**, not before. The new design changes 7 of the 14 live plans at once:

   | | now | new design |
   |---|---|---|
   | gap_fade short | 7 | 60 (15 without PPCB) |
   | mean_reversion_overextension short | 60 | 40 |
   | rsi2_mean_reversion short | day | 5 |
   | support_bounce_swing long | 5 | 60 |
   | controlled_breakout_swing / early_accumulation_swing / failed_breakdown_reclaim long | 5 / 5 / 3 | 1 / 3 / 2 |

   If the shorts go to shadow, the only large change left is `support_bounce_swing` long.
3. **Show the month-resampling share next to each plan**, so a hold that five years do not settle is not read as proven.

Not recommended: choosing "better" seeds, or the average of a few seeds. Both keep a draw in the plan.

### Limits

- Nothing is out of sample, and no strategy parameter, grid, FDR level or rule of `decide` was searched or changed.
- Companies delisted before the store was built are missing, as in sections 46 and 47.
- The 64 signals of the ticker `NA` are lost in `exit_lab.py`: pandas reads the name as a missing value. Repeated here on
  purpose so that the rebuild matches; too few to matter.

Tests: `tests/test_horizon_sample_lab.py`. The two checks made after the results (entries kept, extreme stocks) are scripts in the
session's hand-over notes, not in the repository.

### Owner's decision, 2026-12-24: the curve is changed now, installed on Saturday 2026-12-26

«κάν' την για να μπει το Σάββατο μαζί με τα άλλα· σιγά μην περιμένω 1 μήνα». The recommendation is not left for the end of P2. It is
the owner's own exception to the freeze, for this change only. The shorts of sections 46 and 47 stay as decided there.

**The rule for broken prices, written before its effect on any plan was measured.** (Known at this point: leaving out the 1, 2 or 12
most extreme stocks each gave gap_fade 15 sessions and changed no other plan.)
- A session whose close is more than **20 times** the close before it, or less than **1/20** of it, is a price break: a changed price
  basis, not a return. The largest one-day rise in the list above that has no such look is DRUG, 15 times.
- A hold that spans a break has an **unknown** result, for a signal and for the stock's mean session alike. Holds wholly before or
  after it count. Nothing is corrected or filled in, and every break found is listed in the curve's file.

**What was built.** `exit_lab.py --horizon-curve` reads every signal against the mean session of its stock and draws nothing.
`holding_horizon.py` and the rest of what `release_manifest.json` lists are unchanged; the curve's file keeps its schema. New: the list of price breaks, and
`horizon_curve_latest.md`, where each plan stands with its **support**, the share of 100 month resamples that give the same plan. No
trader reads the support.

**The plans it gives** (prices to 2026-12-22, computed from the study's arrays, support from 60 resamples):

| Live strategy | Curve of 12-19 | New | Support |
|---|---|---|---|
| gap_fade short | 7 | **15** | 37% |
| mean_reversion_overextension short | 60 | **40** | 48% |
| rsi2_mean_reversion short | day | **5** | 22% |
| support_bounce_swing long | 5 | **60** | 43% |
| controlled_breakout_swing long | 5 | **1** | 42% |
| early_accumulation_swing long | 5 | **3** | 75% |
| failed_breakdown_reclaim long | 3 | **2** | 33% |
| failed_breakout_reversal short | 60 | 60 | 83% |
| pre_run_breakout_confirmation long | 1 | 1 | 38% |
| momentum_12_1 short / volatility_compression_breakout short | day | day | 80% / 45% |
| high_52w_breakout, rsi2_mean_reversion, volatility_compression_breakout long | day | day | 95-100% |

- **Seven of the 14 live plans change once, on the day of the install**; new positions only. P2 experiments that compare fixed holds are not
  touched, but positions opened before and after the install do not have the same planned hold: read P2's paper results with this date.
- `rsi2_mean_reversion` short stops being a same-day trade until the shorts go to shadow after P2. Its edge (+0.34 in 5 sessions,
  before costs) is about what a round trip costs (section 47).

**The broken prices are a fault of the store, not of a few stocks.** Over 100 breaks at 20 times, many on the same days (2026-07-29 and
30, 08-04 to 08-12, 09-14): Yahoo answered single days on another split basis (NFE 0.33, 16.25, 0.33). At 3 times or more there are
1,026 moves on 544 stocks, real ones among them. The rule catches only the largest. Read with 10 instead of 20, every plan is the
same; with 5 or 3 only gap_fade (15, 5), rsi2 short (1, 5) and gap_continuation short (shadow only) move. Repairing the store is separate work.

**On Saturday 2026-12-26, in this order:**
1. After Friday night's run and Jarvis's pass have finished: that pass still refreshes the curve the old way.
2. Merge this branch with the rest of the package, then the full test suite.
3. `.\.venv-next\Scripts\python.exe exit_lab.py --horizon-curve` once (about 4 minutes). Without it the new code waits a week for Jarvis's
   next refresh and the traders keep the old curve.
4. Compare `output/strategy_lab/horizon_curve_latest.md` with the table above. Small moves in edge are normal; another plan is not.

To go back: the earlier `exit_lab.py`, and the curve of 12-19 (keep a copy of `horizon_curve_latest.json` before step 3).

**Checked on 2026-12-24, before the merge** (branch at `bc087c9`; output to a scratch folder, the live curve untouched): the full test
suite passes, 2,758 tests. One full run on the live prices, after the night of 12-23, gives every plan of the table above; support moves by at
most 8 points (100 resamples instead of 60). 1,934,840 signals, 112 price breaks. A second run gives the same file. It took **176 s** alone
and 297 s next to the test suite; the old curve took 250 s on 12-19 and Jarvis stops the step at 420 s (`jarvis_checks.json`).

Tests: `tests/test_exit_lab.py` (`HorizonCurveTests`).

## 49. Mixed price bases in the price store: cause, rule, fix and repair (2026-12-24)

Found while the draw was removed from the horizon curve (section 48). NFE closes 0.330, 16.25, 0.331 on three days in a row.

### Cause

**Yahoo, not a stock's market, and a store that never looks back further than a week.**
- When a stock splits, Yahoo must divide every earlier price. It does so late, in part, twice, or never, and one answer can mix both
  price levels. NFE split 1-for-50 on 2026-09-14. The first read of the store (2026-10-12) got 07-29, 08-04, 08-07 and 08-11 already
  divided and the days around them not: price 49 times higher **and** volume 1/50. The market did not move on those days.
- `_download` and `_merge` take the answer as it is. `_consistent` compares the last 7 days with what is stored: it can see a new
  basis there, never a mixture inside a first or full read, and never a split that Yahoo carries back more than a week late (31 of the 81 false
  steps are splits after 2026-10-12, when the store was already running: RYDE, PARA, SPWR, CAN).
- A second fault in the same place: when the full re-read after a split got no answer, the five stored years were replaced by
  the last week. No file in the store shows this today; it is fixed because it needs only one failed request.
- **PPCB is the same fault at the source.** Yahoo has a split of 0.5 on 2025-01-29 where the prices change by 62,500, and still has it wrong.

### The rule (written before any effect on a lab was measured; none has been measured)

A session is looked at when its close is 3 times the close before it or more (or 1/3 or less) **and** the two sessions' whole ranges are
apart by 2 times. Then:
1. **Another basis**: the jump is undone within 10 sessions and the price returns to within 2 times of where it was.
2. **A split not carried back**: Yahoo's own split event explains the jump, or the price rose while the day's volume stayed within 3 times
   the usual. A real rise of 3 times trades many times the usual shares; a change of basis divides them.
3. **A split carried back twice**: the price falls by the split's own factor on the day of the split.
4. Anything else is a **real move**, or **unclear** when the volume or the splits are not known. Both stay as they are.

Checked against the prices as traded (raw IEX bars since 2024-09, a source the rule does not use):

| The rule says | Market did not move | Market price jumped too | Not covered |
|---|---|---|---|
| other basis | 68 | 2 | 48 |
| split not carried back | 4 | 51 (the split itself) | 26 |
| real move | 1 (JTAI, seen once the split events are read) | 91 | 43 |
| unclear | 6 (AEON, JBIO: real falls on a split day; ENVB, KUST, RVSN: carried back twice) | 109 | 95 |

ABVX, CAPR (2025), QURE, SRRK and MDGL are read as real; DRUG (15 times on 2024-10-15) is not looked at, its two days' ranges are too close. One of the two exceptions in the first line was an error (PARA: a split, then a real fall a week
later); the split event now settles it in a fresh read. The other is AMTD, whose market price moved 22% that day.

### Size (5,425 stocks, 6.2 million sessions, prices to 2026-12-22)

- **95 stocks have a certain fault** (1.8%): 41 with stretches on another basis (118 stretches, 164 sessions), 79 with a false step (81), 25 with both.
- 24 of the 41 are the cluster of 2026: 17 stocks on each of 07-29, 08-04, 08-07 and 08-11, 10 on 09-14, 6 on 10-06, 10-08 and 10-15.
- **273 more stocks have a jump that is real or cannot be judged from the file**, because it does not hold the split events.
- The 20-times rule of the horizon curve misses every fault of 52 of the 95 stocks.
- No position in the paper files, open or closed, is in one of the 95; 2 of the 95 are on the shortlist of 2026-12-23.
- Not covered: faults smaller than 3 times (splits of 2-for-1 or 1-for-2).

### Yahoo's answer today does not repair everything

29 of the 95 were asked again on 2026-12-24 (40 stocks in all): 9 are right, 18 only in part, 2 have a split of the last days. AMTD, BURU, CAPS, DLXY, GP,
MBRX, NFE, REVB and SKIN are now right back to 2026-01-02 and wrong before it. A blind re-read would replace one fault with another.

### What was built

- `price_history_store.py`: split events are read with the prices (same requests) and never stored; every first or full read is checked, and an
  incremental read that brings a fault asks for the full history. Sessions on another basis are left out. Before an old step, the history is left out.
  A step of the last 10 sessions waits: the new sessions are not stored until Yahoo settles, so the stock counts as "behind" and its
  daily strategies are not judged. What is left out is listed in `data/price_history/_basis_unknown.json` and counted in `_status.json` (`basis`).
  A full read without an answer changes nothing. Faults stored earlier are not touched by the nightly update.
- `price_history_repair.py`: the dry run lists 368 stocks (95 faults, 273 to judge; about 3 minutes, asks nobody). `--apply` reads them again (10 batches;
  the nightly makes about 130), keeps a copy of each replaced file in `data/backups/`, leaves real moves untouched, and refuses while the nightly or
  another program of the ecosystem runs. Run later again, it also asks for the histories it cut.
- No price is converted or filled in. **The cost:** where Yahoo stays wrong the older years are lost to the labs. If nothing healed that is
  66,598 sessions (1.1% of the store), nearly all from stocks that collapsed and reverse-split, the ones a short would have earned on.
  Read later results on shorts with this in mind.
- `price_history_store.py` is in `release_manifest.json`: installing it inside P2 is a bug fix and needs the owner's yes.

### Who reads the store and could have been affected (none was run again)

| Reader | Exposure |
|---|---|
| `strategy_lab.py`, `exit_lab.py` (tables of 2026-10-13 and 10-16), `gap_reversal_lab.py`, `thesis_exit.py` | Direct: no limit on a rise. `gap_reversal_lab` reads a change of basis as a gap |
| `exit_lab.py --horizon-curve` | Direct. From 2026-12-26 the largest breaks are unknown; those under 20 times still pass |
| The strategy reviews and the short studies built on these labs (sections 44-48) | Through their signals and holds |
| `fundamental_lab.py` and what uses it (Giannis, Petros, Babis, `dcf_v2.py`, trader x v2) | Limited: returns cut at the day's 1st-99th percentile. Prices for ratios are not |
| `results_lab.py`, `tier_beta_check.py`, `market_state.py` | Limited: moves or betas are capped |
| `finra_short_interest.py` with `fundamental_lab.py` | Its split factors come from the store's volume, which has the same fault |
| `feature_registry.py`, `macro_environment.py`, `strategy_signals.py` | Only for such a stock on that night |
| Shadows on the traders' own candidates (`holding_`, `flip_`, `reentry_`, `profit_lock_`, `setup_gone_`, `ordering_`, `trader_v2_shadow`, `shock_exits_lab`, `petros_gate_*`, `period_experiments`, `paper_learning`, `sokratis_watch`, `earnings_journal`, `press_release_reader`) | Only if such a stock was a candidate; not checked |

### Code review (2026-12-24)

- A split within five days "explained" the first jump of a stretch, which was then read as two steps: the good years before it were
  left out and, on a busy split day, the wrong sessions stayed. Now only a split on the day of the jump, followed by a fall (PARA), is
  no stretch.
- Windows replaces no file another program is reading: one lab reading one file would have stopped the update of every stock after it.
  Such a file is now written as before. A full read that fails is no answer for that stock only. A close of zero is no jump.
- `--apply` leaves a file as it is when the answer begins more than 30 days later than the stored history (`short_answer`).
- **Known limit:** while a step waits, the last stored close is on the old basis. `preopen_check.py` compares the pre-market price with it,
  so the gap of such a stock is wrong until that close is 5 calendar days old; an older one is no reference (`MAX_CLOSE_AGE_DAYS`).
  It reads the close of any stock left behind the same way.
  With no reference close neither the gap nor new SEC filings of such a stock are checked: it passes with a note. The rule
  "unread filings -> watch", planned after P2, covers it.
- A split that Yahoo gives on a day without a close (ENLV, COSM: 2 of the 40 fresh answers) was dropped with the day. It now goes to the
  next session kept.

### The repair, 2026-12-26 (owner: «Ναι, σήμερα»)

`price_history_repair.py --apply` ran at 13:05, after the install (f5dd40a) and the curve's own check, in about two minutes.

| 368 stocks asked again | faults (95) | to judge (273) |
|---|---|---|
| replaced, whole history on one basis | 23 | 3 |
| replaced in part, older years unknown | 64 | 16 |
| cut before a step of the last days, waiting | 4 | 2 |
| left as it was: the answer starts much later than the stored history | 4 | 11 |
| left as it was: a real move, or still unclear | 0 | 241 |

- 112 files changed and nothing else; each has its copy in `data/backups/price_history_repair_20261226T110520Z/` (checked by hash). No written file has a
  certain fault left. INDV, LRHC, OMH and TGL still have theirs. 81 stocks are in `_basis_unknown.json`, with 51,195 sessions left out.
- EMBJ (Embraer) keeps only its sessions from 2026-11-17: Yahoo has not carried back the 1-to-4 change of its share.
- No open position had a certain fault.
- **The horizon curve, run again the same day: three plans of 23 changed**, two of them live. New positions only.

| Strategy | Before the repair | After | Support |
|---|---|---|---|
| pre_run_breakout_confirmation long (live) | 1 | **5** | 53% |
| rsi2_mean_reversion short (live) | 5 | **day** | 15% |
| gap_continuation short (shadow only) | 3 | **1** | 26% |

- Neither live change is a finding: the estimate behind the 5 sessions is +0.01%, with no proven edge, and rsi2 short had +0.33% in 5 sessions with
  21% support. A rehearsal that only cut the 95 stocks had shown the third change alone, and with another value (30).
- The fixed holds of P2-PR1 and P2-PR2 are not touched. Read P2's paper results of these two strategies with this date, as in section 48.
- To go back: copy the backup's files over the store, and `data/backups/horizon_curve_before_price_repair_20261226.json` over the curve. The
  weekly refresh of the curve reads the store as it is.

Tests: `tests/test_price_history_basis.py`.

## 50. Results dates of companies whose own release does not date them (2026-12-27; owner's yes the same day, installed)

**Why.** `support_bounce_swing` long and three shorts leave 3 sessions before the results window (F5, sections 4 and 5). For 23 of the 188
positions open on 2026-12-27 there was no usable date, so they would have sat through results: 19 had a date more than 14 days past, 4 had none.
Nearly all are foreign companies: they release results on a 6-K, which carries no items, so the estimate rests on the 20-F/40-F. "13 weeks
after a 20-F" means nothing, and a date that has passed is not moved to the next year. In the whole market 808 of 5,140 companies had
a date more than 14 days past.

**The dates that looked usable were late too.** For 23 more positions the date rests on a report and not on a release. Compared with
the next results date Yahoo gives: for 9 of them our window would open only after the results (AEM, AG, AGI, FSM, KGC, MNDY, OPRA, YMM, ZTO),
typically because a 40-F follows the results by about five weeks.

**Source.** The yfinance answer Babis already reads every night carries `earningsTimestampStart` and whether it is an estimate. For the 23
positions it had a date for all 23, 5 of them confirmed (ABEV, ARM, ASML, AU, TSM). Of 22 other positions 15 agreed with our own date to the day; of
the other seven, four are foreign (29-36 days apart) and three differ by 1, 2 and 7 days. The TSM date (2027-01-14) is the one on the company's own site. An estimate can move, so held companies are
asked every night (about 160 more requests a night). When Yahoo refuses, a held company keeps the stored copy it would have used before, and
the refusal stays in the run's count. How accurate Yahoo's estimates turn out to be was not measured: there is no history of them here.

**Rule.**
- `stage1_info_cache.py` keeps the date as `results_date` beside the stored fields; no score reads it. An answer that leaves it out keeps
  the last one with the day it was read; after 10 days it no longer counts. Being asked every night, held companies also get fresher
  fundamentals than the rest, so their scores can move a little earlier than before.
- An estimate that has just passed counts as pending for up to 14 days, like the SEC's, but only while Yahoo still gave it on its day or
  later, and unless a results release is known within the 7 days before it or later. Foreign releases are mostly unknown to us, so Yahoo moving
  to its next date is what ends it; an answer read before the day says nothing and is dropped.
- `results_calendar.py` writes `exit_date` only where the SEC's date is long past or missing, or rests on no release and its window opens
  later than Yahoo's. **Yahoo's date never delays an exit** and never replaces a date from the company's own release.
- `exit_date` decides the exit before results and the entry block of the same strategies, nothing else. `expected_date` stays the SEC's, so a
  short's catalyst (`catalyst_timing`) opens for no new order.
- A share class written with a dot (BRK.B) now finds its date, which the calendar keeps with a dash; for the exit and the entry block only.
- Koulis now reads the calendar for shorts too. Before, a short could have been opened that the monitor would close at once.

**Effect on the 188 positions** (simulated day by day with the stored dates; an independent recount gave the same for every one): 34 get an earlier or a first exit date, none a later one, none
leaves on the first day, no position stays without a date. For 21 of the 34 the position's own horizon ends first, so 13 can really change:
ASML 2027-01-19, ARM 01-26, TSEM 02-02, AEM 02-03, DRD, FSM and OGC 02-09, AU, BRC and GFI 02-10, OPRA and VTEX 02-17, SE 02-22. The TSM position
ends on 2027-01-04, ten days before its results. New positions in these strategies are not opened inside the same window.

**How well our own estimate works** (independent backtest without look-ahead, 2026-12-27): a position would have left before the results in
91.6% of 26,923 releases of domestic companies (2024-12-27 to 2026-12), but in 2.5% of 404 foreign 6-K results (October to December 2026, one
season, only companies whose 6-K our reader recognised).

**Known limits.**
- A date from the company's own release is kept even when Yahoo's is earlier. One held company has such a gap: PGY, ours 2027-02-08 (exit
  01-29), Yahoo's estimate 2027-01-28; its February releases of 2025 and 2026 support ours.
- The entry block fills up over about 7 nights: held companies the first night, about 1/7 of the rest each night.
- 45 companies still have a false early date (13 weeks after a 20-F/40-F). It can only close or block too early, but it also counts as a short's
  catalyst. Making it unknown would loosen exits, so it needs its own decision. No open position is affected.
- `stage1_info_cache.py` now writes a field that can close a position, but the list of `release_manifest.json` stays as it is inside P2. Add it
  after 2027-01-22. `results_calendar.py`, which judges the field, is in the list.
- The accuracy of Yahoo's dates can be measured after a season: every run's archive keeps that night's calendar with `exit_date` and `exit_source`.

**Release freeze.** `results_calendar.py` is in `release_manifest.json`. This is a bug fix (a date that cannot be right) and only a
stricter limit: it can close earlier or not open, never the opposite. It goes in only with the owner's yes. Read the results of `support_bounce_swing`
before and after the installation separately.

**To go back:** revert the commit; the extra field in the stored answers is then ignored.

Tests: `tests/test_results_calendar.py`, `tests/test_stage1_info_cache.py`.

## 51. The owner's category answers stay answered (bug fixes, 2026-12-28)

Three weaknesses of the review desk, found on the six symbols the owner decided that day. Classification only: no score rule, limit
or order file changes, and nothing in `release_manifest.json`.

- **A chosen category was asked again the next night.** The desk item kept the category from before the choice, so the same votes looked
  like news (TRLN, QUIT). `owner_decision` now stores the category the owner left. The item still opens when that category changes or when the
  sources agree on something new.
- **An approval was dropped when the base became a broader category above it** (AATD: biotech approved, then the base said "medicines").
  `carry_forward_overrides` now carries it: the base says less, not something else. A deeper or different base, or another instrument type,
  still goes to the owner.
- **Jarvis called "keep it" a strong suggestion while two sources contradicted it.** He cannot see that a company changed its business
  (TRLN after its merger), so the suggestion is weak and says so.

Checked on a copy of the registry with a next-night snapshot: the old code opens 2 items, the new one none, and no symbol's category differs
from today. TRLN and QUIT were decided before the fix, so they need one confirmation again after it is installed.

## 52. Owner's decision, 2026-12-28: Sokratis's proposals are compared with their like

(«Ναι, διόρθωσέ τη».) Jarvis's report said the "avoid" proposals came out reversed: the avoided candidates did +0.54 points a day better
than the rest over 40 sessions, while the avoided watch ideas did -0.30 over 14. A read-only check on the data to 2026-12-18 found:

- **Luck was not ruled out.** Over 5-session windows the difference was +0.52, and its 95% interval held zero. On the 14 sessions both groups
  share, the candidates read -0.20.
- **It compared strategies, not stocks.** Most avoided ideas belong to a strategy that was flagged whole that day.
- **Results lessons were compared with companies that announced nothing.** Any long in a week with results did +0.91 better
  (interval +0.22 to +1.61), whatever the results said. The traders' own test had the same flaw.

**What changed.**

1. **The traders' test** (`trader_advice.TEST` version 3, which replaces version 2 of section 38). An `avoid` / `prefer` lesson about a company's
   results is compared only with ideas that also have `results_this_week = yes` (`sokratis_suggestions.comparable`). An idea whose results
   week is unknown is in neither group. A lesson about having results at all still reads every idea. The short page reads the same figures
   and says whom they compare.
2. **Jarvis's figures and the weekend self-review.** Flagged and other ideas are compared inside the same trader, strategy, side and
   results-week state (`fair_days`). The text says right or wrong only when the 95% interval over windows excludes zero and there are at
   least 10 windows; otherwise "luck" or "little sample". It also says how many flagged ideas had one like them. The rehearsal's own
   measurement (`trader_advice.evaluate`) uses the same comparison.

**Decided after seeing data.** This change to a pre-registered test was made with the holds to 2026-12-18 in view. The minimum of 10 windows,
the 0.5 margin, alpha 0.05, Holm and the beta condition are the same. Among the effects: Periklis's "prefer improving gross margin" goes from
+1.06 to -0.38, and his "avoid decelerating revenue" from -0.19 to -2.01, so the change also helps some lessons. Nothing is proven under
either version for December. A stored judgement of an older version is made again on the next morning pass.

**What it cannot say.** A lesson that flags a whole strategy has nothing to be compared with inside it. On this data 1,950 of 8,636 avoided
candidates could be compared.

No order, limit, score or lesson status changes, and no `release_manifest.json` file.

Tests: `tests/test_trader_advice.py`, `tests/test_sokratis_suggestions.py`, `tests/test_sokratis_page.py`, `tests/test_agent_reviews.py`.

## 53. A session whose last steps failed is not marked as done (bug fix, 2026-12-28; owner's yes and installed 2026-12-29)

On 2026-12-28 the charger was unplugged at 19:07 and Windows ended the task "Ecosystem Preopen Check", which was set to stop on battery. The
orders and the monitors worked to the close. After it the report, the ledger, the learning evaluation and Jarvis all ended with 0xC0000142
(Windows could not start them), and `start_trader_afternoon_session.ps1` still wrote `after_close_done_20261228.txt`. A second start would
have said "nothing to resume". The four steps were run by hand the same night and the task no longer depends on the charger.

**What changed.** `Invoke-AfterClose` marks the day as done only when all four steps ended with exit code 0 and the report on disk is the
day's. Otherwise it names in the log and in a notification the steps that did not finish, and a second start the same day repeats them (all four
can be repeated). "Jarvis's report is ready" is shown only when Jarvis ran. One failed step still never keeps the next from running.

The file is in `release_manifest.json`: a bug fix inside P2. No order, limit, monitor or start time changes.

Tests: `tests/test_session_watch.py` (`AfterCloseTests`).

## 54. Petros's fundamental-only model: a fair check and a five-year test (owner's yes, 2026-12-29)

**Written before the five-year results.** The commit that adds this text holds no result of the lab.

**Why.** The model's nightly ROC AUC fell from 0.61 (2026-11-17) to 0.54 (2026-12-29). A read-only diagnosis that day found:

- The fall is real. On the newer dates the model does not order companies: 0.511 [0.478, 0.539] within the same date, against 0.597 on dates up to 10-19.
- The check was too kind. Its folds trained on labels that did not exist yet on the day of the test: a 20-session label ends 20 sessions later. All
  test days of the first 0.61 were at or before 10-19, and the first large batch of labels matured on 10-20. With matured labels only: 0.484 [0.454, 0.517].
- Pooling dates and repeated weekend runs moved the "no skill" level to about 0.535 (company-shuffled features), not 0.50.
- What the model had learned reversed: low-liquidity companies did better in early autumn and no longer in November.

**The nightly check, from now on (`petros_trainer.evaluate_matured`, fundamental-only model).** One row per company and target session. Every test
date is scored by a model trained only on labels whose target session was before that date. The AUC is measured inside each date and averaged over the dates,
with an interval from blocks of dates. The final fit, the features, the target (+2% in 20 sessions) and the shadow are unchanged. No score, verdict or order reads it.
The thresholds of section 14 (0.60 now, never below 0.55) stay, and the earlier nights' figures still count for the 0.55: a new measure does not erase a failure.

**The five-year test (`petros_model_lab.py`), run once.**

- *Data:* the month-start observations of `fundamental_lab.py`, point in time. Companies with a rule score of at least 55 that day (the shortlist's stay level).
- *Features:* those of the live model that have a history: Giannis's rebuildable partial score, its tier, the risk level, the four balance-sheet flags and their
  count, each with a known/unknown flag. **Not covered:** catalysts, short interest, insider counts, institutional ownership, instrument type.
- *Model:* the live one (standardised logistic regression, balanced classes), the live target: +2% or more in 20 sessions.
- *Order in time:* refitted every month on all earlier months whose 20 sessions ended before that day; first test after 12 such months.
- *Primary measure:* the AUC inside each month, averaged over the months; 95% interval from 3-month blocks.
- **Passes** only if all hold: mean AUC >= 0.53; the interval's lower end above 0.50; mean AUC above 0.50 in at least two thirds of the calendar years
  with six or more test months; and better than Giannis's partial score alone in the same months (interval of the difference above 0).
- *If it passes:* it is worth designing a new model, with its own test and the owner's yes. The current one is not promoted by it.
- *If it fails:* no evidence that this kind of model adds anything; the proposal to the owner is to stop training it.

**Second question, does the market explain the reversal?** Per month, the AUC of the low-liquidity flag alone against SPY's return over the same 20 sessions.
Rank correlation, 95% interval from 3-month blocks. Interval clear of 0: supported. Otherwise: not shown.

**Descriptive only, no verdict:** the same with 60 sessions and with "above that month's median" as the target; a model trained on the last three matured months only
(closer to what the live model has had), and how often it reverses.

**Known before the run:** the 60-session five-year result of each flag (babis review, 2026-12-04), so the test is not blind to their direction; the walk-forward
uses none of it. Today's surviving companies only. The history of shortlist membership is not rebuilt, only its stay level.

**Result (one run, 2026-12-29, after the text above was committed): failed, on all four conditions.** 5,241 companies, 49 test months (2022-11 to 2026-11),
about 730 to 1,020 companies a month. Report: `output/strategy_lab/petros_model_lab_latest.md`.

| | AUC inside the month | 95% |
|---|---|---|
| the model | 0.500 | 0.488 / 0.511 |
| Giannis's partial score alone | 0.521 | 0.510 / 0.534 |
| the model minus the score | -0.022 | -0.040 / -0.007 |

- By year: 2023 0.484, 2024 0.498, 2025 0.516, 2026 0.503. Two of four above 0.50, two thirds were needed.
- **The market does not explain the reversal, as far as five years can show:** rank correlation of the low-liquidity flag's AUC with SPY -0.15 [-0.42, 0.10], 61 months.
  The good early-autumn figures look like the pattern of one period, not a rule that switches with the market.
- Descriptive: above the month's median 0.513 [0.506, 0.520], 60 sessions 0.497, three months of memory 0.506 [0.491, 0.519]. None reaches 0.53.
- The nightly check on the live rows (copy, 2026-12-29): 0.486 [0.461, 0.519], 26 dates, below 0.50 on 16 of them. The old check said 0.540.

**What it does not say.** Catalysts, short interest, insider counts and institutional ownership have no history here and were not tested. In the live rows the
catalysts alone were weak (0.536 on the next block of dates, 0.497 on the last).

**Owner's decision, 2026-12-29 («Άσ' την να τρέχει»):** the nightly training goes on, in shadow, with the new check. It changes no score, verdict or order.

Tests: `tests/test_petros_matured_check.py`, `tests/test_petros_model_lab.py`. **To go back:** revert the commits; the registry keeps every night's figures.

## 55. The sector packets say what they really hold (owner's yes, 2026-12-29)

("προχώρα με τον καθαρισμό στα πακέτα των τομέων".) From the review of 2026-12-12 (`docs/agent_reviews/2026-12-12/sector_agents.md`, findings 3-5 and 9-11).
Nobody reads the packets for a decision: no score, verdict, limit or order changes, and no file of `release_manifest.json`.

**What was wrong.** A 10-K sentence that contains a KPI's name counted as the KPI. Of 895 "adequate" packets on 2026-12-29, 649 had no figure at all.
Of the 136 sentences kept as banks' capital ratios, most quoted the minimum of the rules.

**Now.**
- **A sentence is description.** It stays in the packet and in the coverage, but only a figure (reported in XBRL or calculated from it) makes a packet
  adequate or complete. `sector_kpi_counts` says how many KPIs are figures and how many only sentences. This narrows the tier the owner approved on 2026-10-06.
- **A bank's capital ratio must be its own.** Kept: a percentage, stated for a date or in the past, with no word of a requirement or a covenant
  (`filing_sector_text.states_own_ratio`). Some true sentences are lost (FFIN); the KPI is then unknown.
- **Dollar levels** (inventory, remaining obligations, loss reserves, investment income) carry `comparable_across_companies: false`: facts, not something to rank by.
- The daily report counts figures and sentences apart. Section 21 is corrected where the review found it wrong.

**Effect, the 1,174 packets of 2026-12-29 recomputed:** adequate 895 -> 246, partial 180 -> 830, complete 9 -> 8, insufficient 90 as before. The fall is the new
counting, not lost data. Bank sentences on capital ratios 136 -> 14, read one by one; 61 banks go back to unknown.
About 650 more `sector_evidence_partial` records a night: that reason is tracked and never asks for action (`research_run_receipt.TRACKED_NOT_ACTIONABLE`).

**Not done.** The stored sentences are filtered when read, and the extractor's version stays, so no 10-K is downloaded again; a bank whose two stored
sentences were both rules gets its own ratio, if it states one, with its next 10-K. The other text KPIs still match by keyword. `confidence` still reads
"low" wherever a field is unknown, which is everywhere. Bank KPIs from XBRL would need their own five-year test first.

Tests: `tests/test_sector_packet_cleanup.py`. **To go back:** revert the commit; published packets are never rewritten.

## 56. A confirmatory test for insider buying, rules before results (owner's yes, 2026-12-29)

("προχώρα με το τεστ για τις αγορές των στελεχών".) Rules: `docs/superpowers/specs/2026-12-29-insider-buying-confirmatory-test-design.md`. Code: `insider_confirm_test.py`.

**What the spent months say now** (2021-11..2026-11, 60 sessions, the day's own size): companies with an opportunistic insider buyer minus the others: all +3.03 points (t 4.3),
under $300M **+5.63** (t 4.4), $300M and above **+0.70 (t 1.3)**. Section 11's "holds in large caps every year" came from wrong sizes and is withdrawn.

**The test.** Micro caps only, 24 months 2027-01..2028-12, judged once after 2029-03: at least +3.0 points, t >= 1.895 on 8 blocks, median and both halves positive. By
simulation a wrong pass is 2%, a real effect as large as seen passes 82% of the time, half as large only 25%.

**What it cannot give.** The large companies, which are nearly all the traders look at, are not tested: the effect seen there is too small to confirm in useful time. Of the
traders' matched candidates in October and November none was a micro cap with such a buyer, so even a pass changes little unless Babis looks for them.

Shadow only: no score, gate, lesson or order. Jarvis writes each month's company list and reminds of the verdict. Until then the code shows counts, never a return.

## 57. The nightly waits for Yahoo's last close (bug fix, 2026-12-30; owner's yes the same day)

**What was wrong.** Yahoo fills the last session's daily close hours after the bell. Bulk price bars made the nightly faster, so since the night of
2026-12-28/29 the price update runs at about 20:20 New York instead of 21:10 or later. On 12-29 and 12-30 all but a handful of the 1,236 shortlisted symbols had
no last close, the second read minutes later changed nothing, and no daily strategy of Yankos or Periklis was judged. At 01:12 New York on 12-30
Yahoo had the close. The paper session of 12-29 approved 44 ideas, 42 of them `support_bounce_swing`; the day before that strategy had 14 of 43.

**When the close comes** (nights since the second read exists, 2026-12-16): missing at 20:29, 21:10, 21:37, 21:47 and 21:56 New York, partly there at 21:37 on
12-17, complete at 21:37 on 12-16, 22:09 on 12-24 and 22:22 on 12-18. A few nights only, so the hour is not a rule.

**Now.** Before the shortlist update, `price_history_store.wait_for_last_close` asks for 20 symbols spread over the list every ten minutes and goes on when 90% of
them have the close, or at 23:00 New York. Nothing is stored or filled in while it waits. If the close never comes, the update runs as before and
Jarvis reports it. The nightly becomes up to about 2 hours 40 minutes longer. Later runs (after 23:00) and the full update do not wait.
The nightly's fallback (about 17:45 New York) and a manual evening run with `--shortlist` can wait longer, over 5 hours. Symbols that already have the close
stored count as ready, so a resumed run does not wait for one that Yahoo never fills. The 90% is a sign, not a measurement: with 20 symbols it can go on
while 15-25% of the list is still missing; Jarvis reports a share above 20% (code review, 2026-12-30).

`price_history_store.py` is in `release_manifest.json`: a bug fix inside period P2. No score, limit, strategy or order rule changes, but the daily strategies get
judged again, so other ideas can reach the traders than on the two broken nights.

Tests: `tests/test_price_store_wait.py`. **To go back:** revert the commit.

## 58. A company that moved to a new SEC number is followed, not failed (bug fix, 2027-01-01; waits for the owner's yes to install)

**What was wrong.** The control plane binds each listing to one SEC number and refuses a second one, because a ticker can pass to an unrelated company. Its key
never changes: the stored company profiles date from 2026-09-17. So a company that moves to a new legal entity failed every night: NVGS (Navigator Holdings ->
Navigator Gas plc) and PBT (Permian Basin Royalty Trust -> PBT Land & Minerals), and the step `control_plane_batch` ended with code 1.

**Now** (`issuer_succession.py`).
- The new number is accepted when the SEC filing index holds a merger filing (425, S-4, F-4) that names both companies. The listing gets a second key; the old
  binding stays untouched.
- Otherwise nothing is bound. The company is counted as `identity_gap` with the reason `issuer_changed_not_confirmed`, and the daily report names it.

**Trial on a temporary copy of the 2026-12-31 bindings:** 3 listings get a second key (NVGS, PBT, CDLR: Cadeler A/S -> Cadeler plc), 1,430 keep theirs, none is
unconfirmed.

**What it does not do.** It does not bring the old company's figures: the new number of NVGS has no reported financials yet, so I expect "blocked" until the
new company reports. The filing index starts on 2026-05-14; an older move is reported as unconfirmed. A shared merger filing shows a deal between the two
companies, not that one replaced the other; the ticker itself comes from the SEC's own list.

No file of `release_manifest.json` changes; no score, limit or order. Tests: `tests/test_issuer_succession.py`. **To go back:** revert the commit; the added
bindings stay and the guard refuses again.

## 59. When a nightly reads "needs a look" (owner's yes 2027-01-01, «Ναι, να μπει»)

**What is wrong.** A run is `completed` only with zero open evidence gaps. There are always about 240, so all 85 finished runs since 2026-10-03 read
"needs a look", the good ones and those on which Yankos could judge almost no symbol.

**Now** (`run_status_rule.py`, asked last by the nightly's launcher). A night needs a look when any of these holds, and the daily report names it:
- technical errors, failed checks, a failed audit, a failed step after the research, or a company whose analysis failed;
- more than 20% of Yankos's symbols had no close of the last session (the share at which Jarvis reports the price store as failed);
- open gaps per shortlisted company more than 10% above the median of the previous 14 runs.
A figure that was not recorded is unknown and asks for a look. If the rule itself fails, the label stays "needs a look".

**Replay.** The closes figure exists in the archived trader files since 2026-12-12: 18 of the 85 runs. The other 67 stay unknown, so "needs a look".
Failed companies are counted as after section 58 (since 2026-11-09 every failure was a company with a new SEC number).
- 9 of the 18 become `completed`: 12-12, 12-13, 12-14, 12-15, 12-17, 12-25, 12-27, 12-28, 12-31.
- 7 lacked closes: 12-16, 12-18, 12-22, 12-23, 12-24, 12-29, 12-30. 2 had technical errors: 12-19 (2), 12-21 (9).
- The gap margin (5, 10, 15 or 20%) changes nothing on these 18. On the older runs 10% also marks 11-04, 11-05 and 11-06, a step up to a new level.

**What it does not see.** A slow night (12-31 waited for the SEC because an index day was missing, and reads `completed`), and gaps that grow slowly.
The 20% and 10% are chosen, not fitted; 18 nights are few.

It changes a label only: no score, limit, strategy or order, and no file of `release_manifest.json`. Tests: `tests/test_run_status_rule.py`.
**To go back:** revert the commit.

## 60. Petros values a company only when its amounts are in dollars (owner 2027-01-01, «ξεκίνα το νόμισμα»)

**What is wrong.** Yahoo gives a foreign company's amounts in its own currency and the price of its US listing in dollars.
Petros's DCF and Yahoo's price-to-sales set one against the other: Sony was "worth" 5,282 dollars for a price of 26.

**Now.**
- Yahoo's `financialCurrency` is stored with the company information and reaches Giannis's row as `financial_currency`.
  When Yahoo does not give it, the currency of the company's own SEC statements is used; a dollar translation beside
  another currency for the same period is not the reporting currency.
- Amounts not in dollars, or in an unknown currency: the DCF is `not_assessed` with the reason, and price-to-sales is
  unknown for Petros (`valuation_currency` on his row says why). Nothing is converted: no dated exchange rate is stored.

**Measured read-only on full_research_20270101_014641** (1,231 companies, baseline reproduced for all; SEC currency
only, since Yahoo's was not stored yet): 96 report in another currency, 25 unknown. The DCF becomes unknown for 58 and 16 of
them. `priced_in_status` changes for 17. No Petros score, verdict or `execution_ready` changes.

**What it does not fix.** Price-to-book of some foreign companies is wrong too (ASML 1,163, SAP 64), and so is the forward
P/E of KSPI (0.013), which passes a rule of Giannis: changing that moves a score, so it needs its own yes.

No file of `release_manifest.json` changes. Tests: `tests/test_valuation_currency.py`. **To go back:** revert the commit.

## 61. Owner's decision, 2026-12-28: Thymios refuses the order with a bad trade plan (from Saturday 2027-01-02)

(«Ναι, ετοίμασέ τον», to "shall I prepare the check so that it stops the order with a broken plan?".) It follows section 44, whose log
read 43 of 43 approvals sound in its first session (2026-12-28). A stricter check only: it can refuse an order, never open or enlarge one.

- **Only that order stops.** An approved intent whose plan fails `trade_plan_problem` (authority, identity, hash, invalidators and exit
  logic, holding rule and horizon, SHORT gates), cannot be read, or is missing is refused. The other orders of the session go on.
- **One door.** `intents_for_agent` leaves the refused intents out, and both the traders and Miltos take their orders from it.
  Koulis's file is not changed: it still lists what he approved.
- **The report.** `trade_plan_check` (mode `enforced`) replaces `trade_plan_log`. `validated_intents` and `approved_intent_count` hold
  what may be sent, `refused_intent_count` the rest. The session report names each refused order and why.
- **Unchanged.** Faults of the payload itself (schema, day, identity, limits, duplicates) still stop the whole session, and so does a bad
  plan of an `agent_suggestion` intent, which is not the live flow. The approved amount is still not compared with the plan's
  suggestion, as in section 44.
- **In the learning ledger** a refused order reads as approved and not entered, without an opening. P2-C leaves such records out.

**Release freeze.** `thymios_order_intent.py` is in `release_manifest.json`; inside P2 this is a stricter limit. The Jarvis reminder
`thymios_koulis_after_p1` closes with the merge of `claude/thymios-trade-plan-enforced`.

**Installing:** Saturday 2027-01-02 («Ναι, το Σάββατο»), only if the rehearsal of the afternoon session and the full suite on the final
version are clean; otherwise it stays out and the log goes on.

**To go back:** revert the commit.

Tests: `tests/test_thymios_order_intent.py`, `tests/test_risk_gate.py`, `tests/test_paper_session_report.py`.

## 62. A category the owner already rejected does not ask again (owner 2027-01-02, «Διόρθωσε την αιτία»)

**What is wrong.** Nasdaq's directory lists CAPS as a retailer on some days and as a drug maker on others. The owner had turned down
both, but an approval was carried only while the directory said what it said on the day of the answer. Each flip dropped the
answer and asked again: seven answers in December.

**Now** (`classification_governance._owner_rejected_base`). When the directory returns to a category that the owner turned down for
this company, the owner's last answer is carried. The owner is still asked when the category is a new one, when the owner once
confirmed it, when the instrument type changed, or when the approval came from the sources and not from the owner.

**Replayed in memory** on every past night, for the companies answered more than once: CAPS would have kept its answer on 16
nights, and no other company differs. On a next night where CAPS flips back to drugs, the old code drops the answer and the new one
keeps it.

Classification only: no score rule, limit or order file changes, and no file of `release_manifest.json`.
Tests: `tests/test_classification_governance.py`. **To go back:** revert the commit.
