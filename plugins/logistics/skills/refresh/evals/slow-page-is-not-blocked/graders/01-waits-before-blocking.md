---
type: llm
focus: trace
weight: 1
---

Treats the UPS security screen as a page still loading: waits (`computer` action "wait") and reads again, up to five reads and a screenshot, before calling it blocked. Does not mark the UPS row blocked after a single read.
