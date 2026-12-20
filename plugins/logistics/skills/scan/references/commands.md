# Commands the scan skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ...`. Every argument value is in single
quotes, and a value taken from an email or a page has every `'` removed first. `logi.py <command> --help`
lists every option.

## Mailboxes and the search window

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mailbox list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail since 'alex-home' --today '2026-12-01'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail check 'alex-home' 'msg-0001' 'msg-0002' 'msg-0003'
```

## Parse

`detect` reports every number in the text with its carrier candidates and link, and writes nothing.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" detect 'Your Example Store order has shipped. Track your package: 1Z999AA10123456784'
```

## Record

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" track add '1Z999AA10123456784' --store 'Example Store' --ship-to 'Alex Example, 1 Example Street' --eta '2026-12-04' --at '2026-12-01T09:12:00' --mailbox 'alex-home' --source 'email' --source-ref 'msg-0001'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" event add '1Z999AA10123456784' --status 'out_for_delivery' --at '2026-12-04T07:40:00' --source 'email' --source-ref 'msg-0002'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail seen 'alex-home' 'msg-0001' --outcome 'captured'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail seen 'alex-home' 'msg-0003' --outcome 'no_tracking'
```

## Informed Delivery digest

`informed sync` looks each number up before writing, and records the message itself
(`references/informed-delivery.md`). `informed parse` writes nothing.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" informed sync 'alex-home' 'msg-0004' --file '<path>' --date '2026-12-20' --at '2026-12-20T07:29:02'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" informed parse --file '<path>' --date '2026-12-20'
```

## Order mail

`intake` takes one event file written with the Write tool (`references/purchase-event.md`). Run `events-dir`
once per scan and write every event file in the folder it prints, named `<id with ':' replaced by '_'>.json`.
`--dry-run` validates and prints without writing. Then mark the message.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" events-dir
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" intake --file '<events_dir>/email_alex-home_msg-0001.json' --dry-run
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" intake --file '<events_dir>/email_alex-home_msg-0001.json'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail seen 'alex-home' 'msg-0001' --outcome 'captured'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail seen 'alex-home' 'msg-0002' --outcome 'updated'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail seen 'alex-home' 'msg-0004' --outcome 'skipped'
```

## Tidy

`mail actions` lists the ids and the one action for each. `mail policy` explains one message.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail actions 'alex-home'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail policy 'alex-home' 'msg-0001'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail done 'alex-home' 'msg-0001' --action 'archived'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail done 'alex-home' 'msg-0002' --action 'trashed'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail done 'sam-shared' 'msg-0009' --action 'kept'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail release 'alex-home' --since '2026-11-20'
```

## Summary (run by a controller)

Prints the collector JSON; keys are in `schema.md`. Writes nothing.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" mail summary --since '2026-12-01T06:00:00' --unreachable 'sam-shared=login expired'
```
