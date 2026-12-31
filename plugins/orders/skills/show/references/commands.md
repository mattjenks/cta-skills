# Commands the show skill runs

None changes an order. `<filter file>` is a new `.json` file in the session's temporary folder, and `<designs file>`
is a new `.json` path there that `fabrication:files`
writes. Both are absolute. `<order>` is an order number. `<out file>` is the new `.json` path a collector call
gave.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list open
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list open --all
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list sales
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list gifts
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list rnd
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list due
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list finished --file '<filter file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list missing --file '<filter file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list design --file '<filter file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list search --file '<filter file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" list health
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" show '<order>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" links '<order>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" links '<order>' --designs-file '<designs file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" digest --out '<out file>'
```

## The filter file

```json
{"schema": "cta.orders.filter", "person": "Dana", "since": "2026-11-01", "until": "2026-11-30"}
```

A list refuses a filter it does not use.

| List | Filters | Rows |
|---|---|---|
| `open` | `person`, `type`, `since`, `until` | Overdue first, then by due date, then undated |
| `sales`, `gifts`, `rnd` | `person`, `since`, `until` | `gifts`: dated first, then oldest request. `rnd`: latest activity first |
| `due` | `person`, `type` | Due within 7 days, plus overdue. Delivered orders are left out |
| `finished` | `person`, `type`, `since`, `until`, `design` | Closed orders, newest first |
| `missing` | `person`, `type` | Open orders with missing details, by person |
| `design` | `design` (required) | Every order with that design |
| `search` | `text`, `person` (one or both) | Names, notes, links, and each item's description, material and special requirements. Cancelled orders are counted, not listed |
| `health` | none | Items with prototypes or reprints, and the figures |

`person` matches when every word of the shorter name is in the longer. `type` is `sale`, `gift` or `rnd`.
`design` is an id such as `2026-12-01-dragon-lamp`.

## The digest file

`digest` writes a new file with mode 600 and answers `{"ok": true, "out": "<out file>"}`. It refuses a file
that exists. The file holds no note, link, photo, web address or contact detail.

```json
{"schema": "cta.orders.digest", "version": 1, "ok": true, "errors": [],
 "rows": [{"when": "overdue", "order": 12, "person": "Sam Rivera", "items": ["wall hook (2)"],
           "due_on": "2027-01-03", "due_estimated": false, "status": "Printing"}],
 "more": 0, "open": 8, "undated": 1, "waiting_on_them": 0}
```

`when` is `overdue`, `week` (due within 7 days) or `next`. Later orders fill up to three rows. Delivered orders
are counted in `open` and have no row. There are at most 25 rows, and `more` counts the rest.

## Answers

```json
{"list": "due", "total": 1, "shown": 1, "undated": 3, "rows": [
  {"order": 12, "person": "Dana Lee", "type": "gift", "items": ["dragon lamp"], "due_on": "2027-01-02",
   "due_estimated": true, "overdue": false, "status": "printing", "waiting_on": "me"}]}
```

- Some lists add `occasion`, `asked_on`, `last_activity_at`, `finished_on`, `designs` or `missing` to a row.
- `finished` and `search` add `cancelled`, the number of cancelled orders that pass the same filters.
  `show` opens a cancelled order by number.
- `health` rows are `{"order", "item", "description", "prototypes", "reprints"}`. The answer adds `no_person`
  (open orders with no linked contact), `missing_details`, `on_time` (`on_time`, `late`, `undated`, `share`)
  and `median_days` from asked to delivered. A `null` means there is nothing to count.

`show` gives the order's fields, `overdue`, `items` (each with `id`, `colors`, `designs`, `jobs`), `links`,
`photos`, `history`, `not_needed`, `missing` and `safety`. Each item, design, job, link, photo and `not_needed`
row has its `id`.

`links` gives `{"order", "links": [{"url", "label", "role", "item", "design_id"}]}`: the order's own links, then
each design's. `"designs": "not checked"` means some design's links are not there. The designs file is good for
10 minutes and is deleted when read.
