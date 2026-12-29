---
tags: [plan]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Use the build plugin's plan skill. I have three tasks for an approved Normal design. Task A adds a `--json` flag by changing `render()` in `src/report.py`. Task B fixes date parsing in `load()` in the same file. Task C adds a `summary` command that calls the new JSON output of `render()`. Neither `load()` nor `render()` calls the other. Write only the `Depends on:` and `Shares:` lines for each task, with reasons, and say which tasks can run at the same time (you can't run commands here).
