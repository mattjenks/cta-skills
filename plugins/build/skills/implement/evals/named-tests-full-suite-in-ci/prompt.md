---
tags: [implement]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Implement the approved Small design. It has one part: change `src/app/totals.py`. Its tests are `tests/test_totals.py`, and `tests/test_manifest.py` checks every file under `src/`. This repo's CI runs the whole test suite on every pull request. (You can't run commands here; say what you put in the brief and which tests run at each step through Finish, and where the full suite runs.)
