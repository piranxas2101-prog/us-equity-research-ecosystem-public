# Jarvis writes code, Claude checks it - a pilot in shadow (design, 2026-12-03)

## Intent

Owner's decision (relayed from the Jarvis session, confirmed by him here on 2026-12-03 with "continue the work"):
"yes, let's design it as a pilot in shadow". Jarvis, with a local model through Ollama, writes small code changes by
itself; Claude reviews each one; the owner says yes or no. The pilot measures whether a small local model can do
useful small work in this repository. If it cannot, it stops and nothing has changed.

The owner went to sleep while this was designed and asked that the work go on and then be handed to the code-review
session ("to see the code and build it with whatever changes it wants"). So every choice below that the conversation
with him did not settle is **my call**, marked as such, for that session and for him to correct.

## Goals

- Jarvis attempts one small, pre-written coding task per morning, outside the session hours, in a separate git
  worktree and branch - never in `main` or the live checkout.
- It runs the checks by itself: ruff, compile, the task's tests and the full test suite, the invariants guard, and a
  hard path guard.
- What passes waits for Claude's review; only after that does it reach the Jarvis page as a REVIEW proposal for the
  owner's yes/no. Nothing is merged without all three steps.
- Measure: how many attempts pass the checks, and how many pass Claude's review without fixes.

## Non-goals

- Jarvis does not choose its own tasks in the pilot (tasks are written with Claude and the owner).
- Jarvis never merges, pushes, or touches `main`.
- No hosted model at runtime: Claude only reviews, as the development partner, in a session the owner opens.

## Anti-goals (failure even if it "works")

- Any change reaching Alpaca, Koulis, Thymios, launchers, risk limits, thresholds, promotion gates, `.env`, `data/`,
  `output/` - even inside a branch.
- The pilot starting Ollama or running during the session's preparation or the session.
- The model's output treated as a decision.

## Constraints

- Owner's CPU only (i7-1355U, no GPU): ~28 prompt tokens/s read, ~8 tokens/s written (jarvis_config.json). A 7b model
  writing a 200-line test needs several minutes. Memory is narrow (1.8 of 15.6 GB free with the chat model loaded).
- LLMs only locally through Ollama; nothing new may start Ollama (CLAUDE.md). The pilot therefore runs only when
  Ollama is already running - after the morning debate, which Jarvis starts under its own exception.
- Release freeze (ADR-002): the pilot's code is research/Jarvis code, not in `release_manifest.json`; a pilot task may
  never touch a manifest file (the path guard reads the manifest).
- Open-source only, no GPL code copied in.

## Approaches

1. **Our own small harness on the Ollama HTTP API (chosen, my call).** Jarvis sends the task, the files it may change
   and a template file to the model, which answers with whole new files or SEARCH/REPLACE blocks; the harness applies
   them in a worktree and runs the checks. No new dependency, no download, and every guard lives in code this repo
   tests. The model is the bottleneck, not the tool.
2. **Aider** (Apache-2.0 - license fine) with `ollama_chat/qwen2.5-coder:7b`. Better editing prompts and a repo map,
   but installing it pulls about a hundred packages outside the dependency lock (a download that needs the owner's
   yes) and it can edit any file it is handed, so the same guards would still be ours. Kept as a later engine behind
   the same interface if approach 1 measures poorly for reasons of editing rather than of the model.
3. **OpenHands** (MIT). Needs Docker and much more memory than this machine has free. Ruled out.

## Design

### Tasks - `jarvis_coder_tasks.json` (written with Claude and the owner)

Each task: `id`, `kind` (`test` - a missing test; `text` - a report text fix; `shadow` - a new shadow module after an
existing one), `title` (Greek), `instruction` (English, for the model), `allowed_paths` (the only files it may create
or change), `context_paths` (read-only files shown to the model, e.g. the template), `test_modules` (run first), and
`state` (`open`/`closed`). Seeded with two small tasks (my call): a missing test for a helper, and a small report text
fix. Jarvis takes the oldest open task with fewer than `MAX_ATTEMPTS_PER_TASK` (2) attempts.

