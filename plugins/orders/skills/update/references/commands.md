# Commands the update skill runs

`<order>` is an order number and `<item id>` an item's `id` from `show`. `<request file>` and `<filter file>` are
new `.json` files in the session's temporary folder. `<designs file>` is a new `.json` path there that
`fabrication:files` writes. All are absolute.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list search --file '<filter file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" show '<order>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" update '<order>' --file '<request file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" design '<order>' --designs-file '<designs file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" design '<order>' --designs-file '<designs file>' --item '<item id>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" split '<order>' --items '<item id>,<item id>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" split '<order>' --items '<item id>' --waiting-on 'them'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" undo
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list open
```

## The filter file

```json
{"schema": "cta.orders.filter", "person": "Dana", "text": "lamp"}
```

## The update file

Every key except `schema` is optional. An unknown key is refused.

```json
{
  "schema": "cta.orders.update",
  "status": "printing", "status_on": "2026-12-30", "status_note": "Base is on the bed.",
  "waiting_on": "me",
  "due_on": "2027-01-15", "due_estimated": false,
  "items": [{"id": 31, "material": "PETG"}, {"description": "spare shade", "quantity": 1}],
  "links": [{"url": "https://example.com/m/1", "label": "Lamp idea", "role": "inspiration", "item": 31}],
  "photos": [{"path": "/path/to/lamp.jpg", "caption": "First print", "item": 31}],
  "not_needed": [{"detail": "finish", "item": 31}],
  "jobs": [{"item": 31, "label": "2026-11-29-widget", "role": "reprint", "reason": "layer shift", "checked": true}],
  "remove": [{"table": "link", "id": 4}]
}
```

- **Order fields:** `person`, `type`, `arrived_by`, `passed_on_by`, `occasion`, `notes`, `asked_on`, `due_on`,
  `due_estimated`. `null` clears one. `person`, `type` and `asked_on` cannot be cleared.
- **Items:** with `id` it changes that item, and without one it adds an item. Item fields: `description`,
  `quantity`, `width_mm`, `depth_mm`, `height_mm`, `size_estimated`, `material`, `finish`, `intended_use`,
  `special_requirements`, `for_child`, `colors`.
- **`item`** is an item id. For links, photos and `not_needed`, leaving it out means the whole order. For jobs,
  leave it out only when the order has one item.
- **`remove.table`:** `item`, `link`, `photo`, `item_design`, `item_job`, `not_needed`. `show` gives the `id` of
  each row. An order keeps at least one item. A removed photo's file stays.

| Key | Codes |
|---|---|
| `status` | `requested`, `designing`, `prototyping`, `approved`, `printing`, `finishing`, `ready`, `delivered`, `on_hold`, `cancelled` |
| `waiting_on` | `me`, `them`, `nobody` |
| `type` | `sale`, `gift`, `rnd` |
| `arrived_by` | `text`, `in_person`, `phone`, `email`, `passed_on`, `own_idea` |
| `links[].role` | `inspiration`, `reference`, `source_model` |
| `jobs[].role` | `prototype`, `final`, `reprint` |

`status_on` is today when left out, and is never in the future.

## Answers

```json
{"order": 12, "changed": ["status", "items"], "missing": [], "left_out": [], "safety": []}
```

- `design`: `{"order", "item", "linked", "left_out"}`. It refuses a closed order ("reopen it first"), a design
  id fabrication does not know, and a designs file older than 10 minutes. For a sale it adds `"sell"`, a list of
  `{"design_id", "title", "answer", "recheck"}` for designs not cleared to sell.
- `split`: `{"order": 12, "new_order": 31}`. Photos keep their file under the old order's folder.
- `undo`: `{"batch", "rows"}`.
