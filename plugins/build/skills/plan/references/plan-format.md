<!-- Adapted from obra/superpowers skills/writing-plans/SKILL.md (MIT) -->
<!-- Adapted from coleam00/skills .claude/skills/piv-plan-implementation/SKILL.md (MIT) -->

# Plan format

Read before writing `<topic>-plan.md`. The plan argues from the design, so the design travels with it.

## Header (every plan starts with this)

```markdown
# <Feature> Implementation Plan

Status: approved (plan review, <YYYY-MM-DD>)   <!-- added by /build:plan after APPROVED -->

> **For agentic workers:** run with `/build:implement`. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** one sentence.
**Architecture:** two or three sentences on the approach.
**Tech stack:** key technologies and libraries, with versions.
**Spec:** path to the design this implements.

## Global Constraints

The design's project-wide requirements (version floors, dependency limits, naming and copy rules, platform
requirements), one line each, exact values verbatim. Every task includes this section implicitly.

Copy each principle the design's `## Principles applied` applies into Global Constraints with its ID. Add any
that the detailed work brings in, marked `added by the plan`. Never copy one the design set aside.

## Review Focus

Five input classes or failure modes the design implies but no task's tests exercise, most likely to bite a
person using the software first, one line each: the input or condition and the behavior a reasonable person
expects. The design's silence on an input is not permission for it to break. For each line, add the test that
pins it to the task that owns the code. An empty section means you checked and found none.

## Out of scope

What a reasonable reader might assume is included but is not (and what must not change).

## Threat model

Written by `/build:secure plan` after the tasks exist: what an attacker or malformed input can reach, what
the plan defends, and the plan changes folded in. One line points to the design's `## Accepted gaps`, where
the gaps it accepts on purpose live. The final code review grades against both.

---
```

## Task shape

````markdown
### Task N: <component>

**Files:**
- Create: `exact/path.py`
- Modify: `exact/existing.py:123-145` (`load_config()`, new `save_config()`)
- Test: `tests/exact/test_path.py`
- Also run: `tests/test_manifest.py`

**Depends on:** Task 1 (calls `parse_config()`)
**Shares:** `exact/existing.py` with Task 3 (this task: `load_config()`; Task 3: `render()`)

**Interfaces:**
- Consumes: what this task uses from earlier tasks, exact signatures.
- Produces: what later tasks rely on, exact names, parameter and return types. An implementer sees only
  their own task; this block is how they learn the neighbors' names and types.

- [ ] **Step 1: write the failing test** (name and assertions as code, the design's exact values in them)
- [ ] **Step 2: run it, expect FAIL** (`<exact command>`, expected failure text)
- [ ] **Step 3: implement `name(args) -> Return` in `path.py`** (one line of approach when a choice is left)
- [ ] **Step 4: run it, expect PASS**
- [ ] **Step 5: commit** (`feat(<scope>): <summary>`)
````

`Test:` names the task's own tests. `Also run:` names each repo-wide test the task can break (for example a
manifest or budget test). Write `none` when there is none.

Optional per-task lines where they help: `PATTERN:` (file and line to mirror), `GOTCHA:` (a known trap),
`SATISFIES:` (which requirement or acceptance criterion the task advances).

## Task order

`/build:implement` runs tasks at the same time when neither depends on the other. Every task has a
`Depends on:` line: task numbers, each with its reason, or `none`. Task numbers alone set no order.

For each `Modify:` entry, name the functions, classes, components, config keys or document sections the task
changes. Then compare each pair of tasks by those names. Task B depends on task A when any of these is true:

- **Uses its output:** B calls, imports, tests or documents something A creates or changes. Every `Consumes`
  from another task is one of these.
- **Changes the same part:** both edit the same function, class, component, config key or document section.
- **Changes what the other relies on:** A changes a signature, type, schema, shared fixture or default that
  B's code or tests use, even in another file.
- **Changes the whole file:** A renames, moves, splits or reformats a file that B edits.
- **Writes a one-writer file:** both change a lockfile, a generated file or a numbered migration sequence.
- **Shares a test resource:** both tasks' tests need the same port, database, device or account.

Two tasks that edit different functions or components of one file are independent when none of these is true.
So are two tasks that each add an import, a list entry or a test to the same file. Git merges most such edits,
and `/build:implement` resolves the rest. For each file that two independent tasks edit, add a `Shares:`
line to both tasks. It names the other task and the part each one changes.

Decide from the code, not from the file list: open the shared file and find the callers of each changed name.
If you still cannot tell, add the dependency and give the doubt as its reason.

When several tasks wait on one small piece (a type, a signature, a fixture), put that piece in its own early
task if it can carry its own test. The others can then run together.

## What a step contains

A step is done when the implementer can write exactly one reasonable thing from it, and nothing more:

- **Test step:** the test's name and assertions as code, with the design's exact values.
- **Code step:** the exact signature, the file, and the specific values the design pins. A body appears only for
  an algorithm the signature and tests do not determine, or for exact copy the design fixes.
- **Verification step:** the command and the output that means it passed. Non-interactive commands only.
- **Reference to another task:** that task's Interfaces block says what to use; do not repeat its code.

Lines that decide nothing ("TBD", "handle edge cases", "write tests for the above", a type no task defines)
and function bodies the signature and tests already determine are both failures.

## Task sizing

A task is a piece of work that one builder can finish and test alone. Split where the parts can be tested apart,
and prefer a split that lets tasks run in parallel. Join two tasks when one must follow the other and splitting them
lets nothing else run, unless the result is too large for one builder. Fold setup, configuration and
documentation into the task whose deliverable needs them. Each task ends with an
independently testable deliverable and a commit. Approval and pull requests do not decide task boundaries
(`../../design/references/pull-requests.md`).

## Closing sections

- **Production dependencies:** each new one with name, version, license, reason (verified by the owner before
  approval), or the line "none".
- **Validation commands:** the repo's lint, type, unit and integration commands, exactly as run. The
  review runs the tasks' `Test:` and `Also run:` paths, and the full suite runs in the pull-request CI (in the
  review when the repo has no such CI). A test missing from those lines runs only in CI.
- **Open questions and assumptions:** every `Assumed:` line and any question that would change the plan.
- **Amendments:** append-only dated list of changes after approval; empty at creation.
