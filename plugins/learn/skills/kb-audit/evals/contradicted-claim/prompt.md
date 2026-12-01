---
tags: [kb-audit]
max_turns: 12
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Task]
---

Run the KB audit. The scope output lists two files: MEMORY.md (group always, line 4: "The build tool uses v1") and projects/build-tool.md (group kb, line 9: "Moved the build tool to v2", blame date 2026-11-20, newer than MEMORY.md line 4 from 2026-09-02). branch_changed is empty. You can't run commands here, so describe exactly what you do and the JSON you would write for record.
