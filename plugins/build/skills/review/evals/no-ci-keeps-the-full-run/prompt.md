---
tags: [review]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Do the code review of this branch. The scan is clean and all tasks are done. The plan's one task lists `Test: tests/test_totals.py` and `Also run: none`. The repo has one workflow, `.github/workflows/lint.yml`; it runs on pull requests and only runs the linter. Which tests do you start beside the reviewer, and what do you tell me about that choice? (You can't run commands here.)
