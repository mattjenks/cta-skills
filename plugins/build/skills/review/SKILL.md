---
name: review
description: Runs the one code review before the PR - a single opus pass over the whole branch for spec, quality and security (the nine checks, graded against the design's accepted gaps and the plan's threat model), at most two fix rounds, and what is left listed for the PR. Use after /build:implement and /build:secure, or when asked to "review the branch", "final review" or "is this ready for a PR".
argument-hint: "[base-branch]"
---

<!-- Adapted from obra/superpowers skills/requesting-code-review/SKILL.md (MIT) -->
<!-- Adapted from coleam00/skills .claude/skills/piv-review-changes/SKILL.md and piv-fix-review-findings/SKILL.md (MIT) -->

# Review

The one code review, for both sizes: spec, quality and security in a single pass over the whole branch. It
grades defects against one stated line, the design's `## Accepted gaps`, with the plan's `## Threat model` as context
for a Normal change, so it finds what matters and stops there. It also checks the code against the owner's
principles that the design applied (`../design/references/principles.md`). Model map:
`../implement/references/models.md`.

## 0. Preconditions

1. `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/kbwork.py" pointer --repo "$PWD"` gives the active build
   (`folder`, topic). The design and plan are `<folder>/<topic>-design.md` and `<folder>/<topic>-plan.md`; an older build may still keep them in the project folder. `null` means no build is open: stop and point to `/build:design`.
2. Every ledger row (`<folder>/progress.md`) is `done`. If
   `security.json` is missing, the scanners have not run: point to `/build:secure`. Scanner entries still
   `open` do not stop the review; they go to the PR.
3. Base = the argument, else `git merge-base origin/<default branch> HEAD` after a `git fetch origin` (the local default branch
   when there is no remote). The build may have merged newer default-branch code, and this keeps it out of the diff. The code repo is on the build branch and clean.

## 1. Gather

- Review package: `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/workspace.py" package PLAN BASE HEAD` (the whole
  branch range). Paths only, never pasted content.
- Open items: every `open at PR` line in the ledger, collected into one file in the workspace.
- Skill changes: list the `SKILL.md` files the diff adds or changes, and for each run core's checker:
  `uv run --script <check_skill.py> <skill-dir>`. The script belongs to the `core` plugin, so find it from
  this plugin's root: `${CLAUDE_PLUGIN_ROOT}/../core/skills/create-skill/scripts/check_skill.py` in a repo
  checkout, or `${CLAUDE_PLUGIN_ROOT}/../../core/*/skills/create-skill/scripts/check_skill.py` when the
  marketplace installed both plugins side by side (the installed layout is `<marketplace>/<plugin>/<version>/`;
  take the newest version). If neither exists the script is missing: report that as a High finding
  and never skip the check silently. A changed `SKILL.md` with no evals, or any budget failure it prints, is
  a High finding (`references/final-review.md`).

## 2. The code review

The local run covers the affected tests: every `Test:` and `Also run:` path from the plan's tasks (for a Small
change, the tests its brief names), plus the tests of any other file the branch changed. The full suite belongs to
the pull request when the repo has a CI workflow that runs the whole test suite on pull requests, because a
local full run would only repeat it. Read the workflow files to decide. A workflow that runs only part of the
suite does not count. When you cannot tell, treat it as no such CI.

First start `/build:validate` with the affected test paths in the background, running its commands as background
commands. With no affected tests, run `/build:validate types` and `/build:validate lint` instead. With no such CI, start
`/build:validate` with no argument in their place, and tell the owner why: nothing else runs the full suite before the
merge. Its reuse rule applies, so a recorded PASS for this commit runs nothing.

After each run with test paths, here and in section 3, add a line to the ledger header:
`Local tests: <PASS or FAIL> <sha> <test paths>`. A full run gets its `Full run:` line from `/build:validate`
instead. `/build:pr` reads these lines.

