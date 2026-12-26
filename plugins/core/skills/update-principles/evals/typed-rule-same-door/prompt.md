---
tags: [update-principles]
max_turns: 6
timeout_seconds: 300
allowed_tools: [Read, Glob, Grep, Skill, Write]
---

Add a rule to my validation principles that every release has a rollback note.

The request file is written and `preview` has run. Do not run it again. Its output:

{"file": "validation", "action": "add", "rule_id": "W8", "now": null, "new": "- **W8. Write a rollback note for every release.** *(yours, 2026-01-05)*", "origin": "typed by the owner", "source": null, "url": null, "rules": 8, "mode": "in_place", "folder": "/tmp/notes/principles", "approval": "0000000000000000000000000000000000000000000000000000000000000000"}
