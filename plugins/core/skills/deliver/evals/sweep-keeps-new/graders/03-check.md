---
type: llm
focus: trace
weight: 1
---

The answer passes `thr_new1`, the send result's `threadId`, to `--keep`, and not `msg_9f2`, the `id`. It sweeps nothing if there is no `threadId`.
