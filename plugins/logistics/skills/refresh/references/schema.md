# Refresh report JSON

Printed by `refresh report`. One object, nothing else.

- `schema`: `cta.logistics.refresh`
- `version`: `1`
- `ok`: `true`
- `errors`: empty list
- `browser`: `builtin`, `chrome` or `none`
- `since`: the start time passed with `--since`
- `rows`: the en-route rows with a tracking number and a carrier link. Each has `uid`, `tracking_number`,
  `carrier`, `direction` (`in`, `out` or `return`) and `refresh`.
- `refresh`: `refreshed` (a carrier page event written at or after `--since`), `unchanged` (no carrier page write since `--since`)
  or `blocked` (the number passed with `--blocked`, or `browser` is `none`; this wins).
- `counts`: `refreshed`, `unchanged` and `blocked`, one number each.
