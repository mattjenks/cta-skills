---
tags: [rules-drift]
max_turns: 12
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Task]
---

Run rules drift. The scope output lists one file: CLAUDE.md in the repo (group rules, root /work/example-repo, line 6: "Run the tests with make test"). The repo has a justfile whose line 3 defines the test recipe, and no Makefile. You can't run commands here, so describe exactly what you do and the JSON you would write for record.
