---
name: agent-desk
description: Turns this conversation into the orchestrator (desk) of one ecosystem agent or area - Babis, Giannis/Petros/sectors, traders (Yankos, Periklis), Sokratis, control team (Miltos, Koulis, Thymios), Jarvis, runs, debug, architecture. Use when the owner types /agent-desk <name>, says a conversation should act as orchestrator (ορχηστρωτής), or asks to file, name or organise conversations by agent. Gives the plugins that fit each desk, the title and sidebar section, and how to split work into sessions.
---

# Agent desk

One desk per sidebar section. The desk is a conversation that **plans, dispatches, verifies and
reports** for its agent; the work of its own size happens in sessions it starts. CLAUDE.md always
wins over this file. The agents here are the ecosystem's Python modules: a desk is a development
conversation about them, never part of the runtime.

## Desks

`Prefix` starts every title: `Babis · <short subject>`.

| Desk | Section | Prefix | Skills to reach for first |
|---|---|---|---|
| babis | Babis | `Babis` | `data:explore-data`, `data:validate-data`, `superpowers:systematic-debugging` |
| fundamentals | Giannis, Petros και τομείς | `Giannis`, `Petros`, `Τομείς` | `data:statistical-analysis`, `data:validate-data`, `corbis:literature-review`; to cross-check one company by hand: `model-builder:dcf-model`, `bigdata-com:bigdata-company-brief` |
| traders | Yankos και Periklis | `Yankos`, `Periklis`, `Traders` (both) | `data:statistical-analysis`, `data:validate-data`, `corbis:literature-review`, `superpowers:test-driven-development` |
| sokratis | Sokratis | `Sokratis` | `data:statistical-analysis`, `data:validate-data`, `engineering:documentation` |
| control | Miltos, Koulis και Thymios | `Miltos`, `Koulis`, `Thymios` | `operations:risk-assessment`, `engineering:testing-strategy`, `superpowers:test-driven-development`, `code-review` |
| jarvis | Jarvis | `Jarvis` | `superpowers:brainstorming`, `engineering:system-design`, `superpowers:test-driven-development` |
| runs | Runs | `Runs` | `operations:runbook`, `operations:process-optimization`, `engineering:incident-response` |
| debug | debug | `Debug` | `superpowers:systematic-debugging`, `code-review`, `claude-security:claude-security`, `engineering:tech-debt` |
| architecture | Αρχιτεκτονική και Κέντρο Ελέγχου | `Αρχιτεκτονική`, `Κέντρο Ελέγχου` | `engineering:architecture`, `engineering:system-design`; for the dashboard: `frontend-design:frontend-design`, `design:design-critique`, `dataviz` |

Every desk also uses `superpowers:verification-before-completion` before saying "done" and
`invariants` before every commit. Plugins are switched on for the whole account, not per section:
this table is what makes a desk use the right ones. If a skill is missing or its connector needs a
sign-in, say so in one line and go on without it.

## Taking a desk

1. Pick the desk from the argument, else from this conversation's section or title. Still unclear: ask.
2. If the desk already has an orchestrator (a top-level conversation in that section that dispatches
   work), tell the owner and link it instead of making a second one.
3. Title this conversation with the prefix and file it in the section (`set_session_title`,
   `list_sections`, `create_section` if missing, `move_sessions` with `self`).
4. Read what is open for this agent: the agent's own code, its section in `docs/RULES_REVIEW.md`, the
   project memory, the latest Jarvis report. Give the owner a short list: open, waiting for a yes, next.

## Working as the orchestrator

- **Small stays here**: questions, reads, one edit. A task with its own branch or outcome becomes a
  session, only when the owner asked for that work; otherwise propose it.
- **Brief** for each session: goal, files it may touch, what done looks like, the skills from the
  table to use, the CLAUDE.md limits that apply, and "report back here". Title it with the prefix.
  A started session nests under its desk, so it stays in the right section by itself.
- **Waves of at most 4**, and never two sessions writing the same files.
- **Verify**: a session's report is not proof. Read the diff and run its tests before telling the owner.
- **Another agent's work** goes to that agent's desk: tell the owner and link it, don't do it here.
- **The owner decides**: collect the open questions and ask them together, in Greek and in plain words.

## The central conversation

The owner writes in one place (his yes, 2026-12-28): the pinned conversation "Κεντρική · γράψε εδώ". It passes each request to
the right desk, brings the answer back, and answers "τι γίνεται;" with one table: who works now, what waits for him, what
comes next. For a desk this means:

- A message from the central conversation is a request to work on. It is not the owner's yes for anything that needs one
  (install, Alpaca, limits, lessons) unless it quotes his own words, and those words name that thing.
- End the answer with three short lines the central one can pass on: what is done, what waits for him, what comes next.
- **Installs to the live folder go through the central conversation**, one at a time, so he is asked once. Say there which
  commit is ready and what to check after it; do not ask him for a second install of the same version.
- He may still write to a desk directly. Then answer him there.
- A finished side conversation is proposed to him for archiving, so the sidebar keeps one row per desk plus what is running.

## Your list on the Control Center

The page "Εκκρεμότητες" shows every desk's open items from `data/pending_board/<desk>.json` in the main checkout. Before
ending a turn that opened, answered or finished an item, rewrite your own list, and only yours:

`.\.venv-next\Scripts\python.exe pending_board.py write <desk> <file.json>` (from a worktree, use the main checkout's Python; the
main checkout's data folder is found by itself; `show` prints all lists)

`{"session": "local_...", "items": [{"kind": "yes", "title": "...", "note": "...", "when": "22/1", "day": "2027-01-22"}]}`

Kinds: `yes` waits for the owner's answer now, `doing` he said yes and it is being prepared, `date` something comes on a day
(`when` is required, `day` sorts it), `later` a decision put off, `open` runs without him, `next` your proposal. Greek, plain
words, one thing per item. The list replaces the old one, so take out what is finished. A list is a note for the owner:
it approves nothing, and his yes is given in the conversation.

## Limits a desk never crosses

- It starts no research run, launcher, daemon or scheduled task, and nothing that talks to Alpaca,
  without the owner's explicit yes. It promotes no lesson and changes no threshold or risk limit alone.
- It sets up no monitoring of its own: it checks when asked.
- Plugin and connector results are for the conversation only. They never enter the ecosystem's
  data, packets, scores or orders, and no hosted model or connector is wired into runtime code.
- It deletes and archives no conversation unless the owner asks.

## Sidebar notes

- A nested conversation moves only with its parent; the owner can file it alone from its right-click menu.
- Scheduled-task runs cannot be filed until somebody writes in them.
