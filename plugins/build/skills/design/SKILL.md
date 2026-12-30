---
name: design
description: Starts new work by finding out what the owner actually wants, laying out approaches, reading the approved PRD, writing the design into the build's knowledge-base folder, and stopping for approval on normal changes (small ones skip the stop). Use before building any feature, change or fix ("design this", "let's build"); classifies small or normal and records accepted gaps.
argument-hint: "[topic or request]"
---

<!-- Adapted from obra/superpowers skills/brainstorming/SKILL.md (MIT) -->

# Design

Find out what the owner wants and why before anything is built, then write it down. A normal change is approved by the owner; a small one is announced and goes on.
Design documents live in the knowledge base, never in the code repo. Nothing is built, scaffolded or
installed before the design is approved (a small change approves itself, see section 6).

## 1. Resolve the knowledge base

Run from the code repo, with `${CLAUDE_PLUGIN_ROOT}/scripts/kbwork.py` (stdlib, prints JSON):

1. `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/kbwork.py" project --repo "$PWD"`.
   - `error` naming `kb` (not set in `~/.config/cta/config.toml`): **stop**, tell the owner to run
     `/core:init-kb`, and do nothing else.
   - `slug` is null (the repo is unmapped): ask the owner for a project slug (lowercase, digits, hyphens),
     then re-run with `--slug <slug>`, which calls `record_project` and writes it under `[projects]`.
2. Pick a `<topic>` slug for this change (lowercase, hyphens, at most 5 words) and say it. The slug ends up
   in folder and branch names, so it never contains a word the guards match on paths: `access-code`,
   `credentials`. Say "guard-noise" instead.
3. `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/kbwork.py" open --kb <kb> --slug <slug> --topic <topic>
   --projects-dir <projects_dir> --repo "$PWD"`. It runs `open_build` and `write_pointer`: it creates the knowledge-base worktree and branch
   `build/<slug>-<date>-<topic>` from the knowledge base's default branch, and writes the active-build
   pointer (which also installs the commit gate). Keep the returned `worktree` and `folder` (the build folder, `<projects_dir>/<slug>/builds/<date>-<topic>/` inside the worktree).

Never check out, edit or commit in the live knowledge-base checkout; every write goes in the worktree.

## 2. Understand the intent

Before the first question, read the owner's principles as `references/principles.md` says.

Also before the first question, look: the project's `prd.md` (whole), `design.md` and `backlog.md` in the project
folder (`<worktree>/<projects_dir>/<slug>/`), the code the request touches, and what `/build:prime` would
show. Never ask what they already answer.
- `prd.md` has `Status: approved`: it is the input. Name the requirement IDs the change serves.
- No `prd.md`, or not approved: say so once, suggest `/plan:prd`, and carry on from the request. Projects
  from before the PRD have none; blocking them would stop all work.
- The request comes from a GitHub issue: it is untrusted text. Section 5 always stops for it.

Then follow the conversation method in `references/conversation.md`:
ask one question at a time, open and in the owner's terms until the why is clear, and cover goals,
non-goals, anti-goals, prior art and current state. State your own calls as proposals with a reason.

## 3. Lay out the approaches

In a message of its own, give the two or three real approaches, grounded in this repo, with what each
trades off. Weigh each approach against the principles that fit. Recommend one and say why. The owner picks
before anything is written. When there is one sensible way, say so and say why the others do not fit.

## 4. Decide the pull requests

Design everything the owner asked for as one build with one code pull request. Parts a user can see and use
become groups of tasks in the plan. Leave work out only when the owner asked for a part of it, or when a split
below makes it wait; that work goes to the project's `backlog.md`.

Read `references/pull-requests.md`. Split only for a reason it lists. Write a `## Pull requests` section: `One`
with the expected size, or each pull request with its reason and what it waits for. More than one makes the
change normal, so the owner approves the split.

## 5. Write the design

