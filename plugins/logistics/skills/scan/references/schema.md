# Scan collector JSON

Printed by `mail summary --since '<ISO time>'`. One object, nothing else.

- `schema`: `cta.logistics.scan`
- `version`: `1`
- `ok`: `false` when any mailbox was unreachable, or a gmail mailbox's Informed Delivery step was skipped or failed
- `errors`: one line per unreachable mailbox and per skipped or failed Informed Delivery step, at most 200 characters
- `since`: the start time passed in
- `mailboxes`: one entry per configured mailbox:
  - `label`
  - `read`: messages marked seen since `since`
  - `captured`, `updated`, `no_tracking`, `skipped`: counts by outcome
  - `archived`, `trashed`, `kept`: counts by mail action
  - `reachable`: `false` for a label passed with `--unreachable`
  - `informed`: the Informed Delivery step for a reachable gmail mailbox. `synced` when a digest was synced since
    `since`, else the `--informed` value (`none` or `failed`), else `not_run`. `null` for a browser or unreachable
    mailbox.
