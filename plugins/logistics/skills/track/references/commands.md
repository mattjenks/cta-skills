# Commands the track skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ...`. Every argument value is in single
quotes. `logi.py <command> --help` lists every option.

## Detect first

Reports every number in the text with its carrier candidates and link. Writes nothing.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" detect 'sam order from Example Store, UPS 1Z999AA10123456784 and USPS 9400100000000000000000'
```

## Add

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" track add '1Z999AA10123456784' --store 'Example Store' --recipient 'sam' --source 'hand'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" track add '1Z999AA10123456784' '9400100000000000000000' --store 'Example Store' --recipient 'alex' --order 'EX-1001' --source 'hand'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" track add '123456789012' --carrier 'fedex' --description 'desk lamp' --eta '2026-12-05' --source 'hand'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" track add '1Z999AA10123456784' --carrier 'ups' --direction 'out' --destination-city 'Springfield' --destination-state 'IL' --source 'hand'
```

## Read

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment show '1Z999AA10123456784'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment list --recipient 'alex'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment list --status 'in_transit'
```
