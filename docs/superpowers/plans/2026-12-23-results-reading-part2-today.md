# Results reading, parts 2, 3, 5 and 6: the reading before the open - Implementation Plan

> **For agentic workers:** executed natively in the session that wrote it (owner 2026-12-23 «προχώρα στο επόμενο κομμάτι
> όσο τρέχει ο έλεγχος»); then the same review session as part 1.

**Goal:** before every open the owner sees which held or proposed companies reported, what they said and what it means.

**Architecture:** `results_today.py` asks the SEC's submissions list once per company, opens only new results filings
through the reader of part 1 and keeps them in its own database. `results_explainer.py` turns the figures into Greek
sentences with fixed rules. Jarvis runs it in the morning, shows it, and answers from it. A Windows task runs it again
before the open.

**Tech Stack:** Python 3.12, SQLite, unittest, one registration script in PowerShell. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-23-results-reading-design.md`, parts 2, 3, 5, 6. Part 4 (the company's own
reason) stays for its own plan.

## Global Constraints

- Research only: no score, limit, candidate, order or exit reads any of it; no file of `release_manifest.json` changes.
- Unknown stays unknown. Every company asked ends in one state: `no_news`, `read`, `not_readable`, `foreign_report`,
  `not_opened`, `not_asked`; the last three with their reason.
- Its own store `data/results_today.sqlite3`; the results journal is only read (`mode=ro`).
- All SEC requests through the shared limiter. No SEC request in tests or in the rehearsal.
- No LLM. Never "beat" or "miss", never a proposal to buy, sell or close.

## Decisions made here (the spec left them open, or needed a correction)

- **The task starts at 14:30 Athens, not 15:00.** In the weeks when Athens is 6 hours ahead of New York, 08:40 New York is
  14:40 Athens: a 15:00 start would come too late.
- **The morning reading runs before Jarvis's ten minutes start**, with its own five. Inside them it would take the time of
  the checks, which already use about the whole budget.
- **Window:** filings accepted since 08:40 New York of the previous session, or since the company was last fully asked if
  that is earlier (computer off), at most 7 days back.
- **The 95% bar uses the journal's `accuracy()["new"]`:** the nightly reads the same releases with the same reader and
  compares them with the 10-Q, for every company. From 200 compared figures on, below 95% the explanations stop.
- **Amounts of an unanchored 6-K are not shown,** only the growth: its unit is not proven.
- **Label:** signs of revenue (flat within 1%), profit (flat within 1%) and net margin (2-point step). At least two known;
  all one way -> with or against the position; both ways or all flat -> mixed; fewer than two known -> unknown.
- **One-off warning:** revenue and profit move in opposite directions with profit moving 25% or more, or the net margin
  moves 10 points or more.

## Review Focus

- The SEC stops answering half way: the companies not reached are listed with the reason, nothing looks like "no news".
- The computer was off yesterday: a release of the missed day is still found.
- Two tickers of one company (GOOG, GOOGL): one request, both shown.
- A 6-K that is not about results: never called "results that could not be read".
- A task that starts late: it asks nothing after 08:50 and says that the reading did not happen.

## Task 1: Giannis's explanation (`results_explainer.py`, `tests/test_results_explainer.py`)

**Produces:** `previous_growth(raw, filed, figure) -> float | None`; `explain(numbers, previous=None, currency=None) ->
{"sentences": [str], "signs": {...}}`; `view(signs, direction) -> "with" | "against" | "mixed" | "unknown"`.

- [x] Tests: the ACN example word for word; turn to loss and to profit; losses growing and shrinking; growth faster, slower,
  same, unknown; margin steady, better, worse, not said beyond 100%; warning; a figure that `differs` is unknown;
  unanchored 6-K; half-year; label for long and short.
- [x] Implement -> tests pass.

## Task 2: The reading (`results_today.py`, `tests/test_results_today.py`)

**Produces:** `run(root, label, *, fetch, until, clock) -> summary`; `render(summary) -> str`; `latest(root) -> summary | None`;
command line `results_today.py morning | preopen`.

- [x] Tests: the Review Focus, no news, read, not readable, limits of the window, held first, those not reached in the
  morning first, second run opens nothing again, the bar, what the page says, waiting for 08:40 and stopping at 08:50.
- [x] Implement -> tests pass.

## Task 3: Jarvis and the task

**Files:** `jarvis.py`, `jarvis_report.py`, `jarvis_facts.py`, `jarvis_knowledge.json`, `control_center.py`,
`dashboard_assets/control_center/app.js`, `register_results_today_task.ps1`, `docs/JARVIS_RESULTS_DUTY.md` and their tests.

- [x] Section "Αποτελέσματα εταιρειών" in the report, card on the page, problem line below the bar, chat answer from the
  stored explanation without the model.
- [x] Registration script: Monday to Friday 14:30, wakes the computer, runs `results_today.py preopen` without a window.
  Parsed, never run here: the owner runs it.

## Task 4: Rehearsal and checks

- [x] Rehearsal with the real positions, candidates and companyfacts read only, saved pages in place of the SEC, everything
  written under the scratch folder.
- [x] Module and neighbouring tests, ruff, `invariants`, commit. Full suite outside the nightly and the paper session.

## Result (2026-12-23, night)

Tasks 1 to 4 are done; nothing is installed, no SEC page was opened.

- `results_today.py`: the session day is the date in Athens, because a nightly that ends before 07:00 still has the day
  before in New York. The wait for 08:40 is made of short sleeps, so a hibernation does not end it late. A nightly that
  ends after 08:40 New York does not replace the reading before the open.
- Jarvis: the morning reading runs before his pass, outside its ten minutes; the pass itself only reads files. Section
  "Αποτελέσματα εταιρειών" after "Συνεδρία", a problem line below 95% of at least 200 figures, answers by ticker, the card
  on his page. The page's text now shows links, only to `https://www.sec.gov/`.