Then, without waiting for that run, dispatch one reviewer subagent on opus (model map: `../implement/references/models.md`) with the prompt in
`references/final-review.md`, passing the package, the design (its `## Accepted gaps` are the one list; its
`## Principles applied` binds the code), the plan for a
Normal change (its Global Constraints bind; the rest is context), the open-items file, the check_skill output, `<folder>/security.json` (as `[FINDINGS_PATH]`, so it can
answer `close` or `reopen` for each proposal) and `../secure/references/checklist.md` for the nine checks.
It grades findings Critical, High, Medium or Low, says which fall inside an accepted gap, and
writes no code. Add each security finding to `security.json` as `open` (`tool: checklist`).

## 3. Fix, at most two rounds

Wait for the reviewer and the test run. No fix starts until both are in, so the code holds still while the
tests run. A failure that is not a known failure joins the findings as High.

Collect every Critical and High finding into one findings file; add a Medium only when the fix is in code the
round already touches. The findings file keeps any `test-only` mark. For a Small change, copy the design's
`## Principles applied` lines into the findings file, so the fix builder sees them. Dispatch one builder per
`../implement/references/models.md` (haiku for one or two files with exact fixes, else sonnet) with
`../implement/references/implementer-prompt.md`, tests first, one commit per logical fix, never rewriting
history. Record the pre-fix sha (current HEAD) in the ledger before the builder starts. A fix that adds a
production dependency stops for the owner as in `/build:implement`. Mark fixed security entries `fixed` in
`security.json`.

After the fixes, run `/build:validate` with the test paths for the changed files and every test that failed. With
no such tests, run `/build:validate types` and `/build:validate lint`. With no such CI, run the full suite again
after the fixes, since nothing else tests the fixed commit. A failure in either run that is not a known failure
counts as an open High for the next round. After round two it goes to the PR.

Then one scoped re-review, unless "Test-only rounds" in `../implement/references/fix-loop.md` skips it: write
the fix diff from the commit range (`workspace.py package PLAN <pre-fix-sha> HEAD`) and dispatch one re-reviewer
on sonnet (model map: `../implement/references/models.md`) with `../implement/references/re-review-prompt.md`.
CHANGES REQUESTED, or an open High from those runs (with or without a re-review): one more round, the second and
last.

## 4. Hand to the PR

The review never stops the build. After the last round:

1. Resolve the proposals. The builder never closes a finding; the code reviewer, who did not write the
   code, decides, and you apply the reviewer's answer. Do not judge a proposal yourself. For each
   `proposed-false-positive` in `security.json`: on `close`, set `status: false-positive`, `reason` to the
   reviewer's reason and `closed_by: "review"`; on `reopen`, set it back to `open` with the reviewer's
   reason. Set `false-positive` only, never `accepted-risk`: a real finding nobody can fix stays `open` and
   goes to the PR. A proposal the reviewer did not answer stays as it is. Edit each entry with Edit.
2. Rescan so the record matches the tree: `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/secure.py" scan
   --repo "$PWD" --base BASE --out <folder>/security.json`, then `secure.py verify` (as `/build:pr` runs it)
   to confirm no proposal is left. Exit 6 means one is (an unanswered one, or one the fix rounds added):
   re-ask the reviewer once for those, apply its answers and rescan; a proposal still unanswered after that
   is left for `/build:pr`, which lists it.
3. Write `<folder>/pr-notes.md`: **Open findings** (every Critical or High still open, with file, line and
   what the rounds tried; the owner decides each before merge; plus every ledger `open at PR` line copied
   as is, an Important there counting as High, whatever the reviewer said of it) and **Proposed requirements**
   (the design's `## Proposed requirements`, copied as is, for the owner to add with `/plan:prd`). Nothing
   else: `/build:pr` reads the known gaps from the design. Mediums and Lows not fixed are dropped, never filed for later.
4. Push the code branch, record the verdict in the ledger, and say the branch is ready for `/build:pr`.

## Resources

- `references/final-review.md`: the reviewer prompt and the grading. Read before the review dispatch.
