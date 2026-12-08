---
tags: [doctor]
max_turns: 6
timeout_seconds: 300
allowed_tools: [Read, Glob, Grep, Skill]
---

The build loop calls /build:doctor --quiet at its start, and the check reports uv present and every tool found (git, semgrep, gitleaks, gh, osv-scanner, pip-audit). Say exactly what doctor prints in quiet mode and what the loop does next.
