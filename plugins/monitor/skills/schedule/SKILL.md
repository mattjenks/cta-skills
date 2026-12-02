---
name: schedule
description: Sets up the two daily CTA digest tasks (06:00 and 12:45) as Claude desktop scheduled tasks, and offers to remove the old cta-logistics-scan task. Use to schedule or reschedule the digest ("schedule the digest", "set up the daily digest"); safe to run again, it updates the existing tasks.
---

# Schedule

Create or update two desktop scheduled tasks, `cta-digest-am` and `cta-digest-pm`. Each run builds the digest with
`/monitor:digest` and sends it through `/core:deliver`. The IDs, titles and crons are in
`${CLAUDE_PLUGIN_ROOT}/skills/schedule/references/tasks.md`; use them exactly.

## 1. Check the tools

You need the desktop app's scheduled-tasks tools: `list_scheduled_tasks`, `create_scheduled_task`,
`update_scheduled_task`, `run_scheduled_task` and `delete_scheduled_task` (the `mcp__scheduled-tasks__` tools). If
they are not loaded, look for them in the deferred tool list and load them. If they are not there, say the schedule
needs the Claude desktop app and stop. Do not try another scheduler.

## 2. Read the prompt

Read `${CLAUDE_PLUGIN_ROOT}/skills/schedule/references/digest-prompt.md`. Pass its content as each task's `prompt`
verbatim: do not paraphrase, shorten or add to it. Each run starts fresh, so the file is the whole instruction.

## 3. List, then update or create

Call `list_scheduled_tasks` first. For each row of `tasks.md`:

- The ID is in the list: call `update_scheduled_task` with that `taskId`, the `prompt`, the row's
  `cronExpression` and `enabled: true`.
- It is not in the list: call `create_scheduled_task` with that `taskId`, the `prompt`, a one-line `description`,
  the row's `cronExpression` and the row's `title`.

Never create a second copy of a task. If a create is refused because the ID is taken and suggests another ID, do not
take the suggestion: list again and update the existing task.

## 4. Check the permission mode

Report, for each task, **the permission mode the result names**. The digest should run in default mode. If a result
shows a bypass mode, say so and ask the owner to change it; never keep it quietly.

## 5. The old scan task

If the list holds a task whose ID is `cta-logistics-scan`, say it is replaced by the digest and offer to delete it.
Call `delete_scheduled_task` only on the owner's yes in this turn, and only for that ID. No yes, or no answer:
leave it and say so.

## 6. Tell the owner

One short message: each task ID, its schedule (local time), whether it was created or updated, its permission mode,
and that a run missed while the app is closed happens at next launch.

## 7. Offer one test run

Ask whether to run one digest now to test delivery. Call `run_scheduled_task` with `taskId: cta-digest-am` only
after the owner says yes, and only once. It starts a new session; say so and that the result will be in that
session. If the answer is no, finish.
