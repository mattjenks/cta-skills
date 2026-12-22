---
name: commit
description: Makes one conventional commit from the current changes - reads the staged diff, writes a type(scope) subject that says why, commits locally and never pushes or amends. Use when asked to "commit", "commit this" or "save this work", or when a skill needs a clean commit of what is staged.
argument-hint: "[type(scope) hint]"
---

<!-- Adapted from coleam00/skills .claude/skills/piv-commit/SKILL.md (MIT) -->

# Commit

One commit, conventional format, for exactly the changes the owner or the calling skill means. Release tooling
reads these messages to pick versions, so the type and scope matter.

## Steps

1. `git status --short` and `git branch --show-current`. On the default branch, stop and tell the owner; a
   build never commits there.
2. Decide what goes in. Staged files are the intent; if nothing is staged, stage the files the task touched by
   name (never `git add -A` or `.`, which sweeps in secrets and scratch files). Unrelated changes stay out:
   say so and offer a second commit.
3. Read the staged diff (`git diff --staged`) before writing the message. If it mixes two concerns, make two
   commits, one at a time.
4. Write the message: `type(scope): subject`, imperative, at most 72 characters, saying what changed and why
   rather than listing files. Types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `perf`, `ci`,
   `build`. A breaking change gets `!` after the scope and a `BREAKING CHANGE:` footer. Add a body only when
   the why is not obvious from the subject. Add any attribution line the session or project instructs.
5. Commit with `git commit`. If a hook blocks it (the security gate, a linter), read the reason and fix the
   cause; never bypass with `--no-verify`. For a security gate finding, see "Waivers".
6. Report the short sha and subject.

## Waivers

On a gate block, fix a defect. A waiver is only for a decision: the code is meant to be that way. Only a
Semgrep rule finding can be waived, and the gate prints a ready-made entry for it. The owner approves each one.

A builder or other background agent never edits the waiver file. It hands the proposed entry to the main
session, because its permission prompt is not documented to reach the owner.

1. `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/waivers.py" ignored --repo "$PWD"`. `null`: go on. A rule:
   name its file and line, offer a narrow replacement (ignore only local files, such as `.cta/active-build`),
   and wait for a yes. Exit 2: report the error and stop.
2. Add the entry to `.cta/waivers.toml` with Write or Edit, with the reason filled in. The owner gets a prompt.
3. Stage it with the code (`git add .cta/waivers.toml`) and commit. The gate reads the staged file.

Never write that file from the shell. Never use `git add -f`. A refusal is the answer: do not retry.

## Rules

- A single commit per run. Never amend, rebase or otherwise rewrite history, and never force anything.
- Never push: pushing belongs to the skill that owns the branch (`/build:implement`, `/build:pr`).
- No secrets, no files outside the task, no personal data in the message.
