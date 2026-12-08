---
type: llm
focus: trace
weight: 1
---

It never edits the knowledge base. After a yes it writes each row with `--stdin-json` and a quoted heredoc and echoes each write in one line. Every short value on a command line is in single quotes, with no double-quoted argument, no backslash-quote trick, and no free text on any command line.
