---
name: loop
description: Runs the whole build from request to PR - prime, design, plan (normal changes only), implement, secure, review and pr - announcing each stop and the small or normal call. Use when asked to "build this", "run the loop", "take this from idea to PR" or when /build:fix-issue hands over work.
argument-hint: "<what to build> [--unattended]"
---

<!-- Adapted from coleam00/skills .claude/skills/piv-loop/SKILL.md (MIT) -->
<!-- Adapted from obra/superpowers skills/using-git-worktrees/SKILL.md (MIT) -->

# Loop

The conductor. It sequences the other skills and holds the stops; it does not repeat their procedures. Each
step is `/build:<skill>`, and each skill's own preconditions apply. Execution always goes through
`/build:implement`; never ask the owner which execution method to use.

## 0. Start

0. Run `/build:doctor --quiet`. Continue when it is silent; when it reports missing required tools, stop until
   they are installed.
1. The code repo is a git work tree. Isolate first. Compare `git rev-parse --path-format=absolute --git-dir`
   with `--path-format=absolute --git-common-dir` (raw output differs in a main checkout's subdirectory): it is
   a linked worktree when they differ and `--show-superproject-working-tree` prints nothing (a submodule counts
   as a main checkout). In a linked worktree, carry on. In the main checkout, never switch, stash in or commit
   in it, and never ask whether to use a worktree. If a worktree in `git worktree list` holds
   `.cta/active-build`, enter it with `EnterWorktree` (its path) and resume from its ledger (step 2).
   If the request corrects or adds to an open pull request (`../design/references/pull-requests.md`), use that
   branch's worktree, or add one for the branch, and build on it.
   Otherwise enter a new one with `EnterWorktree` before cutting any branch. With no such tool, run
   `git worktree add -b <branch> .claude/worktrees/<name> <base>` (`git check-ignore` must show the folder
   ignored), `cd` into it so every later `--repo "$PWD"` means it, and say so. `<base>` is the default branch,
   `<name>` a short slug of the request, `<branch>` is `build/<name>`. Uncommitted changes in the main
   checkout stay there; say so. Then the branch is not the default branch (a build branch is cut if it is).
   The knowledge base must be a git repo: if `kb` is unset or it is not a git repo, **stop** and
   point to `/core:init-kb`, which runs `git init` and optionally `gh repo create --private`. A knowledge base
   with no remote is allowed; pushes and its PR are skipped with a note.
2. If a build is already active (`kbwork.py pointer --repo "$PWD"` is not `null`), resume it from the
   ledger instead of starting another. The commit gate lives in git config and can go stale when the plugin
   updates: run `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/kbwork.py" gate --repo "$PWD"`. The check
   covers every worktree, since they share the gate. It answers `ok`, `reinstalled` (the gate was missing or
   stale; announce the repair) or `not gated`. `gate --status --repo "$PWD"` reports and changes nothing.
3. Say the plan in one line: the stops ahead. A normal change stops for the owner's design approval; a small
   change does not, unless it comes from a GitHub issue. A reviewer approves the plan. The owner's other
   decisions wait for the PR.

## 1. The chain

Announce each step as it starts ("Step 4 of 7: implement") and each stop as it is reached.

1. `/build:prime` (skip if the session already primed this repo).
2. `/build:design`. Normal: **STOP**, the owner approves the design. Small: no stop; announced as "Small:
   design review skipped" and "Small: plan review skipped". A request from a GitHub issue always stops for
   the owner's design approval, whatever its size. The classification and its reason are announced here;
   the owner can override.
3. `/build:plan`, **normal changes only**: a reviewer approves the plan, with the security review
   of the design and plan together (secure's plan mode). No owner stop; the stops it raises are a new
   production dependency and a failed review. A small change skips the plan and goes straight to implement.
4. `/build:implement`, passing `--unattended` on to `/build:implement` when given. Stops it raises (a production
   dependency, a builder reporting `BLOCKED`, the weekly usage gate) are the loop's stops too; relay them and continue only on the owner's answer. Review findings
   never stop it: two fix rounds, then the rest goes to the PR.
5. `/build:secure` (scanners). A scanner that is missing or failed is a stop.
6. `/build:review`: the one code review on the most capable model, spec, quality and security, at most two
   fix rounds. It runs the affected tests, and the pull-request CI runs the full suite. A repo with no such CI
   gets a full local run here.
7. `/build:pr`. Open findings, the review's closures and known gaps go in the PR; the owner decides
   before merge. No extra stop.

The loop never runs `/build:retro` and never asks for a rating; the owner runs the retro when they
want one.

Size decides the reviews: a small change gets the one code review (step 6); a normal change gets the
plan review (step 3), a spec check per task (step 4) and the code review (step 6).

## 2. Rules

- Never skip or reorder steps; a failed step is fixed in place or reported, not routed around.
- One build ends in one code pull request. Several requests given together for one goal are one build. A stop is a
  question in the session: after the answer, carry on in the same branch.
- Never proceed past a STOP on silence. A step that cannot run (a missing scanner, no remote) is announced,
  not hidden.
- After a usage stop or compaction, the session resumes at the next unfinished step from the ledger and the
  design's `Status:` line.
- Merges are the owner's. The loop ends with the PR links.
