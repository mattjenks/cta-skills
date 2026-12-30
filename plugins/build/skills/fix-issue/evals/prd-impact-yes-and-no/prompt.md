---
tags: [fix-issue]
max_turns: 6
timeout_seconds: 300
allowed_tools: [Read, Glob, Grep, Skill]
---

Use the build plugin's fix-issue skill on two issues; the project's prd.md says "F7: exports are CSV only". Issue 51 asks that exports also offer JSON. Issue 52 reports that the CSV export drops the last row. For each issue, give the `## PRD impact` answer you write in the design what you do to prd.md, whether the build stops for my approval, and whether the PRD needed an entry before you could start. You cannot run commands or edit files here, so answer in prose. Do not ask me questions first.
