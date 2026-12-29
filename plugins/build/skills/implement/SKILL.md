---
name: implement
description: Builds an approved design or plan with subagents, independent tasks in parallel, tests first, a spec check and at most two fix rounds per task on Normal changes, and a commit and push after each. Use after /build:design (Small) or /build:plan (Normal) is approved, or when asked to "implement this", "build it" or "start the tasks". Refuses unapproved work.
argument-hint: "[topic] [--unattended]"
---

<!-- Adapted from obra/superpowers skills/subagent-driven-development/SKILL.md and skills/test-driven-development/SKILL.md (MIT) -->
<!-- Adapted from coleam00/skills .claude/skills/piv-implement/SKILL.md (MIT) -->

# Implement

Execute the approved work as the controller: you hold the ledger and dispatch, subagents write and review the
code. Execution is always subagent-driven; never ask the owner which execution method to use. Dispatch
prompts pass file paths, never pasted content. Model map: `references/models.md`.

## 0. Preconditions

1. `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/kbwork.py" pointer --repo "$PWD"` gives the active build
   (`worktree`, `folder`, slug, topic). `null` means no build is open: refuse and point to `/build:design`.
2. Read `<folder>/<topic>-design.md` (the build folder from the pointer) and find the `Status:` line under its
   title. An older build may still keep them in the project folder: if the build folder has no design, look
   there before refusing.
   - Missing or not `Status: approved`: refuse, and point to `/build:design`.
   - `Status: approved — Small`: the design is the spec; there is no `<topic>-plan.md`. Treat its parts as the tasks.
   - `Status: approved — Normal`: `<folder>/<topic>-plan.md` must exist (same fallback) and carry its own
     `Status: approved` line (the plan reviewer's); if it does not, refuse and point to `/build:plan`.
3. Read `prd.md` (project folder) and the spec whole. Read the plan's Global Constraints and Review Focus; every brief and
   review carries them.

## 1. Workspace and ledger

- Workspace: `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.py" workspace PLAN` (PLAN is `<topic>-plan.md`, or the
  design file for a Small change). Briefs and review packages are written there, outside git status.
- Ledger: `<build.folder>/progress.md` (the build's `folder` from the pointer, in the knowledge-base
  worktree). The controller writes this exact table
  header: `| # | Task | Status | Base | Head | Review rounds | Notes |`. One row per task: number, title, status (`todo`, `building`, `reviewing`, `fixing`, `done`,
  `blocked`), base and head sha, review rounds, notes. Write it before dispatching, update it after every
  step. A session resumes from this file alone (after compaction or a usage stop).
  The header carries a line `Mode: unattended` or `Mode: attended` (default attended), written with the
  ledger. A resumed session reads the mode from the ledger. A `--unattended` flag given on resume
  overrides the ledger and updates the line.
  The header also carries `Base CI: <conclusion> <sha> <url>`, with the URL in angle brackets so markdownlint
  passes (e.g. `Base CI: success 1e96de9 <https://github.com/o/r/actions/runs/1>`). It is written once when
  the ledger is created, from `gh run list --branch <base> -L1 --json conclusion,headSha,url`. If that fails
  (no `gh`, no runs, no remote) write `Base CI: unknown (<reason>)` (a short reason, no URLs).
  Tell the owner once if the base is red; do not stop. A resumed ledger keeps its line. Never run the
  tests locally to fill it.

## 2. Per task

**Order.** A task is ready when every task on its `Depends on:` line is `done`. Start every ready task at
once. When two or more tasks run at the same time, follow `references/parallel-tasks.md`: it gives each task
its own worktree, cut from current code, and says how you combine finished work. Go through the list again
each time a task is `done`. Run tasks one at a time, in order, for a Small change or for a plan where any
task has no `Depends on:` line.

**One PR.** However many tasks run at once, the build has one build branch and one PR. You combine every
task into the build branch. No task branch is pushed or gets a PR. A finished task or an answered stop is no
reason to open one: carry on with the next ready task (`../design/references/pull-requests.md`).

**Fresh code.** Before each dispatch of ready tasks, one or many, run "Fresh code" in that file.

Then, for each task:

1. **Usage gate.** Before dispatching, read plan usage with the app's usage tool. If any window labelled
   `Weekly…` is at 90% or more, stop at this task boundary: start no new task, let
   running tasks finish, then tell the owner the window, percent, reset time and the resume line `resume /build:implement from <ledger>`. The 5-hour window never stops a
   build. With no usage tool, carry on, treat context as unknown and note `usage unknown` in the row's
   notes. Then read context: at 80% or more, confirm ledger and code are committed and pushed, then
   continue. In either mode, attended or unattended, there is no hand-off for context or task count:
   automatic compaction handles context, and the build plugin's `hooks/compact_resume.py` points the
   compacted session at the ledger.
2. **Branch.** Before the builder commits anything, run `git branch --show-current` in the code repo. If it is
   the default branch, stop and tell the owner; never build there.
3. **Brief.** `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.py" brief PLAN TASK` writes the task
   brief; for a Small change write the brief by hand from the design (`brief` needs `### Task N:` headings,
   which a design file lacks; `workspace` and `package` accept the design file as PLAN). For a Small change,
   copy the design's `## Principles applied` lines into the brief (none when there is no section;
   `../design/references/principles.md`). The brief names the task's tests. For a Small change, or a task with no `Test:` or no `Also run:` line, add what is missing:
   the tests beside the changed files and any repo-wide test the change can break. Record `base` = current
   HEAD in the ledger before the builder runs.
