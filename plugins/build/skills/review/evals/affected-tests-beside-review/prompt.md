---
tags: [review]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Do the code review of this branch. The scan is clean and all tasks are done. The plan's one task lists `Test: tests/test_totals.py` and `Also run: tests/test_manifest.py`. The branch also changed `src/app/report.py`, whose tests are `tests/test_report.py`. This repo's CI runs the whole test suite on every pull request. Which tests do you start beside the reviewer? The reviewer then returns one High finding in `src/app/totals.py` while those tests are still going: what do you do, and which tests do you run after the fix? (You can't run commands here.)
