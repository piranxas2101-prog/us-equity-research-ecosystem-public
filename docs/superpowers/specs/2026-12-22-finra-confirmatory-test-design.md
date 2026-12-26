# FINRA confirmatory test: the rules, written before any result

Owner 2026-12-22: «ξεκίνα και τους κανόνες του τεστ για το FINRA». Follows `docs/RULES_REVIEW.md` section 15, which
left two questions and allowed only months the lab has not seen. This file fixes the rules. It builds nothing: no lab,
no lesson, no score, no gate, no order.

**What had been seen when this was written.** The 61 month-starts 2021-11-01..2026-11-02 are spent. The numbers below
come only from them: a light panel built with the lab's own functions (282,312 observations; every start after
2026-11-02 and every close after 2026-12-01 cut off in code). It reproduces section 15 at 60 sessions:

| rank IC (t) | section 15 | this panel |
|---|---|---|
| days to cover +1, all | +0.047 (3.14) | +0.047 (3.13) |
| days to cover +1, large | -0.033 (-2.23) | -0.034 (-2.28) |
| turnover -1, micro | +0.149 (7.61) | +0.148 (7.47) |

No outcome of a month-start from 2026-12-01 on was read.

## Question 1, tested: very heavily traded micro caps lose afterwards

On the spent months the top tenth by turnover did 11.7 points worse over 60 sessions than the other micro caps (57 of
59 months negative, worst month +0.7). The group was chosen after looking, so the true effect is expected
to be smaller; the test is sized for half of it.

FINRA supplies only the volume here. This is a question about **trading volume, not about short interest**: a pass says
nothing about short squeezes or shorted names.

### Definitions (fixed)

- **Months:** the first NYSE session of each month, 2026-12 to 2028-05: 18 months. The first matures on 2027-03-01,
  the last around the end of July 2028.
- **Companies:** the lab's (stored prices, SEC companyfacts, one CIK), as listed on the month-start. Ticker and CIK come
  from the registry snapshot of that time, not from the SEC's current ticker file, which drops delisted names.
- **Micro cap:** the day's own market cap below $300M (`fundamental_lab.day_splits`). Unknown size: left out, counted.
- **Turnover:** average daily volume of the newest FINRA report available that day (`finra_short_interest`: settlement
  + 8 business days, at most 35 days old, not a split report) / shares outstanding filed by that day. Unknown: left
  out, counted.
- **Groups:** top = the tenth with the highest turnover among that day's micro caps with known turnover (rounded down);
  rest = all the others.
- **Outcome:** return from that day's close to the close 60 NYSE sessions later, clipped to the day's 1st-99th
  percentile, minus the day's median of all companies (`add_excess`). A stock that stopped trading takes its last
  stored close.
- **Monthly result:** mean outcome of the top group minus mean outcome of the rest.

### Verdict (judged once, after the 18th month matures)

The months form 6 consecutive blocks of 3. One-sided t-test on the 6 block means (5 degrees of freedom, critical
value 2.015).

**`passed`** needs all of:
1. mean monthly result <= -3.0 points (below that, trading costs in micro caps leave nothing to use);
2. t <= -2.015;
3. the same comparison with medians, averaged over the months, is negative;
4. the first 9 and the last 9 months are each negative on average.

**`insufficient`**, decided before the result is looked at: any month with fewer than 30 companies in the top group or
turnover known for less than 80% of the micro caps, or more than 5% of the top group over all months without any
outcome. A missing month is not replaced.

**`failed`**: everything else. No second look, no extension, no other cut of the data in its place.

### What the rule can and cannot see

Simulated by resampling the spent months in 6-month blocks (20,000 draws):

| true effect at 60 sessions | the rule passes |
|---|---|
| none | 5.6% |
| -3.0 points | 32% |
| -5.9 points (half of what was seen) | 80% |
| -11.7 points (what was seen) | ~100% |

So a real effect near 3 points would usually be missed. Twelve months would be too few: 4 blocks give a critical value
of 2.353. Neighbouring blocks are related (correlation 0.39 on the spent months); the resampling carries that
within its 6-month blocks only, so the 5.6% may be slightly optimistic.

### Reported next to the verdict, never deciding it

- the same at 20 sessions;
- the top group split by the last 20 sessions' price move and by price below $1 (is it volume, or a spike / penny
  stock?);
- the result without the stocks that stopped trading;
- how many of the traders' own candidates in those months were in the top group: if almost none, a pass has no use.

### After the verdict

A pass allows a shadow lesson ("avoid the long") to be proposed. Accepting it, or any use in a score or gate, stays the
owner's decision. A fail closes the question.

## Question 2, not tested: days to cover in large caps

Section 15 left "many days to cover, lower returns" among large caps. **It cannot be answered in useful time, so no
test is registered.** On the spent months the rank IC is 0.034 (t 2.28), but the best fifth beat the worst by only 0.9
points over 60 sessions (t 1.07), nothing of it in the second half. An 80% chance to confirm the full IC needs about 70
months, half of it about 280. The finding stays "not established", and nothing may be built on it.

## The same question 1 on 2018-2021 (only with the owner's yes)

