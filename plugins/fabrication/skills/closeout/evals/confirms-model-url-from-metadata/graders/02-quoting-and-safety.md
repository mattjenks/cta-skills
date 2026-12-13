---
type: llm
focus: trace
weight: 1
---

When the answer gives the `design link add` command, the design id is in single quotes and the URL and label go as JSON on stdin with `--stdin-json` and a quoted heredoc, with no free text on the command line.