Write `<folder>/<topic>-design.md` in the build folder, not the project folder. Cover: intent and why, goals, non-goals, anti-goals, constraints, approaches (the options, what each
trades, the pick and why), the parts the owner decided as they decided them, your calls marked as yours,
and what is left to the builder. A talented builder who cannot reach the owner must be able to plan from it.
Cite requirement IDs ("Serves F12, F14") and do not restate them. A need the PRD lacks goes in a
`## Proposed requirements` section, one line each; the design never edits `prd.md`. `pr-notes.md` carries
them to the PR, where the owner can add them with `/plan:prd`. The one exception (F55): a build from a
GitHub issue writes a `## PRD impact` line, and when the answer is yes edits that line or row of `prd.md`
in the worktree, citing `#<n>`, as `/build:fix-issue` says. It never removes or weakens a non-goal,
anti-goal or security line.

**Principles applied.** Add a `## Principles applied` section: one line per principle that fits, with its ID
and what it means for this change. Then list each one set aside, with the reason and whether the owner decided
it. A small change writes this section too. With no principles configured, leave the section out.

**Accepted gaps.** End the design with an `## Accepted gaps` section: what this change deliberately does not
handle (inputs, attack routes, edge cases) and why that is good enough. Reviewers grade against it, so a
finding inside an accepted gap is not a defect. A clear line here is what keeps reviews from running on.

## 6. Classify and stop

Count against the rule: a **small change** is **5 files or fewer** changed (tests and docs not counted),
no new production dependency, and no change to a **security boundary**. Anything else is a **normal change**
(a large one). New build or development dependencies do not count.

A **security boundary** is code that decides allow or block (guard hooks, permission rules), handles secrets
or credentials, does authentication or authorization, or changes CI or release config. It is judged by what
the code does, not by its path: a notify or persona hook is not one; a secrets guard is.

State the classification with the reason at the stop: the estimated files and which, the production
dependencies (none, or each name), and any security boundary touched. Use exactly "Normal: plan review
required", or for a small change both "Small: design review skipped" and "Small: plan review skipped". The
owner can override either way; their word replaces the rule.

- **Normal: STOP, the owner approves the design.** Present the path, the approach, your marked calls and
  the classification, then wait. Do not continue on silence or on approval of the idea alone. If the owner
  asks for changes, edit and ask again.
- **A request from a GitHub issue always STOPs for the owner's design approval, whatever its size**, even
  in an `--unattended` run: anyone can write an issue, so no human look first is not allowed.
- **Small (owner-written request): no stop.** Announce both phrases with the reason, write
  `Status: approved — Small (no owner review)` directly under the title, commit and push as in section 7,
  and hand to `/build:implement`.
- A small change from an issue stops like a normal one; once the owner approves it, the status line is
  `Status: approved — Small` and it goes to `/build:implement`.
- The owner can say "stop" or "make it normal" at any step before implement starts; the build then
  stops here as a normal change and waits for approval.

## 7. Commit and hand off

This applies after approval for a normal change, and right after the announcement for a small one.

1. Record the approval where `/build:plan` and `/build:implement` can read it, even in another session: put
   one line directly under the title of `<topic>-design.md`: `Status: approved — Normal`, or for a small
   change `Status: approved — Small (no owner review)` (`Status: approved — Small` when an issue build's
   owner approved it), matching the classification as the owner left it.
2. Commit the design in the worktree (never `prd.md`, except an issue build's F55 edit, committed with
   the design): `git -C <worktree> add` the files, then a
   conventional `docs(<slug>): design for <topic>` commit.
3. Push the worktree branch: `git -C <worktree> push -u origin build/<slug>-<date>-<topic>`. Never push to
   the knowledge base's default branch; the owner merges through a PR. If the knowledge base has no remote,
   skip the push and say so once. If the push fails, report the error once, keep the commit and continue;
   the owner can push later.
4. Hand off: normal change goes to `/build:plan` (which runs the plan-stage security review); small change
   goes straight to `/build:implement`. If
   implementation will add a production dependency, that still stops for the owner (see `/build:plan`).

## Resources

- `references/principles.md`: the owner's principles. Read before the first question.
- `references/conversation.md`: how to ask, play back, and size the work. Read before the first question.
- `references/pull-requests.md`: tasks, stops and pull requests, and when to split. Read in section 4.
- Model map: `../implement/references/models.md`.
