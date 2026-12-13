# Commands the recall skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes. These are the only commands this skill runs, and none of them writes. `fab.py recall --help` lists
every option.

## Everything that fits a scope

Lessons, issues, experiments, presets and a `dangling` list, in one answer. Scope flags combine.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --filament 'acme-petg-black'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --nozzle '0.4' --plate 'smooth'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --topic 'first-layer'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --design '2026-12-08-small-dragon'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --text 'stringing'
```

Add `--include-superseded` to see rows that a newer row replaced.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --topic 'first-layer' --include-superseded
```

## One kind only

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" lesson list --printer 'P2S' --topic 'first-layer'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" preset list --printer 'P2S' --filament 'acme-petg-black'
```

## A design

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '2026-12-08-small-dragon'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design list
```

## Feedback for a collector

Prints one JSON object of what was learned since a date (`YYYY-MM-DD`). Used only when the prompt says
`as a collector`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" feedback --since '2026-12-05'
```

## Reading the answer

- Each row carries `confidence` and the fields that say where it came from.
- `dangling` is a list of `{table, id, column, value}`. It covers only the rows returned, and it is empty
  when `inventory.db` is missing; tell the owner the inventory could not be checked.
- Writes (add, change, confirm, supersede) are `fabrication:capture`.
