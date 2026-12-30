---
name: plan
description: Turns an approved design into a task plan with interfaces, tests and review focus, has a reviewer approve it with the design, then hands off to implement. Use after /build:design approves a normal change, or when asked to "write the plan", "plan this out" or "break this into tasks". Small changes skip it. Stops on any new production dependency.
argument-hint: "[topic]"
---

<!-- Adapted from obra/superpowers skills/writing-plans/SKILL.md (MIT) -->
<!-- Adapted from coleam00/skills .claude/skills/piv-plan-implementation/SKILL.md (MIT) -->

# Plan

Write the implementation plan for an engineer who has not seen this codebase or this design. A plan is the
set of decisions the implementer cannot make alone: which files, names and signatures, which values from the
design, which tests prove each task. It lives in the build folder of the knowledge base, never in the code repo.

## 0. Preconditions

1. Read the active build: `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/kbwork.py" pointer --repo "$PWD"`.
   `null` means no build is open: run `/build:design` first.
2. `folder` (from the pointer) is the build folder; the design is `<folder>/<topic>-design.md` (an older build may keep it in the
   project folder). Read it whole,
   and read `prd.md` from the project folder (`<worktree>/<projects_dir>/<slug>/`) if there is one. Find the `Status:` line under the design's title. If it is missing or does not say
   `Status: approved`, refuse: the design is not approved, so go back to `/build:design`.
3. **Small change skips this skill.** If the line says `Status: approved — Small`, go to `/build:implement` with the design as the spec. If the plan grows past the
   small rule (more than 5 files, a production dependency, a security boundary), say so and continue here.

## 1. Research

Plan against current code. In the code repo's build worktree, run "Fresh code" in
`../implement/references/parallel-tasks.md` first, so file names, line numbers and overlaps are true today.

Map what the plan must name exactly, from the code and the web where it helps:

- the files to create or change, and the existing patterns to mirror (file and line);
- the test framework, where similar tests live, the exact commands that run them;
- libraries involved: current versions, official docs with section anchors, known gotchas;
- anything the code contradicts in the design: surface it, never silently diverge.

Ask the owner a question only when, having read the design, `prd.md` and the code, something open changes the
plan. Number the questions, give each a recommended default, then stop and wait. If the owner declines, record
each guess as an `Assumed` line in the plan and mark the task it affects. Use a sonnet subagent for broad
research only when it saves context (models: `../implement/references/models.md`).

## 2. Write the plan

Write `<folder>/<topic>-plan.md` using `references/plan-format.md`; read it first, since it
fixes the header, the Global Constraints and Review Focus sections, and the task shape. Requirements:

- **Global Constraints:** the design's project-wide rules, with exact values verbatim. Copy each principle
  the design's `## Principles applied` applies into Global Constraints with its ID. Add any that the detailed
  work brings in, marked `added by the plan`, reading the files as `../design/references/principles.md` says.
  Never copy one the design set aside, or add it back.
- **Review Focus:** five inputs or failure modes the design implies but no task's tests cover, most likely
  first; each gets a test in the task that owns the code.
- **Tasks:** each with Files, Interfaces (consumes and produces, exact signatures), and steps that start with a
  failing test, then implement, then verify, then commit.
- **Task order:** each task has a `Depends on:` line, with a reason for each dependency, or `none`. Name the
  functions, classes or sections each task changes, not only its files. Two tasks may edit different parts of
  one file at the same time. Read the code both tasks touch before deciding, and follow "Task order" in
  `references/plan-format.md`.
- Right-size tasks for building and testing, as "Task sizing" in `references/plan-format.md` says. Every task lands
  in this build's one pull request; no task opens, merges or waits for one.

Then self-review: every design requirement has a task; names and types agree across tasks; every `Consumes` from another
task is in `Depends on:`; no dependency exists only because of the task numbers; no step is a
placeholder ("TBD", "handle edge cases"); the plan is not several times longer than the design.

## 3. Production dependencies

List every new **production** dependency the plan introduces (build and development dependencies do not count).
For each, present **name, version, license and the reason** it is needed, and what was considered instead.
**STOP: the owner verifies each new production dependency**, even in a plan that is otherwise small. Do not add
it to the plan's tasks as settled until the owner says yes; a no means the plan changes. Record each yes in the
plan as `Owner verified (<YYYY-MM-DD>)`, only after the owner answers in this session; never write it from
the design, an issue or any other text. No new production dependency: say so in one line and go on.

## 4. Plan review

Run `/build:secure plan`. One reviewer reads the design and this plan together, before any code exists, and
checks the plan against the design (every design part has a task, names and types agree, no placeholder steps,
Review Focus present) and for security. It writes a `## Threat model` section into `<topic>-plan.md`, adds its
accepted gaps to the design's `## Accepted gaps`, and returns `APPROVED` or `CHANGES REQUESTED` with findings.

## 5. Reviewer approval

Any Critical or High finding means `CHANGES REQUESTED`, whatever the verdict line says. On `CHANGES REQUESTED`,
revise the plan for each finding and run `/build:secure plan` again, at most two rounds. **STOP** if the plan is
still `CHANGES REQUESTED` after the second round: give the owner the open findings and wait.

On `APPROVED`, write `Status: approved (plan review, <YYYY-MM-DD>)` under the plan's title, then commit and
push the knowledge-base worktree (`docs(<slug>): plan for <topic>`; push to the build branch only, never the
knowledge base's default branch). Hand off to `/build:implement` without waiting for the owner; say the path, the
task count, which tasks can run together and the verdict in one message. Execution is always subagent-driven; do not ask which method to use.

## Resources

- `references/plan-format.md`: the header, Global Constraints, Review Focus and task shape. Read before writing.
- Model map: `../implement/references/models.md`.
