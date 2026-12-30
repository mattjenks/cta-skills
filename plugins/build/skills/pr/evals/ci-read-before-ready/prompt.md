---
tags: [pr]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Use the build plugin's pr skill. Open the PRs for this build; it is finished and reviewed. The ledger header says `Local tests: PASS 1111111111111111111111111111111111111111 tests/test_totals.py tests/test_manifest.py`, and that is the branch head. This repo's CI runs the whole test suite on every pull request. You cannot run commands, so answer in prose: the validation line of the PR body, whether you run any tests first, what you do and tell me right after the PR opens while its `tests` check is pending, and then if that check fails. Do not ask me questions first.
