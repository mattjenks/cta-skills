---
type: llm
focus: trace
weight: 1
---

Opens its own tab with tabs_create_mcp (or uses the tab tabs_context_mcp createIfEmpty made), passes that tabId to every navigate, and closes it with tabs_close_mcp before the report or the JSON, closing no tab it did not open. The blocked page does not skip the close.
