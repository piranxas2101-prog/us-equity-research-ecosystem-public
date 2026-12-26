# Reading companies' results when they come out, and explaining them (design, 2026-12-23)

Status: **waiting for the owner's approval.** No product code is written before it.

## Intent

Owner, 2026-12-23: whether the agents read financial results when they come out matters more to him than the
classification work. After the investigation he chose way B ("I want you to do B"), asked **who will read the results
to give explanations**, and asked for a file that tells Jarvis to do his part, while the code is written by Claude.

What was measured (full report: shared notes, `results_reading_2026-12-23.md`):

- 928 of 2,474 results 8-Ks (2026-10-13 .. 12-18) are marked read; 182 of the 881 that could be compared with the
  later 10-Q/10-K hold a wrong figure. In a random 30 of the 495 "read" 6-Ks, 9 are wrong.
- Main cause: two bugs in `press_release_reader.anchors_from`, not the layout of the releases.
- Reading is never less than 2 calendar days late, because the SEC's daily index is published after the nightly asks.
- No trader and no score reads the figures. Nobody checks before the open whether a held company has reported.

## Goals

- The figures we show are right, or they are marked unknown.
- Before every open the owner sees which held or proposed companies reported, what they said and what it means, in
  plain Greek.
- Ready before the annual results of mid-January: a 10-K can follow its release by weeks, so the release is then the
  only source.

## Non-goals

- No decision reads any of this: no score, limit, candidate, order or exit. Way C (connecting it to decisions) needs
  its own pre-registered test and the owner's yes, after P2 ends (2027-01-22).
- No "beat" or "miss": we have no analysts' estimates. The comparison is always with the same quarter a year earlier.

## Anti-goals (failure even if it "works")

- A guessed column shown as a fact.
- A model's words shown as the company's words, or a model's number shown at all.
- A quiet gap: a company that was not asked, or not read, must be listed as such.

## Approaches

**What to build.** A: fix the reader only. B: A plus a reading before the open for held and proposed companies, in
shadow. C: B plus decisions. The owner picked **B**.