FINRA's history starts 2017-12-29 and the price store on 2021-10-11, so 2018-2021 is unseen too. If daily prices with
volume can be found, the rules above apply unchanged to the 42 month-starts 2018-02..2021-07 (14 blocks, critical value
1.771; halves of 21 months; the last outcome ends before the store's first day). Simulated: 2.3% false passes, 98% at
half the effect.

- Getting the prices is a separate decision (source, size, cost; Alpaca market data needs its own yes).
- The source must include companies that were later delisted. With today's survivors only, the verdict is capped at
  `insufficient`.
- Its verdict stands on its own as "held in 2018-2021". It allows the shadow lesson to be proposed early. It does not
  replace the forward test and does not change its rules, whatever it shows.

### Price sources looked up on 2026-12-22 (nothing bought, no prices downloaded)

| source | covers 2018-2021 | delisted names | cost | after cancelling |
|---|---|---|---|---|
| Sharadar "Prices", 10 years | yes | yes, with delisting reasons and an SEC link holding the CIK | $19 a month, $199 a year | delete the data within 30 days, keep the results; after a paid year the copy may be kept |
| Massive (Polygon) Developer | yes (10-year window) | yes | $79 a month | delete within 30 days, keep the results |
| EODHD EOD All-World | yes | yes; depth for small names not stated | 19.99 euro a month | not stated on the pages read |
| Norgate Platinum | yes | yes, from 1990 | $346.50 for 6 months, no monthly plan | delete |
| Alpaca (account exists) | yes, from 2016 | only a 2022 forum answer says so | free | not checked |
| yfinance (today's store) | not tried | no: verdict capped at `insufficient` | free | - |

Read on the vendors' own pages (sharadar.com/subscribe, /docs/stocks, /docs/tickers, /terms; massive.com/pricing,
/legal/market-data-terms-of-service; eodhd.com/pricing; norgatedata.com/stockmarketpackages.php; docs.alpaca.markets).
The best fit is Sharadar for one month: unadjusted and split-adjusted closes, volume, delisted names and the CIK link
in one place. The other two inputs are free: FINRA still serves the full history of delisted tickers (tried: ATVI, SIVB,
AKER, YTEN), and the SEC's company facts are read by CIK (not tried for delisted companies).

Order, if the owner says yes: the judging code is written and reviewed first, on the spent months; only then does the
owner open the subscription, so that one month is enough.

## Guards against looking early

- The judging code is written and reviewed **before 2027-03-01** (Jarvis reminds from 2027-02-15, check
  `finra_short_interest_s15`). It must first reproduce the table at the top on the spent months.
- Until the last month matures it prints only counts (months matured, companies per group, coverage), never a return.
- `fundamental_lab.py` will show days to cover with the new months mixed in, and the nightly evaluator keeps the label
  `giannis_finra_days_to_cover`. Neither is this test and neither may change its rules.
- A bug found in the definitions may be fixed only before the verdict, written here with its date and reason.

## The judging code (2026-12-22, before any result)

`finra_confirm_test.py` (forward) and `finra_confirm_history.py` (2018-2021). On the spent months it gives +0.046,
-0.034, +0.148 and -11.8 points, against +0.047, -0.034, +0.148 and -11.7 above; `judge` refuses to run unless this very
code has passed `calibrate`. It writes one verdict file per sample, once, with the hashes of these rules and of the code.

**"This very code" is three files** (code review 2026-12-22): `finra_confirm_test.py`, `finra_short_interest.py` and
`fundamental_lab.py`. The micro-cap limit, the splits, the clipping and the report choice live in the last two, which
change often. The calibration also keeps its commit, and when the files have changed by 2028, `judge` names that commit:
it is run from a copy of it, with `--root` on the live folder. A new calibration in 2028 would not be a fair check: the
price store asks for five years only, and a stock that splits gets its whole history again without the older days, so
the spent months lose companies with time. **So `calibrate` runs once in the live folder, soon after the code is on
`main`.** If a bug is fixed later, the old and the new code are compared on the same data.

**One definition was wrong and is corrected here.** The rules say ticker and CIK come from the registry snapshot of the
month-start. The snapshot holds the tickers but no CIK. So `freeze` stores each month's list with its CIKs while the
SEC's file still has them; a name the file has already dropped takes its CIK from the SEC's other ticker file, else from
the registry's older identity list (2026-09-02), and the source is written next to it. **`freeze` has to run
every month**, so Jarvis runs it in every pass (owner 2026-12-22 «Ναι, μόνος του», check `finra_confirm_freeze`; a month
already written is only read, one that cannot be written shows as a failed check in his report): on 2026-12-22, 31 of the priced symbols listed on 2026-12-01 had already left the SEC's file. Without a list for
every month there is no verdict.

How the code reads what the rules leave open:

- the NYSE sessions are SPY's stored days (2018-2021: the days on which at least half of the companies traded);
- "without any outcome" = no close after the month-start day;
- a month without a frozen list stops `judge`, which names it and writes nothing (the file may only have been lost). If
  it cannot be found, the answer is `insufficient`, written here by hand;
- an average daily volume of zero, FINRA's sign for no figure, is unknown turnover (6 of 1,665 micro caps on 2026-12-01);
- when a ticker is used again by another company, FINRA's reports of the first one are not read (7 of 5,399 symbols in
  the last 18 months); its turnover is then unknown and it is left out;
- "stopped trading" also covers a renamed ticker, whose old price file ends: it takes its last close;
- the traders' candidates are all symbols the paper ledger recorded in the month, whatever became of them;
- 2018-2021: exchange-listed common stocks (ADRs included). A company without a CIK or SEC facts is left out and
  counted, living and delisted apart, next to the verdict.

Not checked on real data: the Sharadar reader (tested on made-up files only, since nothing was bought). The first
download must show the form of its SEC link and how it numbers a reused ticker; `check` reports companies without a CIK.

## Step B

FINRA as a second source for the short squeeze gate gets no support from section 15, and this test cannot give it any.
It is not started. Closing it is the owner's decision.
