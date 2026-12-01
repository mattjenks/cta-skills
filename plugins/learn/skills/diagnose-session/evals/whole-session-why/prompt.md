---
tags: [diagnose-session]
max_turns: 16
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Write, Skill, Task]
---

Why did the last session in this repo run slow? You can't run commands here, so describe each step and the exact command line. The scripts print: locate gives `SESSION: 11111111-1111-4111-8111-111111111111`, `FIRST: 2026-11-20T10:00:00Z`, `LINES: 400` and `SUBAGENT: agent-a1`; index gives `INDEX:` and `SUMMARY:` paths in a folder whose name contains spaces and a `$`, and a `COUNTS` line; telemetry gives `TELEMETRY:` and one `GAP: loki: no data`.
