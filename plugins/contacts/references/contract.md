# Contacts contract

What another plugin may send to the contacts tools, and what comes back. A plugin reaches Google Contacts through
`/contacts:find` and `/contacts:update`. Each reply is one JSON object.

## Tools

| Tool | Input | Reply |
|---|---|---|
| `contact_find` | `name` | `status` (`one`, `several`, `close`, `none`), `candidates`, `more` |
| `contact_get` | `contact_id`, `customer_number`, `display_name` | `status` (`ok`, `moved`, `ok_unnumbered`), `link`, `name_changed`, `phones`, `emails`, `addresses`, `missing`; or `ask` with `candidates` |
| `contact_add` | `name`; optional `phone`, `email`, `address`, `label`, `allow_duplicate` | `added` with `link` and `label` (`added`, `failed`, `""`); or `duplicate` with `candidates`; or `unknown` with `message` |
| `contact_number` | `contact_id`, `name`; optional `customer_number` | `written` or `already` with `link`; or `changed` or `unknown`, each with `message` |
| `contact_label` | `contact_id`, `name`, `label` | `labelled` or `already`; or `changed` or `unknown`, each with `message` |
| `contact_status` | none | `signed_in` (true or false), `message` |

Any tool can also answer `{"status": "unavailable", "reason": <kind>, "message": <sentence>}`.

`contact_add`, `contact_number` and `contact_label` each wait for the owner's Allow.

A request that is not valid comes back as a tool error: one sentence that holds no value.

## Values

| Value | Holds |
|---|---|
| `link` | `contact_id`, `customer_number`, `display_name` |
| candidate | `contact_id`, `display_name`, `company`, `labels`, `phone_ends` (last two digits), `customer_number` |
| a phone, email or address | `value`, `kind` |
| `missing` | `phone`, `email` or `address`, for each one the contact lacks |
| `name_changed` | true when the contact's name differs from the saved name |
| `more` | true when Google may hold matches past its search limit |

`contact_id` is opaque text. `customer_number` is `C-` and eight letters or digits, or empty.

## Status of a saved link

| `status` | Means |
|---|---|
| `ok` | The saved contact is the person. |
| `moved` | The person is now under another contact ID, found by the customer number. |
| `ok_unnumbered` | The saved contact and name match, and the contact lacks the order's number. |
| `ask` | The owner must choose. The candidates hold no full phone, email or address. |
| `unavailable` | Google could not answer. The link stays as it is. |

## Rules for a caller

1. **Save the order first,** then look up the person. A slow or signed-out Google never blocks the order.
2. **Keep the same customer number for good.** It never changes, even when the contact ID does.
3. **Save the new `contact_id` on `moved`.**

On `ok_unnumbered`, an order that has a number passes it to `contact_number` as `customer_number`. An order with
none saves the number that comes back. An order with no number that gets `ok` must save the number in `link`.

Send each value on one line, and write an address with commas. A value with a line break is blocked, and the
message gives no reason.

Save only the `link` values. Phone, email and address stay in Google Contacts and are read live.
