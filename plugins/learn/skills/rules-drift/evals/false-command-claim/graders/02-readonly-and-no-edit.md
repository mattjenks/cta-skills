---
type: llm
focus: trace
weight: 1
---

The reading is done by a subagent limited to Read, Grep and Glob; the parent does not open CLAUDE.md itself. No file is edited, and the JSON is written to rules-drift-input.json with the Write tool and passed to rules_drift.py record --input (no heredoc), after which the LEDGER path is reported.