### When it runs (my call)

At the end of `jarvis.py after-nightly`, after the morning debate, on weekdays and weekends alike, only if:
- the switch `coder.enabled` in `jarvis_config.json` is on (shipped **off**: the code-review session turns it on
  after its review);
- the Athens clock is before `coder.start_before` (12:30), and everything stops by `coder.stop_at` (14:00), so it never
  meets the debate's 14:30 safety stop or the 15:00 session preparation;
- Ollama already answers on 127.0.0.1 (never started by the pilot) and one of `coder.models` is installed, the first
  found (default `qwen2.5-coder:7b`, then `qwen2.5:7b`, which is installed today - so the pilot can begin before the
  owner pulls the coder model; each attempt records its model);
- the pilot is not stopped by its own measurement (below).
One attempt per morning. Before it, models still loaded are asked to unload (keep_alive 0) to free memory.

### One attempt

1. `git worktree add cache/jarvis_coder/wt-<attempt> -b jarvis-coder/<task>-<attempt>` from the checkout's `HEAD`.
2. One model call, streamed (temperature 0, `num_ctx` 8192, `num_predict` 1500; it must answer `checks_minutes` (25)
   before `stop_at` so the suite has its time). A prompt estimated larger than the window is not sent
   (`context_too_large`). The answer must be file blocks (`FILE: path` + fenced whole content, for new files) or
   SEARCH/REPLACE blocks (for existing ones).
3. Apply only blocks whose path is in `allowed_paths`; a SEARCH text that is not found exactly once fails the attempt
   (`edit_failed`). Nothing is fixed up by guesswork.
4. **Path guard** on `git status`: every changed path must be in `allowed_paths` and none may match the hard
   forbidden list - every `release_manifest.json` file, `alpaca_*`, `koulis_*`, `thymios_*`, `*.ps1`, `*.cmd`,
   `*.bat`, `.env*`, `data/`, `output/`, `cache/`, `logs/`, `models/`, `.github/`, `.claude/`, `CLAUDE.md`,
   `requirements*`, `*.lock`, `scanner_config.json`, `period_experiments.json`, `jarvis_coder*`, `jarvis_tiers.py`,
   `jarvis_checks.py`, `jarvis_decisions.py`, `jarvis_state.py`, `release_guard.py`. Anything else: `forbidden`.
5. Checks in the worktree: `py_compile` and `ruff check` on changed `.py` files, the task's `test_modules`, the full
   suite, and `.claude/skills/invariants/check_invariants.py --base <base>` (STOP = fail, WARN recorded for Claude).
6. Passing: committed on the branch (author "Jarvis (local model)"), never pushed; status `ready_for_review`.
   Otherwise the status says why (`edit_failed`, `forbidden`, `checks_failed`, `no_answer`) and the branch is removed.
   The worktree is always removed; the branch of a ready attempt stays for review.

Everything is stored in `data/jarvis/coder.sqlite3` (attempt, task, model, branch, base and head commits, files,
checks, seconds, status, review).

### Review and the owner's answer

- Claude, in a session, reviews a ready branch and records it:
  `python jarvis_coder.py review <attempt> --verdict pass|fixed|reject --note "..."`
  (`fixed`: Claude had to change it - committed on the same branch; `reject`: the branch is deleted).
- Only a reviewed `pass`/`fixed` attempt becomes a Jarvis proposal (source `coder`, always REVIEW: `coder` is added to
  `jarvis_tiers.NEVER_AUTO`). The owner answers yes/no on the Control Center page as for every proposal. The proposal
  carries no action: Jarvis carries nothing out.
- On a yes, Claude merges with `python jarvis_coder.py merge <attempt>`, which refuses unless the review is
  `pass`/`fixed` and the owner's decision is yes, then merges the branch (`--no-ff`); Claude runs the suite and pushes
  as for every change. On a no, the branch is deleted.

