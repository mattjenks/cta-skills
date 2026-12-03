# The purchase event: `cta.purchase.event` version 1

One JSON document for one thing a reader learned: an order confirmation, a shipment status, a receipt, or
(from the owner's own commands) a confirmation or a report. Both tools validate the same schema. Write the
file with the Write tool, never through a shell, in the events folder (name it from the id, `:` replaced by `_`,
plus `.json`), then pass its path to the tool's `intake` command. Logistics: run `logi.py events-dir`; the folder
is `CTA_PURCHASES_DIR`, else `[purchases] dir` in the config, else `~/.local/share/cta/purchases/events`. A bad
event exits 2 and writes nothing; the error is a fixed code and a field path, never the input value.

This file is the same in the logistics and inventory plugins.

## Example: an order shipped in two packages

```json
{
  "schema": "cta.purchase.event",
  "version": 1,
  "id": "email:alex-home:msg-0001",
  "channel": "email",
  "source_ref": "msg-0001",
  "mailbox": "alex-home",
  "at": "2026-12-01T09:12:00",
  "kind": "order",
  "store": "Example Store",
  "order_number": "EX-1001",
  "ordered_on": "2026-11-30",
  "in_store": false,
  "status": "SHIPPED",
  "exception": null,
  "lines": [{"name": "Widget, blue", "qty": 2, "unit_price": "$18.99", "sku": null}],
  "totals": {"subtotal": "$37.98", "tax": "$2.47", "shipping": "$0.00", "discount": null, "total": "$40.45"},
  "shipment": {"carrier": "fedex", "tracking_number": null, "package_index": 1, "package_count": 2,
               "eta": "2026-12-04", "items": [{"name": "Widget, blue", "qty": 1}]}
}
```

## Fields

Required on every event: `schema`, `version`, `id`, `channel`, `at`, `kind`. Every other key may be absent or
null. An unknown key, at any depth, is rejected. The file is at most 256 KiB.

| Key | Rule |
|---|---|
| `schema`, `version` | Exactly `cta.purchase.event` and `1`. |
| `id` | `<channel>:<mailbox or chat>:<source ref>`, letters, digits, `.`, `_`, `-`. It must start with the `channel` value. Unique: an id already processed is never applied twice. |
| `channel` | `email`, `chat` or `photo`. `photo` is only for the owner's `confirm` and an in-store `receipt` (`in_store` true); a reader of mail never uses it. |
| `source_ref`, `mailbox` | Text: the message id and the mailbox label. |
| `at` | Local ISO 8601 time, `YYYY-MM-DDTHH:MM:SS`. For mail, the message's received time. More than a day in the future is refused. |
| `kind` | `order`, `status`, `receipt`, `confirm` or `report` (below). |
| `store` | The store's name. Required for `order`, `status` and `receipt`. |
| `order_number` | Letters, digits, `.`, `_`, `#`, `-`, up to 64, starting with a letter or digit. Required for `order`, `status` and `receipt`. |
| `ordered_on` | A date, `YYYY-MM-DD`. |
| `in_store` | `true` or `false`; `true` on a `receipt` means the owner bought it in a shop. |
| `status` | One lifecycle value (below), or null. |
| `exception` | `delayed`, `on_hold`, `attempted`, `pickup`, `lost`, `damaged`, or null. |
| `lines` | A list of `{name, qty, unit_price, sku}`. `name` is required; `qty` is a whole number from 1 to 999 (default 1). |
| `totals` | `{subtotal, tax, shipping, discount, total}`, each a money string or null. |
| `shipment` | `{carrier, tracking_number, package_index, package_count, eta, items}`. `items` is a list of `{name, qty}`; a null `qty` means all that remain. `eta` is an ISO date or time and may be in the future. |
| `tags` | Optional, on the event (the order) and on each line: at most 8, each from the configured list (`logi.py events-dir` prints it as `tags`). Set one only when sure; otherwise leave it out. |
| `units`, `detail` | Only on `confirm` and `report`, and only from the owner's own commands. A reader never writes them. |

Money is `$18.99`, `~$18.99` (an estimate) or `$19`. Text fields are stripped of control characters and cut
at 200 characters (`detail` at 500). A field that holds a URL is rejected, so never put a link in any field.
A `photo` event keeps a short description only: a text field naming an image file is rejected, and no path to the
image is ever written.

## Kinds

- `order`: a confirmation. It may carry a status.
- `status`: shipment or order progress for an order that may already exist.
- `receipt`: an in-store or e-receipt. With `in_store` true it needs `lines`.
- `confirm`: the owner confirming units arrived. Not an email kind.
- `report`: the owner reporting an exception. Not an email kind.

An email reader writes only `order`, `status` and `receipt`. An in-store receipt photo is a `receipt` with channel
`photo`, written by the owner's own skill (`inventory:receive`) into the photos folder its `receipt --where`
prints, and applied with `receipt --file`; it sets `RECEIVED` directly.

## Lifecycle values

`ORDERED`, `PROCESSING`, `SHIPPED`, `IN_TRANSIT`, `OUT_FOR_DELIVERY`, `DELIVERED`, `RECEIVED`, `DELAYED`,
`ON_HOLD`, `DELIVERY_ATTEMPTED`, `AVAILABLE_FOR_PICKUP`, `LOST`, `DAMAGED`, `RETURNING`, `RETURNED`,
`CANCELLED`.

A reader sets `RECEIVED` only for an in-store receipt. For mail about a delivery, use `DELIVERED`; the owner
confirms arrival.

## Exceptions

An exception rides on a status event as a side note: `delayed` goes with `DELAYED`, `on_hold` with `ON_HOLD`,
`attempted` with `DELIVERY_ATTEMPTED`, `pickup` with `AVAILABLE_FOR_PICKUP`, `lost` with `LOST`, `damaged`
with `DAMAGED`. Leave it null for normal progress.

## Example: a status-only event

```json
{
  "schema": "cta.purchase.event",
  "version": 1,
  "id": "email:sam-shared:msg-0007",
  "channel": "email",
  "source_ref": "msg-0007",
  "mailbox": "sam-shared",
  "at": "2026-12-04T07:40:00",
  "kind": "status",
  "store": "Example Store",
  "order_number": "EX-1001",
  "status": "OUT_FOR_DELIVERY",
  "shipment": {"carrier": "ups", "package_index": 1, "package_count": 2}
}
```
