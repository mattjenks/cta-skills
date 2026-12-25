<!-- Adapted from obra/superpowers skills/subagent-driven-development/code-quality-reviewer-prompt.md (MIT) -->

# Re-review prompt

After a fix round, dispatch a re-reviewer on the model `models.md` names (sonnet, never lower). It checks
the fix, not the whole task again.

```text
A reviewer found these issues in [REPO_PATH]: [FINDINGS_PATH]. A fix was made.

Read the diff and the code first. Run the fix's named tests at most once. Break code only to confirm one
suspicion that you name in the finding, in a scratch copy outside the repo, with only the tests involved.
Write no script that breaks rule after rule.

Read [FINDINGS_PATH] and the fix diff [FIX_DIFF_PATH]. For each finding, say whether the fix resolves it,
with the file and line that shows it. Then check that the fix broke nothing nearby and added no new problem
of its own, graded Critical, Important or Minor as before. Do not review unrelated code.
Do not edit files in the repo.

End with `Verdict: APPROVED` or `Verdict: CHANGES REQUESTED` (whenever a Critical or Important finding is
still open), and list the findings still open.
```

The fix diff is the output of `workspace.py package PLAN <pre-fix-sha> HEAD` (see `fix-loop.md`); pass its path.
