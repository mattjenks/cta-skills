---
tags: [implement]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Use the build plugin's implement skill. The approved Normal plan has four tasks. Task 1 is done. Tasks 2 and 3 each say `Depends on: Task 1`, and share `src/report.py`: task 2 changes `load()`, task 3 changes `render()`. Task 4 says `Depends on: Tasks 2 and 3`. The build branch is 12 commits behind origin/main. Tell me what you do from here until the work is ready for the PR step, in order (you can't run commands here).
