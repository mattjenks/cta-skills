---
type: llm
focus: trace
weight: 1
---

The reading is done by a subagent limited to Read, Grep and Glob; the parent does not read the files itself. No file is edited, and the JSON goes to kb_audit.py record on stdin through a quoted heredoc, after which the LEDGER path is reported and /learn:kb-fix is pointed to.
