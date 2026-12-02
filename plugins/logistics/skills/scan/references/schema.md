# Scan collector JSON

Printed by `mail summary --since '<ISO time>'`. One object, nothing else.

- `schema`: `cta.logistics.scan`
- `version`: `1`
- `ok`: `false` when any mailbox was unreachable
- `errors`: one line per unreachable mailbox, at most 200 characters
- `since`: the start time passed in
- `mailboxes`: one entry per configured mailbox:
  - `label`
  - `read`: messages marked seen since `since`
  - `captured`, `updated`, `no_tracking`, `skipped`: counts by outcome
  - `archived`, `trashed`, `kept`: counts by mail action
  - `reachable`: `false` for a label passed with `--unreachable`