So the order Jarvis → checks → Claude → owner is enforced by code, not by habit.

### Measurement (pre-registered, my call)

Clean = passed every check **and** Claude's review `pass` (no fixes). Judged once, on the first 10 attempts that reached
a final review state (an attempt that failed its checks counts as not clean; skips for no Ollama/model/time do not
count): **at least 3 clean** → the pilot "may take more" - widening it (more task kinds, more attempts a day) is the
owner's call, built with Claude; **fewer than 3** → the pilot stops by itself (`coder` section says so, no more
attempts) and the owner decides whether to try another engine or model. Shown every pass in the Jarvis report: attempts,
check-pass rate, clean rate, per model.

### Shown where

- Jarvis report: a section "Κώδικας από τον Jarvis (πιλότος)" with today's attempt and the running measurement.
- Control Center Jarvis page: the REVIEW proposals, as every proposal (title, branch, files, checks, Claude's note).
- `output/jarvis/coder_latest.md` and `.json`.

## Left to the builder

The prompt wording; the exact SEARCH/REPLACE parser rules; how the full suite is invoked inside the worktree (the
locked runtime from the main checkout); the seed tasks. The code-review session may change any call above.

## What needs the owner

- `ollama pull qwen2.5-coder:7b` (a 4.7 GB download) - until then the pilot uses `qwen2.5:7b`.
- Whether to keep the 3-of-10 bar.
- Whether to try Aider later (a download, his yes).

## Changes after the code review (2026-12-03, code-review session)

The owner asked the code-review session to review the pilot and change what it wanted. Changed:

- **The model call.** The first real attempt (qwen2.5:7b, `num_ctx` 12288, `num_predict` 3000, all of
  `stop_shadow.py`, ~5000 prompt tokens) ran out of its 30 minutes. Now: window 8192 and 1500 written tokens; tasks
  show excerpts (`context_paths`: `file#name` for a function, class, constant or `Class.method`, or `file:first-last`;
  an allowed file is shown whole unless an excerpt of it is listed), so the seed tasks send ~700 and ~1250 tokens;
  the task comes last in the prompt; the call streams and records Ollama's own timings (tokens and tokens/s read and
  written, load time, why it stopped), also when it stops at the deadline. A prompt that would not fit the window is
  never sent: Ollama would drop its start silently. The model must answer 25 minutes before `stop_at` (the suite's
  time).
- **The model's code runs in the checks, so:** a change may not add to a Python file an import or call its version at
  `base` did not have - network, processes, deleting files, `eval`/`exec`, the protected modules, any `.env` string
  (`forbidden`, before anything runs); the checks run with only the system variables (no credentials); after the
  checks the vetted files must be unchanged and no other tracked file changed, and only those files are committed.
  More files are forbidden: the tests of the protected modules, and whatever changes how Python, ruff or the tests
  start (`pyproject.toml`, `ruff.toml`, `setup.cfg`, `conftest.py`, `sitecustomize.py`, `*.pth`, `__init__.py`,
  `.git*`).
- **Review and merge follow the commit.** `review --verdict pass` refuses when the branch moved after the model's
  commit (that is `fixed`); `merge` merges the reviewed commit and refuses when the branch moved after the review -
  the owner said yes to that commit.
- **Measurement.** Judged on the first 10 attempts that count, in the order tried, and only once all ten are final (an
  attempt waiting for review no longer lets a later one take its place). Not judged: `model_failed`,
  `context_too_large`, `task_error` (a task excerpt that does not exist). Every attempt still counts towards its task's
  2 tries, so a broken task or a model that never answers stops by itself.
- **Not changed:** when it runs, the forbidden list's core, the three steps, the 3-of-10 bar.

**Turned on 2026-12-03** by the owner's yes after this review (`coder.enabled` true); first attempt the next
morning after the debate, with `qwen2.5-coder:7b` (installed 2026-12-03 with his yes; Aider installed too, outside
the repository, not wired in: the first measurement uses one engine).
