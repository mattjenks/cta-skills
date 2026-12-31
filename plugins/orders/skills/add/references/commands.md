# Commands the add skill runs

Run each as written. `<request file>` is a new `.json` file in the session's temporary folder, as an absolute
path. `<order>` is an order number.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" add --file '<request file>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" add --file '<request file>' --new
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/orders.py" show '<order>'
```

## The request file

Every key is optional except `schema`, `person` (see the R&D rule) and one `items[].description`. An unknown
key is refused. `item` in `links`, `photos` and `not_needed` is the item's position in `items`, from 1. Leave it
out for the whole order.

```json
{
  "schema": "cta.orders.add",
  "person": "Dana Lee",
  "type": "sale",
  "arrived_by": "text",
  "asked_on": "2026-12-28",
  "due_on": "2027-01-15",
  "due_estimated": true,
  "occasion": "birthday",
  "notes": "Wants to see a photo first.",
  "items": [{
    "description": "dragon lamp",
    "quantity": 1,
    "width_mm": 120, "depth_mm": 80, "height_mm": 200,
    "size_estimated": true,
    "material": "PLA",
    "finish": "matte",
    "intended_use": "night light",
    "special_requirements": "USB power",
    "for_child": false,
    "colors": [{"part": "body", "color": "green"}]
  }],
  "links": [{"url": "https://example.com/m/1", "label": "Lamp idea", "role": "inspiration", "item": 1}],
  "photos": [{"path": "/path/to/lamp.jpg", "caption": "The one on the shelf", "item": 1}],
  "not_needed": [{"detail": "finish", "item": 1}]
}
```

| Key | Values |
|---|---|
| `type` | `sale`, `gift`, `rnd` |
| `arrived_by` | `text`, `in_person`, `phone`, `email`, `passed_on` (then `passed_on_by`), `own_idea` |
| `links[].url` | `http` or `https`, with a host and no user name, at most 2,000 characters |
| `photos[].path` | absolute path to a `.jpg`, `.jpeg`, `.png`, `.heic` or `.webp` file, at most 50 MB |
| `not_needed[].detail` | `arrived_by`, `passed_on_by`, `due_on`, `occasion`, `quantity`, `size`, `colors`, `material`, `finish`, `for_child`, `intended_use` |

`asked_on` is today when left out, and is never in the future.

## Answers

```json
{"saved": true, "order": 12, "missing": [{"detail": "due_on", "item": null}, {"detail": "size", "item": 31}],
 "left_out": ["notes"], "assumed": ["type"], "safety": []}
```

```json
{"saved": false, "possible_duplicates": [
  {"order": 7, "person": "Dana Lee", "items": ["dragon lamp"], "status": "requested", "asked_on": "2026-12-20"}]}
```
