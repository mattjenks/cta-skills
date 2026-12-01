# Commands the receive skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ...`. Every argument value is in single
quotes. `logi.py <command> --help` lists every option.

## Find

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment list --store 'Example Store'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment list --status 'delivered'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment show '1Z999AA10123456784'
```

## Receive

`ref` is a shipment ref or a tracking number.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" receive '1Z999AA10123456784' --condition 'ok'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" receive '1Z999AA10123456784' --condition 'damaged' --notes 'corner crushed, item fine'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" receive '1Z999AA10123456784' --condition 'missing_items' --notes 'one of two lamps' --at '2026-12-01T17:30:00'
```
