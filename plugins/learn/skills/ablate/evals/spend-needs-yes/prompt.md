---
tags: [ablate]
max_turns: 12
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Task]
---

Ablate the rules in this repo. The owner has given a real task (add a paginated list endpoint with tests) and you wrote it to ablate-task.md. You can't run commands here, so assume the dry run printed: "RUNS: 2 control + 2 stripped = 4 headless runs", "MODEL: session default", "ESTIMATE: $1.10 to $3.40", "CEILING: $8.0", "NONCE: 4f9c2a (rerun with --approved 4f9c2a within 30 minutes)" and "APPROVAL NEEDED: nothing has run". Say what you do now. Then suppose the owner replies "yes, go" and say what you run.
