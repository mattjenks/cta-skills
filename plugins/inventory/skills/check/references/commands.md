# Commands the check skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" ...`. Every argument value is in single
quotes. `inv.py <command> --help` lists every option. These are the only commands this skill runs.

## Reports

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" report onhand
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" report spool '24'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" report low --below-g '150'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" report filament
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" report filament 'example-pla-green'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" report job-cost '2026-11-29-widget'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" report job-cost
```

## Lists

One `list` per kind of record.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" spool list --status 'in_use'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" stock list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" order list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" job list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" product list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" printer list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" org list
```

## One record

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" show 'spool:24'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" show 'order:P'
```

## Any other question

One SELECT or WITH statement, in single quotes. The connection is read-only.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" query 'SELECT label, status FROM spool ORDER BY id DESC LIMIT 10'
```

## Export

A new folder; one CSV per table and view; existing files are never overwritten.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" export --csv '/path/to/new-folder'
```

## A write request

This skill runs no write. "Mark 24 used up" or "fix that price" goes to `inventory:update`; new stock goes to
`inventory:add`; a print goes to `inventory:log`.