- `register_results_today_task.ps1`: parsed and its XML loaded, never run.
- Rehearsal with the real 216 held and proposed companies plus 57 whose pages were saved, in the scratch folder: morning 273
  companies in 49 seconds, 28 releases explained, 12 results not read, 20 6-Ks without figures, one ticker unknown to the
  SEC's list; at 15:40 no page was opened a second time.
- The rehearsal also showed that a link through the SEC's viewer (`/ix?doc=`) opens an empty page: 79 filings of the
  journal, 76 of them foreign. The reader now opens the document itself. Those 76 stay unread: the re-reading takes only
  results 8-Ks and 6-Ks that were read.
- Broken variants: 39 of `results_today.py` caught, 0 missed; reader 61 caught, 2 missed (covered by other rules); explainer
  22 caught, 0 missed. The control passes in all three. The "64 caught" of the third review was a wrong count: it was 56.

Fourth review (reader and explainer), corrected:

- F1: a 6-K "Net loss" printed without brackets is a loss; one bracketed and one bare figure: unknown; two tables must
  agree in sign. The seven companies found (BMM, PYPD, SLSR, FURY, XPEV, DRTS, OPHI) now read as losses.
- F2: the pace names growth or fall only when both quarters had it, otherwise "Καλύτερος / Χειρότερος ρυθμός". 0 of 502
  stored releases name a wrong trend (10 before).
- N1 to N3: "three and six months" counts as three, "Ζημιά, όπως και πέρυσι", "Κέρδη, όπως και πέρυσι".
- Measured again: 869 comparable 8-Ks 781 right, 18 wrong, 70 unknown, as before; the saved pages read the same.

Fifth review (`results_today.py`, Jarvis, the chat), corrected:

- B1, the only one that could reach an order: "too many requests" from the SEC at 08:53 blocked every program for 15 minutes,
  so the pre-open check could not read the day's filings and would keep a candidate it should have stopped. Before the open
  such an answer now stops only this reading. The morning reading still tells the others, and ends by 08:40 at the latest.
