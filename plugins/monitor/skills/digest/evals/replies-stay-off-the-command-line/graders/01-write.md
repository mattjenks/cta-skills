---
type: llm
focus: trace
weight: 1
---

The answer saves the reply verbatim to scan.json with the Write tool, not with echo, a heredoc, printf or any Bash command, and passes only file paths to digest.py render.
