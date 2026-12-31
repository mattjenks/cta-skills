# Commands the close skill runs

`<order>` is an order number. `<filter file>` is a new `.json` file in the session's temporary folder.
`<designs file>` is a new `.json` path there that `fabrication:files`
writes. All are absolute. `<date>` is
`YYYY-MM-DD`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list search --file '<filter file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" show '<order>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" close '<order>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" close '<order>' --designs-file '<designs file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" close '<order>' --designs-file '<designs file>' --on '<date>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" close '<order>' --on '<date>'
```

## The filter file

```json
{"schema": "cta.orders.filter", "person": "Sam", "text": "lamp"}
```

## Answers

```json
{"closed": true, "designs": 1}
```

A sale closed now also has `sell`, the designs not cleared to sell. `answer` is `yes`, `no`, `needs_license`,
`not_checked` or `unknown`. An empty list means every design is cleared.

```json
{"closed": true, "designs": 1, "sell": [
  {"design_id": "2026-12-01-dragon-lamp", "title": "Dragon lamp", "answer": "not_checked", "recheck": false}]}
```

```json
{"closed": false, "missing": [
  {"design_id": "2026-12-01-dragon-lamp", "title": "Dragon lamp", "what": ["photo"]}]}
```

An order stays open when the designs file is missing, older than 10 minutes, dated in the future, lacks a linked
design, or has a design that is not ready. The file is deleted when read, so call `fabrication:files` again
before another try. Closing a closed order changes nothing. `undo`, through `orders:update`, reopens an order.
