# Browsers

Built-in browser first, Claude in Chrome second, else `browser` is `none`. Read only in both: navigate,
`read_page`, screenshot. Never click or type, never use `form_input` or `javascript_tool`.

## Built-in browser (`mcp__Claude_Browser__*`)

Tools: `preview_start`, `navigate`, `read_page`, `get_page_text`, `computer`, `tabs_context`, `tabs_create`,
`tabs_close`. Load them with ToolSearch when they are deferred.

1. Call `tabs_context` first and note the existing tab ids. Never close those.
2. With `browserOpen` false, open the first page with `preview_start` and its `url`; the tab it opens is yours.
   Otherwise `tabs_create`, keep its `tabId`, and `navigate` with that `tabId`.
3. Reuse the one tab for every row. Read with `read_page`; with no tracking panel in it, `computer` with action
   `"screenshot"` and read the image.
4. If the first page fails for a browser reason (a site-permission refusal, a pane error) rather than a carrier
   block, try Chrome once before marking any row blocked. If Chrome is also missing or refuses, `browser` is
   `none`.
5. A row whose page is still blocked after the waits, or that a carrier answers with "not found", gets one try in
   Chrome (next section) before it is marked blocked. Keep the built-in tab open for the rows after it, and close
   both tabs at the end.
6. The browser may ask for site access. As a collector never pass `attestation` and never call `request_access`.
   From chat, `request_access` is allowed, because the owner is present.
7. Close your tab with `tabs_close` (section 4 of `SKILL.md`).

## Claude in Chrome (`mcp__claude-in-chrome__*`)

Tools: `tabs_context_mcp`, `tabs_create_mcp`, `tabs_close_mcp`, `navigate`, `get_page_text`, `read_page`,
`computer`.

1. Note the open tabs with `tabs_context_mcp` (never close those), then `tabs_create_mcp` for one tab of your own
   and keep its `tabId`. With no group yet, `tabs_context_mcp` with `createIfEmpty` creates one: use the tab it
   created and skip `tabs_create_mcp`.
2. `navigate` with that `tabId` to each row's `url` only, never without a `tabId`, reusing the one tab.
3. Wait before reading, as in the built-in browser: `computer` with action `"wait"`, then `get_page_text` or
   `read_page`, up to five reads; `computer` with action `"screenshot"` when neither shows the status.
4. Close with `tabs_close_mcp`: only ids returned by `tabs_create_mcp`, by `tabs_context_mcp` with
   `createIfEmpty`, or by a `navigate` whose result says it opened a new tab. Chrome removing its group after the
   last tab closes is expected.