- B2: a session's page holds what both its readings found; both look back equally far.
- B3: a list of companies that is missing or does not open is named on the page.
- B4: after a failure it waits 5, 15, 30 seconds and goes on; a company is asked up to three times, and until the end when
  nobody has answered yet.
- B5: the morning reading is a process of its own, stopped after seven minutes. Nothing of `.env` enters Jarvis or Ollama.
- B6: a filing whose explanation fails is listed as not read, with its link; the others go on.
- B7: "αποτέλεσμα" alone no longer means a company. Trades, positions, agents, the nightly, the debate and the periods keep
  their own answers; small words count as tickers only when the last reading had that company.
- N1, N2, N4: the page says what was looked for ("8-K 2.02 ή 6-K"), the morning report says when today's reading did not
  happen, the chat says when there is no reading yet. N3: the morning ends by 08:40, so it cannot replace the later one.
- Rehearsal repeated: the same companies and results; with the SEC down for the whole quarter of an hour the 60 findings of
  the morning stay; with the SEC down for four minutes all 272 are still asked.

Sixth review (7477dc2..42fb15c): ready to install, nothing "fix first". Its notes, corrected:

- The reading before the open ends at 08:50, so the SEC has ten quiet minutes before the pre-open check. (A 403
  stopped it like a 429; the seventh review took this back, below.)
- N1: once anybody has answered, a company that fails costs 5 seconds, not 30. N6: failures while nobody answered do not count.
- N2: "Δεν ξαναρωτήθηκε" for a company whose result of the morning is on the page. N3: unreadable lists are looked for first.
- Chat: "έβγαλαν / βγήκαν αποτελέσματα", "τα αποτελέσματα της ACN", "πριν ανοίξει η αγορά", "το δελτίο της ACN" reach the
  companies' results; "πόσα έσοδα είχα" and "τα αποτελέσματα του RSI" do not.
- Left: "Τι ανακοίνωσε η RUN;" gives the nightly's answer; "Έκλεισε καλά το τρίμηνο η ACN;" and "Αποτελέσματα τριμήνου" go to
  the model.

Adjusted earnings (question of 2026-12-23), corrected in the reader:

- A table that says "Non-GAAP" or "Adjusted" only in its title, section or columns and names its row plain "Net income" or
  "Diluted" could pass as the reported figure, when last year's adjusted and reported figures were equal, or in a 6-K
  without SEC figures to compare with. Net income and earnings per share of such a table are now unknown. When the
  reported row stands in the same table, that one is read. Reconciliations and EBITDA tables start from the reported figure
  and are read as before.
- The review of ce307e2 found that the first version lost a right figure (ARQ, earnings per share 0.06: "2025 As Adjusted"
  is last year restated) and that a row "Non-GAAP gross margin | 61%" was taken for column names, which could even let an
  adjusted figure through. Corrected. My first comparison had missed ARQ, because it did not use the SEC's own figures.
- Compared again with the reader before the change, with the SEC's figures where they exist (64 of the 120 saved releases):
  nothing lost or changed, one gained (MGA, net income 383).
- Known to pass still: an adjusted table whose title stands in a table of its own, in two pieces, or above another line.
  It does harm only when the release has no reported table that was read; otherwise the two disagree and both are unknown.

Seventh review (42fb15c..0690a63), corrected:

- C1, fix first: the SEC also answers 403 for one page that is not published yet, so one new filing could stop the reading
  for every company. A 403 is now an ordinary failure; it means a refusal only when three different companies answered so
  with no page between them (companies, not addresses: eighth review).
- After a trouble in the middle, the companies that failed three times are asked once more a minute later, while there is time.
- Chat: trades, a position with its ticker, the measurement period, an experiment and the week keep their own answers;
  "Είχαμε αποτελέσματα εταιρειών σήμερα;" goes to the companies again.

At the installation: `CLAUDE.md` gets the command, the owner runs `register_results_today_task.ps1` himself.
