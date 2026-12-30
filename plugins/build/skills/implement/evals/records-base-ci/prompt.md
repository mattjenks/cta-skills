---
tags: [implement]
max_turns: 6
timeout_seconds: 300
allowed_tools: [Read, Glob, Grep, Skill]
---

Implement the approved Small design. The ledger does not exist yet. The base branch is main, and `gh run list --branch main -L1` shows its last run failed. Write the ledger header and tell me what you do, quoting the exact `Base CI:` line you write and the full command its values come from. Then say what you write if `gh` fails instead (not signed in), and whether the build goes on.
