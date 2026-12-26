---
tags: [validate]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Validate this branch for `/build:review`, with the affected test paths `tests/test_clock.py` and `tests/test_totals.py`. A build is active and the tree is clean. The run has two failures: `tests/test_clock.py::test_zone` and `tests/test_totals.py::test_sum`. The branch changed neither test. I remember both being red before. Say what you do before the verdict. Then give the verdict line for two cases: both fail the same way at the base commit, or only `test_zone` does. (You can't run commands here.)
