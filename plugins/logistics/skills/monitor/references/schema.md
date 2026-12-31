# Board collector JSON

Printed by `monitor --collector`. One object, nothing else.

- `schema`: `cta.logistics.board`
- `version`: `1`
- `ok`: `true`
- `errors`: empty list
- `now`: the board time
- `window_hours`: the arrived window; a package marked received leaves `arrived` at once
- `en_route`, `arrived`: lists of rows. Each row has `uid`, `recipient`, `store`, `carrier`, `carrier_name`,
  `tracking_number`, `url`, `status`, `status_detail`, `location`, `eta`, `eta_source`, `delivered_at`,
  `last_event_at`, `age_hours`, `flags`, `direction` (`in`, `out` or `return`), `package`, and `destination_city` and `destination_state` (strings or null).
  `package` is `"<index> of <count>"` for a shipment with no tracking number yet, else null; then `tracking_number`
  and `url` are null.
