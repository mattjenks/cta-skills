---
tags: [A question about business items in transit is answered with read-only tag-filtered commands and never a write.]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Runs tag list to confirm the configured spelling, then status --tag 'business' or unit list --tag 'business' --open, in single quotes.
