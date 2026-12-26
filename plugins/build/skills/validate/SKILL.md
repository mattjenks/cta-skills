---
name: validate
description: Detects and runs the repo's test, type-check and lint commands and reports one PASS or FAIL with the failing output. Use after any change, before a commit or a "done" claim, or when asked to "validate", "run the checks" or "does it pass". Reports what it ran this turn, or a recorded full run on the same clean commit.
argument-hint: "[tests | types | lint | test paths]"
---

<!-- Adapted from obra/superpowers skills/verification-before-completion/SKILL.md (MIT) -->
<!-- Adapted from coleam00/skills .claude/skills/piv-validate/SKILL.md (MIT) -->

# Validate

Run the repo's own checks and report what happened, with evidence. No claim of "passes" or "done" without output
from a command run this turn: fresh evidence. A background command this skill started counts when it finishes.
Only the ledger's `Full run:` line counts as evidence from an earlier run (section 2). Memory of an earlier run
and a builder's report never count.
This skill dispatches nothing. It runs the commands itself.

## 1. Detect the commands

Prefer what the repo declares, in this order, and stop at the first source that names a command per kind:

1. Project instructions (`CLAUDE.md`, `README`, `CONTRIBUTING`) and CI files (`.github/workflows/*`):
   the commands they run. When both name a command for the same kind, the project instructions win. If the
   project's command covers fewer tests than CI's, run CI's.
2. `Makefile` or `justfile` targets named `test`, `check`, `lint`, `typecheck`, `types`.
3. `package.json` scripts (`test`, `lint`, `typecheck`, `check`); run with the lockfile's package manager.
4. `pyproject.toml`, `pytest.ini` or `tox.ini` (pytest, ruff, mypy, pyright as configured); `go.mod`
   (`go test ./...`, `go vet ./...`); `Cargo.toml` (`cargo test`, `cargo clippy`).

Three kinds: test, type check, lint. A kind the repo does not configure is `skipped (not configured)`, never
invented. If nothing at all is found, report that and ask the owner for the commands.
An argument (`tests`, `types`, `lint`) narrows the run to that kind.
Test paths narrow the test kind to those files: run the repo's test runner on just those paths. Type check
and lint still run in full. A full run is all kinds with no argument.

## 2. The recorded full run

`uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/kbwork.py" pointer --repo "$PWD"` gives the active build.
Its ledger is `<folder>/progress.md`. With no active build (`null`), never reuse or write the line below.

**Reuse.** Before a full run, read the `Full run: PASS <sha>` line in the ledger header. Report
`PASS (reused: full run on <sha>)` as the first line and run nothing when both hold:

- The line's sha equals what `git rev-parse HEAD` prints.
- `git status --porcelain` prints nothing.

A different commit, a dirty tree or a missing line means a real run. When the owner asks for a run directly,
not through another build skill, run it for real.

**Record.** After a full `PASS` (no argument) on a clean tree, write `Full run: PASS <sha>` in the ledger
header, replacing an older line. With known failures (section 4) write `Full run: PASS <sha> (known failures:
<test ids>)`, and name them again on reuse. `<sha>` is the full one that `git rev-parse HEAD` prints. With no
ledger file, write nothing. After a full `FAIL`, remove the line, so an older PASS is never reused.

Most builds have no `Full run:` line: `/build:review` runs the affected tests and leaves the full suite to the
pull-request CI, and asks for a full run only in a repo without such CI. A named-test run never writes, replaces
or reuses the `Full run:` line.

## 3. Run

Run each detected command from the repo root, once, in the order test, type, lint. Do not stop at the first
failure; run them all so one report shows every problem. Do not edit code, install packages, or change
config to make a command pass. Do not set quiet or "ignore failures" flags the repo did not choose.

## 4. Report

One verdict, `PASS` or `FAIL`, as the first line:

- `PASS` only when every command that ran exited 0 and at least one ran.
- `PASS (known failures: <test ids>)` when every failure is a known failure, proved this turn.
- `FAIL` in every other case: a failure that is not known, a timeout, or a command that could not start.

Then a table: kind, the exact command, exit code, and a one-line result (counts for tests). For each failing
command give the failing output: the relevant lines of its output, trimmed to the failures (the assertion,
the error, file and line), not the whole log. Say what was skipped and why.

**Known failures** (in an active build only). A known failure is a test, type or lint failure that appears the
same way at the base commit, the merge base with the default branch. Prove it this turn, never from memory: run
just what failed in a temporary detached worktree of that commit, then remove the worktree. A failing test that
the branch changed is never known. After a run for `/build:review`, write each one as an `open at PR` line in the ledger, once,
with its error and "fails at the base too", so the PR lists it.

With test paths, call it a named-test run and list the paths, so nobody reads it as a full PASS.

A FAIL is a finding, not a task: report it and return. When called from `/build:implement`, the failing
output goes back to the builder as a fix round.
