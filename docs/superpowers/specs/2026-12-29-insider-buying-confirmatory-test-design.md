# Insider buying, confirmatory test: the rules, written before any result

Owner 2026-12-29: «προχώρα με το τεστ για τις αγορές των στελεχών». Follows `docs/RULES_REVIEW.md` section 11 (Form 4 insiders). This file fixes
the rules. The factor stays in shadow: no score, no gate, no lesson, no order.

## What had been seen when this was written

The 61 month-starts 2021-11..2026-11 are spent, with closes to 2026-12-01 (cut off in code). No close after 2026-12-01 was read for this file.
It was known that the live shadow label had pointed the wrong way since November on a small sample; that is part of why the first month is 2027-01.

Measured again with the day's own company size (corrected 2026-12-08; section 11 is from before) and one share class per company: companies
with an opportunistic insider buyer in the last 90 days minus the others, 60 sessions, points:

| companies | mean gap | t (3-month blocks) | median gap | months positive |
|---|---|---|---|---|
| all | +3.03 | 4.3 | +2.46 | 76% |
| **micro caps, under $300M** | **+5.63** | 4.4 | +6.90 | 81% |
| $300M and above | +0.70 | 1.3 | +0.69 | 58% |

**Section 11 said the edge "holds in large caps every year". With the right sizes it does not.** What is left to confirm is in the micro caps.
The spent months hold only companies that still have a ticker today, which may flatter or hurt micro caps; the test does not have this fault.

## Question 1, tested: micro caps an opportunistic insider bought do better afterwards

### Definitions (fixed)

- **Months:** the first NYSE session of each month, 2027-01 to 2028-12: 24 months. The last matures around the start of March 2029.
- **Companies:** as listed on the month-start, with the CIK of that time: the frozen monthly lists of the FINRA test (`finra_confirm_test.freeze_members`,
  the same files), which this test goes on writing after 2028-05. One share class per company: the shortest symbol, then the first alphabetically.
- **Micro cap:** the day's own market cap below $300M (`fundamental_lab.day_splits`). Unknown size: left out, counted.
- **Opportunistic buyer:** `insider_opp_buyers_90d` of `insider_transactions.factors` is 1 or more, from Form 4s filed **by the day before** the
  month-start (many are filed after the close). An insider with trades in each of the three calendar years before, and no month common to all three.
- **Groups:** bought = micro caps with such a buyer; rest = the other micro caps. Factor unknown: left out, counted.
- **Outcome:** close to close 60 NYSE sessions later, clipped to the day's 1st-99th percentile, minus the day's median of all companies. A stock that
  stopped trading takes its last stored close.
- **Monthly result:** mean outcome of the bought group minus mean outcome of the rest.

### Verdict (judged once, after the 24th month matures)

8 consecutive blocks of 3 months. One-sided t-test on the block means (7 degrees of freedom, critical value 1.895).

**`passed`** needs all of:
1. mean monthly result >= +3.0 points (the FINRA test's limit: below it, trading costs in micro caps leave nothing);
2. t >= 1.895;
3. the same comparison with medians, averaged over the months, is positive;
4. the first 12 and the last 12 months are each positive on average.

**`insufficient`**, decided before the result is looked at: a missing month; a month with fewer than 20 companies in the bought group (spent months: at
least 27); the factor known for less than 95% of a month's micro caps; more than 5% of the bought group without any outcome; no company that stopped trading.

**`failed`**: everything else. No second look, no extension, no other cut in its place.

### What the rule can and cannot see

Resampling the spent months in 6-month blocks (20,000 draws):

| true effect at 60 sessions | 18 months | 24 months (chosen) |
|---|---|---|
| none | 2.3% | 2.2% |
| half of what was seen (+2.8) | 19% | 25% |
| what was seen (+5.6) | 68% | 82% |

A real effect of half the size would usually be missed: "failed" would not prove that there is none, only that it is not there in a usable size.

### Reported next to the verdict, never deciding it

The gap at 20 sessions; all companies; $300M and above; micro caps priced at $1 or more; micro caps that fell in the last 20 sessions; any insider buyer
instead of opportunistic ones; without the stocks that stopped trading; how many of the traders' candidates were in the bought group.

**A pass may have little use.** On 2026-12-29 Giannis's list of 1,233 had about 100 known micro caps, 2 of them with such a buyer. Of the traders' 366 and 431
matched candidates of October and November 16 and 23 were micro caps, none with one.

### After the verdict

A pass allows the owner to be asked for a use (for example Babis bringing such companies in front of Giannis). A fail closes the question. Nothing follows by itself.

## Question 2, not tested: $300M and above

The seen effect is +0.70 (t 1.3). At its full seen size even 48 months would confirm it about one time in eight. No test is registered; it stays "not established" and nothing
may be built on it. The live label `giannis_insider_opp_buy` is almost entirely this group: its readings are description, not this test.

## A faster way, only with the owner's yes

Prices of 2017-2021 are unseen as well, and the SEC's insider sets go back to 2006. The one-month Sharadar subscription described in the FINRA rules
($19 on 2026-12-22, with delisted companies) would serve both tests. The rules above would apply unchanged; months and critical value would be written here first.

## Guards against looking early

- Until the last month matures the code prints counts only, never a return. `judge` writes one file, once, with the hashes of these rules and the code.
- `judge` refuses to run unless this very code has reproduced the table above (`calibrate`); if the shared files have changed by 2029, it names the
  calibrated commit, to be run from a copy of it.
- `fundamental_lab.py`, the nightly label and Giannis's weekend review will show the new months mixed in. None of them is this test or may change its rules.
- A bug in the definitions may be fixed only before the verdict, written here with its date and reason.
