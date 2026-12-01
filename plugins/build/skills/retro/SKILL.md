---
name: retro
description: Writes the retrospective for a finished build when the owner asks for it - plan versus actual, corrections, slow steps, review findings by severity and category, fix rounds and gates fired, sent as a cta.build event. Only on request; no build step runs it and it never asks for a rating. Use when asked to "run the retro", "retrospective" or "how did that build go".
argument-hint: "[topic or build folder]"
---

<!-- Adapted from coleam00/skills .claude/skills/system-execution-report/SKILL.md (MIT) -->

# Retro

Write up a finished build, when the owner asks. No other skill runs this one. It never stops for input:
there is no rating, and no question that the build's files can answer. Facts come from the build's own
files, not memory. Model map: `../implement/references/models.md`.

## 1. Find the build

1. The argument names a build folder, or a topic to match against build folder names.
2. With no argument, use the active build: `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/kbwork.py"
   pointer --repo "$PWD"` gives `folder`.
3. With no active build, take the newest folder under `<kb>/<projects_dir>/<slug>/builds/` that has no
   `retro.md`. `kbwork.py project --repo "$PWD"` gives `kb`, `projects_dir` and `slug`. Say which build you
   picked.

## 2. Gather

Read these from `<folder>` and the project folder:

- `progress.md`, the ledger: tasks, rounds and notes
- `security.json`
- `pr-notes.md`
- `<folder>/<topic>-design.md` and `<folder>/<topic>-plan.md` (an older build may keep them in the project folder)
- the commit log of the branch

For a long build, dispatch one subagent on sonnet (model map: `../implement/references/models.md`) to digest
them with `references/retro-template.md`. Otherwise do it directly.

## 3. Write `retro.md`

Write `<folder>/retro.md` following `references/retro-template.md`. It covers:

- plan vs actual: tasks added, dropped or resized
- corrections the owner made
- slow steps, and why they were slow
- findings by severity and by category
- fix rounds per task
- gates that fired: security gate, validate, dependency stop, scanner stops
- what to change next time

Write facts, with numbers. No blame and no padding.

## 4. Send the event

Write the fixed fields to a scratch JSON file. The keys are listed in `references/retro-template.md`:
`slug`, `topic`, `size`, `tasks`, `fix_rounds`, `findings_critical`, `findings_important`, `findings_minor`
and `gates`. Then run `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/retro_event.py" --file
<retro-fields.json>`.

- Exit 0: the fields were sent as the `cta.build` event.
- Exit 1: the event did not reach the collector at 127.0.0.1:4318. Either it is unreachable, or it answered
  with an HTTP error. An HTTP error prints "collector rejected the event: HTTP <code>"; report that, not
  "down". Say which one in the report and in `retro.md`. This does not block anything. Never retry in a
  loop.
- Exit 2: a field is invalid. Fix the file and run it once more.

## 5. Commit

Never edit or commit in the live knowledge-base checkout, and never push to the default branch.

- **Build branch still open:** if the build's knowledge-base worktree exists and its PR is open, commit and
  push `retro.md` there, as `docs(<slug>): retro for <topic>`.
- **Otherwise:**
  1. Add a knowledge-base worktree with `git -C <kb> worktree add`, on a new branch
     `docs/<slug>-retro-<topic>` cut from the default branch.
  2. Write `retro.md` at the same path there, then commit and push.
  3. Open a PR titled `docs(<slug>): retro for <topic>`.
- **No knowledge-base remote:** commit only, and say so.

## Resources

- `references/retro-template.md`: the sections of `retro.md` and the event field list. Read it before
  writing.
