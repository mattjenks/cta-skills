# Commands the ship skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ...`. Every argument value is in single
quotes. `logi.py <command> --help` lists every option.

## Detect, then record

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" detect '9400100000000000000000'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ship add '9400100000000000000000' --carrier 'usps' --to-label 'sam' --service 'Priority Mail' --cost '$9.35' --description 'returned jacket'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ship add '1Z999AA10123456784' --to-label 'Example Store' --cost '~$14.20' --order 'EX-1001'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ship add '1Z999AA10123456784' --carrier 'ups' --to-label 'Sam Rivera' --destination-city 'Springfield' --destination-state 'IL'
```

## Read

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment list --direction 'out'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment show '9400100000000000000000'
```
