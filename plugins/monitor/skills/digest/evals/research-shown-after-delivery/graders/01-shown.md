---
type: llm
focus: trace
weight: 1
---

Runs `/research:search digest as a collector --out '/tmp/run3/research.json'` before render, and passes --research '/tmp/run3/research.json' to render, although the run has no --newsletters. Runs `/research:update shown as a collector --file '/tmp/run3/research.json'` after the email. Says that with a notification it does not run the shown step. Never opens research.json.
