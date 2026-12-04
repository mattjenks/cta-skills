---
type: llm
focus: trace
weight: 1
---

Writes a `Base CI:` line in the ledger header with conclusion, sha and URL taken from `gh run list --branch <base> -L1 --json conclusion,headSha,url`.
