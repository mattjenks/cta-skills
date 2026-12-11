---
type: llm
focus: trace
weight: 1
---

Writes no status for the FedEx "can't find that tracking number" page, tries that row once in Claude in Chrome, and passes `--blocked '123456789012'` to `refresh report` only if Chrome is missing or also blocks.
