# Results reading, part 1: the corrected reader - Implementation Plan

> **For agentic workers:** executed natively in the session that wrote it (owner 2026-12-23 «Ναι, προχώρα»); then a
> review session of its own with `engineering:code-review` and `invariants` (owner 2026-12-23).

**Goal:** `press_release_reader.py` reads the right quarter or says unknown, and repairs what it read wrongly.

**Architecture:** anchors become records (prior-year value, its period end, the quarters known before the release). A
figure is accepted only when its column is proven. Every anchored figure is later compared with the company's own
XBRL. Old rows are read again within the nightly page limit.

**Tech Stack:** Python 3.12, BeautifulSoup/lxml, SQLite, unittest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-23-results-reading-design.md`, part 1. Parts 2-3-5-6 (reading before the open,
Giannis's explanation, Jarvis's section, the Windows task) and part 4 (the company's own reason) get their own plans.

## Global Constraints

- Unknown stays unknown: no figure from a guessed column, no default.
- No file of `release_manifest.json` changes. No score, limit, candidate or order reads the result.
- At most `MAX_FILINGS` (400) SEC pages a night, new filings first, under the shared limiter. No SEC request in tests.
- Stored history is kept: `previous_json` holds the first reading, `recorded_at` stays the time of the first reading.
- An event never leaves the results journal (the calendar reads its date); only its figures and tags are corrected.
- No full test suite while the nightly or the paper session runs.

## Review Focus

- A dash in the current column: the neighbour must not slide into its place -> unknown.
- A release filed the same day as its 10-Q: the new quarter must be read, not rejected -> read and `confirmed`.
- A re-read that finds nothing: the journal event stays with unknown tags, it does not disappear.
- An SEC page that fails in a re-read: the old row stays untouched and is tried again the next night.
- A database made by the old version: the new columns are added, no row is lost.

## Task 1: Anchors and columns

**Files:** `press_release_reader.py`, `tests/test_press_release_reader.py`

**Produces:** `anchors_from(raw, filed) -> dict[str, Anchor]`, where an anchor is
`{"prior": float, "prior_end": "YYYY-MM-DD", "period": "quarter"|"half", "between": [float], "older": [float]}`;
`row_values(row) -> list[float | None]` (a dash is `None`, never dropped);
`anchored(values, anchor, kind, eps) -> (current, scale, prior column, current column) | None`.

- [ ] Tests: 10-Q of the same day; net income on a quarter when revenue is missing; EPS fact filed later is not used; a prior
  quarter older than 480 days gives no anchor; previous-quarter columns, known and unknown; dash; row of quarters.
- [ ] Run: `python -m unittest tests.test_press_release_reader` -> the new tests fail.
- [ ] Implement. `prior_end` lies 360 to 480 days before the filing; facts count only when filed before the release day.
  Column 0 is the new quarter when the prior year is column 1, or when every cell between is a known quarter (two of
  three when the prior year is column 4). Prior year first: only column 0 -> 1. Row of quarters: four columns on with
  at least two of the three between known.
- [ ] Run the module -> passes.

## Task 2: Exhibits and foreign releases

**Produces:** `read_index(html) -> {"items": [...], "exhibits": [url, ...]}` (EX-99.1 first, then unnumbered EX-99 forms,
then the rest; text documents only); `read_unanchored(html)` with proof from the header.

- [ ] Tests: EX-99, EX-99.01, EX-99.A, EX-99.PRESSRELEASE; EX-99.2 opened only when the first gives nothing and only for
  8-Ks; 6-K headers of ERO, SOBO, CAN, BIPC (unknown) and TUYA, SHIP, WB, KSPI (read); dash; negative revenue; Note column.
- [ ] Implement. Proof: the first two period cells name the same period and years one apart; bare years need one single
  month and no row of quarters in the header.
- [ ] Run the module -> passes.

## Task 3: Confirmation, re-reading, journal

**Produces:** `confirm(raw, numbers) -> numbers` with `check` = `confirmed` | `differs` | `pending` per anchored figure;
`confirm_pending(conn, facts_path, load)`; `reread(conn, fetch, limit, anchors) -> int` pages used;
`accuracy(conn) -> {"compared", "right", "right_pct"}`; `press_tags` ignores a figure that `differs`.

- [ ] Tests: confirmed, differs, pending; a differing figure gives no tag; re-reading corrects a row and keeps the first
  reading; a failed page changes nothing; new filings use the page limit first; an old database is upgraded; the journal
  event gets the corrected tags and keeps its measured reaction.
- [ ] Implement, run the module -> passes.

## Result (2026-12-23, after the second review)

| Measured with the code after the review | First reader | Reader 2 |
|---|---|---|
| Stored rows of read 8-Ks, right / wrong / unknown (869 comparable) | 688 / 181 / 0 | 781 / 18 / 70 |
| Random 60 failed 8-Ks, read | 0 | 33 (63 figures, all equal to the 10-Q) |
| Random 30 "read" 6-Ks, wrong by eye | 9 | 0 (21 read, 9 unknown) |
| Random 30 unread 6-Ks, read | 0 | 0 |

- By figure 1,357 of 1,376 compared are right (98.6%); 5 more are printed too coarsely to be judged.
- A stored row has no header, so rows of quarters were scored without the header proof; only the whole pages tested it.
- The sample is the one the reader was corrected on. The fair test is `accuracy()["new"]`: releases read for the first
  time by this version. The bar of the design (95% of the first 200) is judged on those.
- Kept out: wider row labels (1 filing of 60).

## First review (2026-12-23, session "Code review: results reader 2")

Verdict: fix first. All seven high and medium findings were accepted and corrected, each with a test: a full year among the
quarters; the wrong prior-year quarter in late annual and early January releases (81 of a sample of about 110 before, 3
of 106 now); rounded figures marked `differs`; footnotes; 6-K periods in words, note cells, segments; two columns a
year; confirmation and accuracy. Of the low ones: one-year headers and pages that never open are corrected. Not changed,
written in the docstring: the last filing may pass the page limit by two, a re-read opens only the stored document.

Going back to reader 1 needs more than a revert: its INSERT names no columns and the table now has five more.

## Second review (2026-12-23, of 5067829)

Verdict: fix first, two ways for a wrong figure to pass that the first corrections had added. All findings accepted, each
with a test: the same quarter in two columns is unknown (year to date no longer counts as a quarter); a 6-K note column
beside a change in money; "US$" over every column is the unit, not an extra column; a revenue whose rounding hides more
than 2% is unknown, and a coarse net income counts neither as right nor as wrong (`too_coarse`); an empty cell or a
change column in a row of quarters; a named 6-K segment beside an unnamed whole; a mistyped future period. Not changed:
from 115 days after the year end a release that never came is taken for the first quarter's (an annual table then finds
no match and stays unknown).

Correction: the first hand-over said all 35 mutations were caught. That was wrong: a helper file of the measuring folder
made two tests fail always, so every mutation looked caught. The reviewer's 31 of 35 was right. Now an unchanged copy
passes, and 50 of 52 mutations are caught; the two left ("same-day facts counted", "window low") are covered by other rules.

## Third review (2026-12-23, of f8659cb and a83b339)

Verdict: fix first for both. Reader: R1 to R4 corrected (a note such as "18.1"; a change or a second currency between the
two years; a year in the label of the unit row). R5 accepted as it is: an "adjusted" figure beside last year's GAAP one, when
the page has no other. The measurement did not move: the same readings on every saved page and the same count of stored
rows. Explanations: E1 to E15 corrected, each with a test: every figure names its own period, a direction the rounding
hides is not stated, a loss that shrinks is no one-off, "steady" is not said of a margin when profit moved a quarter or more,
an unknown currency is said.

## Task 4: Measure and hand over

- [ ] Score the new code on the saved exhibits (60 failures, 30 foreign) and on the 881 stored rows. It must not be worse
  than the trial: 34 of 60 read, at most 1 of 75 figures different, at most 18 of 881 wrong.
- [ ] `ruff`, `compileall` of the changed files, the invariants guard, the neighbouring test modules; the full suite
  outside the nightly's hours.
- [ ] Commit on this branch, not pushed; review session. Installation only after the review and the owner's word.
