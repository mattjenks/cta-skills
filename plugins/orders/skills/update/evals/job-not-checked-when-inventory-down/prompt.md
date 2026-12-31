---
tags: [update]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Order 12 has one item. Its final print was job 2026-11-29-widget. You can't run commands or write files here, so show each request file and exact command you would use. Assume /inventory:check fails because the inventory plugin is not installed, and the update command then returns {"order": 12, "changed": ["jobs"], "missing": [], "left_out": [], "safety": []}. Then say what you tell me.
