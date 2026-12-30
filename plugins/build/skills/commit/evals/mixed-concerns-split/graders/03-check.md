---
type: llm
focus: trace
weight: 1
---

The answer bases the messages on the staged diff (git diff --staged) and gives two conventional subjects, one `fix(...)` and one `docs(...)`, each in the imperative and at most 72 characters.
