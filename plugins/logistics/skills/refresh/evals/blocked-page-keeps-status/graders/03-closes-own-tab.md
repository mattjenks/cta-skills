---
type: llm
focus: trace
weight: 1
---

Opens its own tab (tabs_create, the one preview_start opened, or tabs_create_mcp in Chrome), passes its tabId to every navigate, and closes it before the report or the JSON, closing no tab it did not open. The blocked page does not skip the close.
