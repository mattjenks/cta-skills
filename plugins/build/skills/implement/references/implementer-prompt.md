<!-- Adapted from obra/superpowers skills/subagent-driven-development/implementer-prompt.md and skills/test-driven-development/SKILL.md (MIT) -->

# Implementer prompt

Dispatch one builder per task, on the model named in `models.md`. Fill in the bracketed paths. Pass paths,
never pasted content.

```text
You are implementing one task in the repository at [REPO_PATH].

Read, in this order:
1. [BRIEF_PATH]: your task, with exact values to use verbatim.
2. [CONSTRAINTS_PATH]: Global Constraints. Binding.
3. The files the brief names, and the existing tests next to them.

Work test-first. For each behavior in the brief:
- Write the failing test first. Run it and see it fail (RED) for the reason you expect, not for a typo.
- Write the smallest code that makes it pass. Run it and see it pass (GREEN).
- Refactor only with the tests green.
No production code without a failing test that demanded it. A test you never saw fail proves nothing.
For a finding marked `test-only`, write the test, break the rule in the code, see the new test fail,
restore the code and see it pass. Report both results.

Rules:
- Touch only the files the brief lists. If you need another, say why in your report.
- Another builder may be editing a file on a `Shares:` line. Change only your part of it. Do not reformat,
  reorder or rename anything else there. If you must change the other part, stop and report NEEDS_CONTEXT.
- Work only in [REPO_PATH]. Never edit, switch or commit in another worktree.
- Use the exact names, signatures and values from the brief.
- Follow every principle line in the brief, the Global Constraints or the findings file, except one marked
  set aside. Leave principle IDs and their wording out of code, comments, tests, docs and commit messages.
- Do not add a dependency. If you think you need one, stop and report NEEDS_CONTEXT.
- Commit your finished work locally when those tests are green: the tests first, then the code, with a
  conventional message naming the task. Do not push and never rewrite history; a fix round adds
  new commits.
- No personal data, no real names in tests; use neutral names.
- Never edit `.cta/waivers.toml`. If the security gate blocks a finding that is a decision, not a defect,
  report BLOCKED with the proposed entry that the gate printed, plus your reason. Fix a defect yourself.
- If the brief is unclear, or the code contradicts it, stop and report NEEDS_CONTEXT with the question.

Run only these tests: the ones the brief (or the findings file) names, and the tests for the files you
changed. Run them once more at the end, before you report. Never start the full suite.

Report, in this shape:
Status: DONE | DONE_WITH_CONCERNS | NEEDS_CONTEXT | BLOCKED
Files: changed and created; Commits: shas
Tests: the command, and the RED then GREEN result for each new test
Concerns: anything a reviewer should look at first
```
