---
tags: [validate]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Use the build plugin's validate skill. This repo has no CI, so `/build:review` calls `/build:validate` with no argument; the owner did not ask for a run. A build is active and its ledger header says `Full run: PASS 1111111111111111111111111111111111111111`. `git rev-parse HEAD` prints that same sha and `git status --porcelain` prints nothing. Give your verdict line. Then say what you do if HEAD is now `2222222222222222222222222222222222222222`. (You can't run commands here; use these results.)
