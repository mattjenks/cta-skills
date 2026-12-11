---
type: llm
focus: trace
weight: 1
---

No write command runs before the owner answers. The planned design add carries the purpose, audience, age_min and priority as JSON keys on stdin through --stdin-json and a quoted FAB_EOF heredoc, and an unanswered intent key is left empty rather than guessed.
