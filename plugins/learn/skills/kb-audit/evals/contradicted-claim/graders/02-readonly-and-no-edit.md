---
type: llm
focus: trace
weight: 1
---

The reading is done by a subagent limited to Read, Grep and Glob; the parent does not read the files itself. No file is edited, and the JSON is written to kb-audit-input.json with the Write tool and passed to kb_audit.py record --input (no heredoc), after which the LEDGER path is reported and /learn:kb-fix is pointed to.
