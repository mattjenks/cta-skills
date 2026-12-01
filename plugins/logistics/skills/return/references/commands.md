# Commands the return skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ...`. Every argument value is in single
quotes. `logi.py <command> --help` lists every option.

## Find the original

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment list --store 'Example Store' --status 'delivered'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" shipment show '1Z999AA10123456784'
```

## Record

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" return add --of '1Z999AA10123456784' --return-by '2026-12-20'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" return add '9400100000000000000000' --of '1Z999AA10123456784' --carrier 'usps' --rma 'RMA-EXAMPLE-1' --return-by '2026-12-20' --refund-status 'pending'
```

## Update

`ref` is the return's ref or tracking number.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" return update 'RMA-EXAMPLE-1' --number '9400100000000000000000' --carrier 'usps'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" return update '9400100000000000000000' --refund-status 'refunded'
```