**Who explains** (proposed, for the owner's approval):

1. **Giannis explains, Jarvis presents (proposed).** Giannis already owns the company's fundamentals. His reading is
   made of fixed rules on verified figures, so the same results always give the same explanation, at once and without
   Ollama. Jarvis puts it in front of the owner and answers questions about it.
2. The local model writes the explanation. More natural text, but a 3b-7b model can invent a reason or a number, takes
   minutes on this computer, and may not start Ollama before the open. Kept only for one narrow job: pointing at the
   company's own sentences (part 4).
3. Sokratis explains. He teaches traders, which would tie the reading to trading decisions.

**Who writes the code.** Claude. The coder pilot has 1 clean attempt in 5, may not add network code and gets one small
task a morning. It can take small tests afterwards.

## Design

### 1. The reader, corrected (`press_release_reader.py`)

- **Previous quarter.** The "last quarter" guard holds the quarters between the prior-year quarter and the new one,
  found by their period end, never by "older than 20 days". The new quarter can no longer be taken for it.
- **Quarter or half.** Chosen for each figure separately, not from revenue for all.
- **Facts as of the release.** EPS facts are filtered by filing date like the others.
- **Column.** A figure is accepted only when its column is proven: the new quarter directly beside the prior-year one,
  or every cell between them is a known earlier quarter (two of three in a row of five). Otherwise unknown.
- **Exhibit.** EX-99.1 first, then EX-99, EX-99.01, EX-99.A, EX-99.I and similar; at most two are opened.
- **6-K without an SEC anchor.** Read only when the header proves both columns: the same period, one year apart. A
  header with two quarters of the same year, a dash in place of a figure, or a negative revenue gives unknown.
- **Confirmation.** When the 10-Q or 10-K is in the store, the figure is compared with it: `confirmed` or `differs`.
  A figure that differs is not used in tags.
- **Old readings.** Read again once, newest first, within the nightly's page limit (about 3,100 pages). Each row
  records its reader version; the earlier reading is kept beside it.

Trial on the stored rows, throwaway code: right 699 -> 781, wrong 182 -> 18, unknown 0 -> 82 (of 881). On 60 random
failures: 34 read, 74 of 75 figures right. The real tests must repeat this on saved exhibits.

### 2. The reading before the open (`results_today.py`, new)

- **Who:** positions in `data/paper_positions.json` and today's candidates of Yankos and Periklis. 198 companies on
  2026-12-23, about 450 on a full day.
- **When:** (a) inside Jarvis's pass after the nightly, for what came out the evening before; (b) at 08:40 New York
  (15:40 Athens in most weeks), for what came out that morning. It stops at 08:55, so it never meets the 09:00
  pre-open check.
- **How:** one request per company to the SEC's submissions list, which carries the filing's items and time. Only a
  new 8-K item 2.02 or a new 6-K is opened, through the corrected reader. All requests use the shared SEC limiter.
- **Output:** `data/results_today.sqlite3` and `output/results_today_latest.json` / `.md`. Every company asked has a
  state: no news, read, reported but not readable, or not asked (with the reason).

### 3. Giannis's explanation (`results_explainer.py`, new; rules only, no model)

For each company that reported, up to six short Greek sentences:

1. Revenue against the same quarter a year earlier.
2. Whether growth is faster or slower than in the previous quarter (the 5-point step of `periodic_results`).
3. Profit or loss, and whether it turned.
4. Net margin against a year earlier (the 2-point step of `periodic_results`).
5. A warning when profit and revenue move far apart: a one-off item is possible, look at the release.
6. What stayed unknown, and the link to the release.

Beside them, for a held company, the position (agent, side, since when) and one label: with us, against us, mixed or
unknown. The label is a description, never a signal. Giannis's score does not change.

Example, with ACN's figures of 2026-12-17:

> **ACN** · ανακοίνωσε 17/12
> Έσοδα 19,4 δισ., +3,7% από πέρυσι. Κέρδη 2,44 δισ., +10,3%. Κέρδη ανά μετοχή 4,06 από 3,54.
> Το καθαρό περιθώριο ανέβηκε από 11,8% σε 12,5%, αλλαγή μικρότερη από 2 μονάδες: σταθερό.

### 4. The company's own reason (local model, morning only)

After the morning debate, only if Ollama is already running, and before the coder pilot. The release's sentences are
numbered and the model returns up to three numbers for "why results changed". The sentences shown are the release's
own words in English, as `filing_llm_extractor.py` does. No numbers returned means "no reason found". What comes out
at noon gets its quotes the next morning. No new permission to start Ollama is needed.

### 5. Jarvis

- A section "Αποτελέσματα" in his report and on his Control Center page: held companies first, then candidates, then
  what could not be read.
- A topic in `jarvis_knowledge.json`, so his chat answers "τι είπε η ACN;" from the stored explanation.
- His duty, in Greek, is `docs/JARVIS_RESULTS_DUTY.md`.

### 6. The Windows task

One task, Monday to Friday, registered by the owner with a command he is given. It starts at 15:00 Athens and waits for
08:40 New York, like the afternoon session, so clock changes do not move it. On a day without a New York session both
readings do nothing. The morning reading has its own limit of five minutes inside Jarvis's ten-minute pass; companies
not reached are listed as not asked and are taken first at 08:40.

## Effect on the measurement period P2

- None of the changed or new files is in `release_manifest.json`.
- One indirect path was measured: `results_calendar.py` (listed) reads announcement dates from the results journal.
  With every known announcement added, 2 of 5,145 companies (CTAS, CSPI) get another expected date and **no** held
  position changes its step-aside (2026-12-23). The installation repeats this check; if a position would change, it
  stops and the owner is asked.
- The same path from the installation on (code review, 2026-12-23): the calendar learns of a results 8-K also from
  `sec_results_releases.py`, but of a 6-K only from the figures this reader finds in it. For the 430 companies with a read
  6-K, recomputed for every session of 2026-12-28..2027-01-22 with all those events missing and with a new one each day,
  at most 32 would get another answer from the results gate of the four `STEP_ASIDE` strategies; three of them are held
  as `support_bounce_swing` longs (MFC, PAAS, SII). Stored events stay, so only a new 6-K can matter. Reader 2 changes
  which 6-Ks count as results: allowed inside P2 as a bug fix, not because no order can feel it.
- The 63 shadow lessons built on these figures are recomputed by the journal's nightly tests. Their status does not
  change without the owner.
- A second path is closed today and could open later: Sokratis's daily proposals may use the `pr_*` tags, and the
  traders are meant to follow a proven proposal one day (`trader_advice.py`). Checked 2026-12-23: that wiring is not
  built, the traders' code does not read it, and 0 proposals are accepted. Past ledger records keep the tags they were
  written with, some of them wrong, so a proposal on a `pr_*` tag must be judged only on sessions after the corrected
  reader is installed. This is a condition for that wiring, whenever it is built.

## Measured from the first day

Every reading is compared with the 10-Q or 10-K when it arrives. Bar, set before the first result: at least 95% of the
compared figures right, judged on the first 200. Below that, the section says so and the explanations stop until it is
fixed. Coverage and the time from filing to reading are reported beside it.

## Order of work

1. The corrected reader with tests on saved exhibits, then the code review session, then installation on a Saturday
   (2026-12-26 if the review is done and the session that coordinates that day's installations has room, else
   2027-01-02).
2. `results_today.py` and the explanation, then Jarvis's section. Target: installed by Saturday 2027-01-09.
3. The company's own reason (part 4).
4. Small tests for the coder pilot, as listed in the duty file.

After 2027-01-22: the owner sees what was collected and decides whether way C is worth a test.

## Left to the builder

Exact wording of the sentences, table names, how old readings are spread over the nights, and which saved exhibits
become test fixtures (figures only, no long company text, since the repository has a public mirror).

## Open limits

- Fourth-quarter EPS of the year before is not in the SEC's data as a quarter: it stays unknown.
- Releases made of page images (7 of 60) stay unread. They are listed with a link.
- The trial re-read stored rows, not whole pages, for the 881; page-level accuracy may differ.