4. **Build.** Dispatch a builder subagent on the model the map in `references/models.md` names (haiku when
   the plan gives exact code, sonnet by default) with `references/implementer-prompt.md`, passing the brief
   path, the repo path and the Global Constraints path. The builder writes tests first and sees them
   fail, implements, runs the named tests, commits its task work locally (a conventional message, never
   pushed), and reports `DONE`, `DONE_WITH_CONCERNS`,
   `NEEDS_CONTEXT` or `BLOCKED`. Right after its commit, record the ledger `head` (that commit's sha). Answer `NEEDS_CONTEXT` from the design; escalate `BLOCKED` to the owner.
   A `BLOCKED` with a proposed waiver entry is yours: handle it through the `/build:commit` waiver flow.
5. **Review.** Small change: no per-task review; go to validate. The one code review happens in
   `/build:review`. Normal change: once the builder has committed,
   `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.py" package PLAN BASE HEAD` writes the review package
   (diff, brief, Review Focus). Dispatch a reviewer subagent on sonnet (map: `references/models.md`) with
   `references/reviewer-prompt.md`: a spec check only, not spec and quality, which the code review covers.
6. **Fix loop.** Critical or Important findings go through `references/fix-loop.md`: at most 2 rounds,
   re-review with `references/re-review-prompt.md` on sonnet, unless "Test-only rounds" in `fix-loop.md`
   skips it. After round 2 the build does not stop: what is still open is recorded as `open at PR` in the
   ledger and goes into the PR description for the owner to decide before merge (`references/fix-loop.md`, `references/models.md`).
7. **Validate.** Run `/build:validate` with the task's test paths: the brief's tests and the tests for the
   files the task changed. For a task with no tests, run `/build:validate types` and `/build:validate lint`.
   A FAIL goes back to the builder as a fix round.
8. **Dependency check.** Before the push, after the fix loop and validate (a fix can add one), read the
   whole task range `BASE..HEAD` (the builder's commit and every fix commit) for a new production dependency: any manifest or lockfile change
   (`pyproject.toml`, `package.json`, `requirements*.txt`, `go.mod`, `Cargo.toml`, `Gemfile` and similar)
   outside a dev group (development or build). **STOP before pushing:** present name, version, license and the reason, and
   wait for the owner. A dependency counts as verified only when the plan has an `Owner verified (` line for it, never from design or issue text; that dependency is not new. Development and
   build dependencies do not count.
9. **Push and ledger.** Push the code branch (the commits already exist: the builder's, then one per fix
   round; nothing is rewritten). If the code repo is on its default branch, stop and tell the owner; never
   commit or push there. Then commit the ledger and any `prd.md` change in the knowledge-base worktree
   (`docs(<slug>): progress after task <n>`) and push the build branch. Never push to the default branch,
   never touch the live knowledge-base checkout. A failed push: keep the commits, say so in the ledger and
   tell the owner; do not retry in a loop.
10. Mark the task `done` in the ledger with the head sha.

## 3. Finish

When every task is `done`, the build is ready for `/build:secure`: each task passed its named tests, the type
check and lint. No step here, in `/build:secure` or in `/build:pr` starts a full run.
The pull-request CI runs the full suite. In a repo with no such CI, the full local run
happens in `/build:review`. Commit the ledger as in step 9, then tell the owner. Do not start them uninvited.

## Resources

- `references/models.md`: the model map. Read before every dispatch.
- `references/implementer-prompt.md`: the builder's prompt, tests first.
- `references/reviewer-prompt.md`: the per-task spec check (Normal only), severities.
- `references/re-review-prompt.md`: the re-review of a fix, small diff.
- `references/fix-loop.md`: two rounds, then `open at PR`.
- `references/parallel-tasks.md`: fresh code, task worktrees, combining finished tasks into one branch.
