# Commands the log skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" ...`. Every argument value is in single
quotes. `inv.py <command> --help` lists every option.

## Find the spool or job

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" spool list --status 'in_use'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" job list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" printer list
```

## A print

The label is a slug such as a date and a short name.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" job add --label '2026-11-29-widget' --printer 'P2S' --started-at '2026-11-29T14:00' --finished-at '2026-11-29T16:30' --status 'completed' --actual-grams '58'
```

Fix a field afterward:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" job update '2026-11-29-widget' --result 'good' --notes 'second plate warped'
```

## Filament usage, one row per spool

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" usage add --job '2026-11-29-widget' --spool 'spool:24' --grams '40' --confidence 'confirmed'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" usage add --job '2026-11-29-widget' --spool 'spool:25' --grams '18' --confidence 'assumed'
```

## Consumables used or lost

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" stock use '0.4 mm nozzle' '2' --reason 'used' --at '2026-11-29'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" stock use 'Glue stick' '1' --reason 'lost'
```

## Maintenance

The kind is one of `calibrate`, `oil`, `nozzle_change`, `clean`, `repair`, `other`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" maintenance add --printer 'P2S' --kind 'oil' --at '2026-11-29' --notes 'rails'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/inv.py" maintenance add --printer 'P2S' --kind 'nozzle_change' --job '2026-11-29-widget'
```
