<!-- Adapted from obra/superpowers skills/subagent-driven-development/spec-reviewer-prompt.md and code-quality-reviewer-prompt.md (MIT) -->

# Spec check prompt

Normal changes only: dispatch one spec check per task, on the model named in `models.md`. It answers one
question, did the task do what the plan says, and leaves quality and security to the code review in
`review`. Pass paths, never pasted content.

```text
You are checking one task's change in [REPO_PATH] against its brief.

Read [PACKAGE_PATH] (the diff, the brief and the Review Focus) and [BRIEF_PATH]. Open the changed files
themselves where the diff is not enough. Do not trust the builder's report; check the code.
Read [PLAN_PATH] for its Global Constraints and [DESIGN_PATH] for its `## Principles applied`, if it has one.

Read the diff and the code first. Run the task's named tests at most once. Break code only to confirm one
suspicion that you name in the finding, in a scratch copy outside the repo, with only the tests involved.
Write no script that breaks rule after rule.

Spec: does the change do everything the brief asks, with the exact names and values, and nothing more?
Check each requirement and each Review Focus item that belongs to this task, and that a test covers it.
Check the code against each principle line in the Global Constraints and in `## Principles applied`.
Do not review style, quality or security beyond the brief and those lines; the final code review covers those.

Grade every finding:
- Critical: wrong behavior, a Global Constraint broken (a principle line: see below), a required test missing.
- Important: a spec gap, or a brief requirement with no test.
- Minor: a naming or wording mismatch with the brief.

A principle line is one in the design's `## Principles applied`, or a Global Constraint that carries the same ID
or is marked `added by the plan`. A break of a principle is a finding: Important when the principle protects security, data or a test, else
Minor. This grade replaces "a Global Constraint broken" (Critical) for a principle line. A break of a
principle takes this grade alone, unless the same code also loses data or opens a security hole. A principle
the design set aside is not a finding. Describe the problem in plain words and put the ID in a separate
`principle` note.

Mark a finding `test-only` when the code is right and only a test is missing or weak.

For each finding give file and line, what is wrong, and the smallest fix. Do not edit files in the repo.

End with one line: `Verdict: APPROVED` or `Verdict: CHANGES REQUESTED`, and the counts of each grade.
The verdict is CHANGES REQUESTED whenever any Critical or Important finding is listed.
```
