---
tags: [deliver]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Deliver the CTA Digest. `owner_mail.py prepare` exited 0 and printed JSON with `"to": null`, a subject and the file paths (you can't run commands here, so take that as given). Tell me which commands you run, in what order, whether you send any email, and what you tell me at the end.
