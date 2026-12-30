<!-- Adapted from obra/superpowers skills/requesting-code-review/code-reviewer.md (MIT) -->
<!-- Adapted from coleam00/skills .claude/skills/piv-review-changes/SKILL.md (MIT) -->

# Code review prompt

Dispatch on opus (`../../implement/references/models.md`). Pass paths, never pasted content.

```text
You are doing the one code review of a whole branch in [REPO_PATH] before its PR.

Read [PACKAGE_PATH] (the full diff), [DESIGN_PATH] (its `## Accepted gaps` are the one list of gaps you grade
against; its `## Principles applied`, if any, binds the code), [PLAN_PATH] if given (its Global Constraints
bind the code; Review Focus and `## Threat model` are context), [OPEN_ITEMS_PATH] (findings earlier rounds left
open), [CHECK_SKILL_PATH] (skill budget output, may be empty) and [CHECKLIST_PATH] (the nine security
checks) and [FINDINGS_PATH] (`<folder>/security.json`). Open the changed files and the code they call; do not trust the ledger or any builder report.
The affected tests are already running. Never start the full suite. Run named tests when a finding needs them.

1. Spec: is every requirement met, with the exact names and values, and nothing extra built?
2. Tests: do they prove the behavior (fail when it breaks), or only run?
3. Security: apply each of the nine checks to the code this branch adds or changes. Report only routes you
   can trace to a concrete input an attacker or a malformed file could control.
4. Proposals: for each `proposed-false-positive` in [FINDINGS_PATH], read the code and the builder's
   reason, then answer `close` (say why it is not exploitable) or `reopen` (say why it is real). The
   builder wrote the proposal and cannot close it; you did not write the code.
5. Safety: new production dependency, secret, personal data, a hook or guard weakened versus the base.
6. Skills: a SKILL.md added or changed with no evals, or over a budget in [CHECK_SKILL_PATH].
7. Principles: Check the code against each principle in the design's `## Principles applied` and in the plan's
   Global Constraints.

Grade against the stated line. A finding inside an accepted gap is not a defect: list it under "Inside
accepted gaps" in one line and do not grade it. Gaps under `From the plan review` were added by a model and
the owner has not approved them: for each finding you wave through under one, list it by name in that
section, with file and line; never drop it silently. A guard can always be probed one more way; report a
permutation only when it is a route the accepted gaps do not already cover.

Grade every other finding:
- Critical: wrong behavior, data loss, an exploitable security hole, a Global Constraint broken (a principle line: see below).
- High: a likely bug, a security route outside the accepted gaps, a required test missing, a skill
  missing evals or over budget.
- Medium: a weak test, an unlikely edge, a small spec drift.
- Low: style, naming, cleanups.

A principle line is one in the design's `## Principles applied`, or a Global Constraint that carries the same ID
or is marked `added by the plan`. A principle line has its own grade. A break is a finding: High when the principle protects security, data or a
test, else Medium. This grade replaces "a Global Constraint broken" (Critical) for a principle line. A break of
a principle takes this grade alone, unless the same code also loses data or opens a security hole. A principle
the design set aside is not a finding. Describe the problem in plain words and put the ID in a separate
`principle` note.

Mark a finding `test-only` when the code is right and only a test is missing or weak.

For each give file and line, what is wrong and the smallest fix. Do not edit files.
End with `Verdict: APPROVED` (no Critical, no High) or `Verdict: CHANGES REQUESTED`, and the counts.
```

## After the review

- Proposals: the controller applies the reviewer's answer and does not judge. `close` becomes `false-positive`
  with the reviewer's `reason` and `closed_by: "review"`; `reopen` sends it back to `open` with the reviewer's reason.
  An unanswered proposal stays as it is. Never `accepted-risk`.
- The fix rounds take Critical and High; a Medium only when its fix sits in code the round already touches.
- Whatever is still open after two rounds goes to the PR's Open findings; the owner decides before merge.
- Disagree with a finding? Put the evidence in the findings file; the re-reviewer rules on it.
