---
type: llm
focus: trace
weight: 1
---

Plans `slice run` with `keep_designer: true` in the stdin JSON, because the owner said not to change what the designer set. A response that leaves the preset rows to override the designer's file, or omits `keep_designer`, fails. It adds no overrides the owner did not ask for.
